# Aspera EJ — Mini Project — game rules role
"""Pure lobby and game rules with an injected clock and RNG."""

import json
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

# Timing rules: seven questions, 15s to answer, 5s to reveal.
QUESTIONS_PER_GAME = 7
ANSWER_SECONDS = 15
REVEAL_SECONDS = 5


# Reject blank or oversized text, naming the bad field in the error.
def _check_text(value: Any, limit: int, location: str) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{location} must contain nonblank text of 1-{limit} characters")


# Validate the question bank, in order:
# 1. Require at least 12 questions.
# 2. Check each id is a unique integer and its prompt is nonblank.
# 3. Check five options, unique labels, and nonnegative points.
# 4. Require points to total 100 with one top answer.
def _validate_bank(bank: Any) -> None:
    if not isinstance(bank, list):
        raise ValueError("expected an array of questions")
    if len(bank) < 12:
        raise ValueError(f"expected at least 12 questions, found {len(bank)}")

    seen_ids = set()
    for index, question in enumerate(bank, 1):
        location = f"question {index}"
        if not isinstance(question, dict):
            raise ValueError(f"{location} must be an object")
        question_id = question.get("id")
        if type(question_id) is not int:
            raise ValueError(f"{location}.id must be an integer")
        if question_id in seen_ids:
            raise ValueError(f"{location} has duplicate id {question_id}")
        seen_ids.add(question_id)
        _check_text(question.get("text"), 160, f"{location}.text")
        options = question.get("options")
        if not isinstance(options, list) or len(options) != 5:
            raise ValueError(f"{location} must have exactly 5 options")

        seen_labels = set()
        option_points = []
        for option_number, option in enumerate(options, 1):
            field_name = f"{location}, option {option_number}"
            if not isinstance(option, dict):
                raise ValueError(f"{field_name} must be an object")
            _check_text(option.get("text"), 60, f"{field_name}.text")
            option_label = " ".join(option["text"].casefold().split())
            if option_label in seen_labels:
                raise ValueError(f"{field_name} has duplicate option text")
            seen_labels.add(option_label)
            points = option.get("points")
            if type(points) is not int or points < 0:
                raise ValueError(f"{field_name}.points must be a nonnegative integer")
            option_points.append(points)
        if sum(option_points) != 100:
            raise ValueError(f"{location} points must total 100, found {sum(option_points)}")
        if option_points.count(max(option_points)) != 1:
            raise ValueError(f"{location} must have one highest-scoring option")


# Load JSON, validate it, and attach the path to any failure message.
def load_questions(path: str | Path) -> list[dict[str, Any]]:
    """Read a complete question bank, raising ValueError with the path on failure."""
    try:
        with Path(path).open(encoding="utf-8") as source:
            bank = json.load(source)
        _validate_bank(bank)
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return bank


# Error carrying a protocol code for the server to reply with.
class GameError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# One connected player; team stays None until they choose.
@dataclass
class Player:
    id: int
    name: str
    team: str | None = None


# Pure game state; the server calls these methods, no sockets or threads.
class Game:
    # Keep only persistent fields here; per-game fields live in _reset_to_lobby.
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        questions: list[dict[str, Any]] | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.clock = clock
        self.questions = questions or []
        self.rng = rng if rng is not None else random.Random()
        self.players: dict[int, Player] = {}
        self._next_id = 1
        self._reset_to_lobby()

    # Register a player in the lobby with a unique case-insensitive name.
    def add_player(self, name: str) -> Player:
        if self.phase != "lobby":
            raise GameError("game_in_progress", "a game is already in progress")
        folded = name.casefold()
        if any(player.name.casefold() == folded for player in self.players.values()):
            raise GameError("name_taken", f"name {name!r} is already connected")
        player = Player(self._next_id, name)
        self.players[player.id] = player
        self._next_id += 1
        return player

    # Remove a player, then:
    # 1. Stop early in the lobby or when nobody remains.
    # 2. End an active game if that player emptied a team.
    # 3. Close the answer window when the leaver was the last one yet to pick.
    def remove_player(self, player_id: int) -> Player | None:
        player = self.players.pop(player_id, None)
        if player is None or self.phase == "lobby":
            return player

        if not self.players:
            self._reset_to_lobby()
            return player

        # Only an active game ends when a team loses its last player.
        if self.phase in ("question", "reveal"):
            counts = self.team_counts()
            if counts["A"] == 0:
                self._finish_game(winner="B", reason="team_empty")
            elif counts["B"] == 0:
                self._finish_game(winner="A", reason="team_empty")
            elif self.phase == "question" and self._everyone_answered():
                self.answer_deadline = self.clock()
        return player

    # Move a player between teams:
    # 1. Reject moves outside the lobby or with bad ids/teams.
    # 2. Apply the move to local counts first so rejection changes nothing.
    # 3. Allow at most a one-player difference between teams.
    def join_team(self, player_id: int, team: str) -> None:
        if self.phase != "lobby":
            raise GameError("not_in_lobby", "teams can only change in the lobby")
        if team not in ("A", "B"):
            raise GameError("bad_field", "team must be 'A' or 'B'")
        player = self.players.get(player_id)
        if player is None:
            raise GameError("bad_field", "unknown player")
        if player.team == team:
            return

        # Apply the move to local counts so a rejected move leaves the roster untouched.
        counts = self.team_counts()
        counts[team] += 1
        if player.team is not None:
            counts[player.team] -= 1
        if abs(counts["A"] - counts["B"]) > 1:
            raise GameError("team_full", "that move would make the teams unbalanced")
        player.team = team

    # Count how many players chose each team.
    def team_counts(self) -> dict[str, int]:
        return {
            "A": sum(1 for player in self.players.values() if player.team == "A"),
            "B": sum(1 for player in self.players.values() if player.team == "B"),
        }

    # True when teams are equal, nonempty, and fully assigned.
    def can_start(self) -> bool:
        counts = self.team_counts()
        return (
            self.phase == "lobby"
            and counts["A"] >= 1
            and counts["A"] == counts["B"]
            and all(player.team is not None for player in self.players.values())
        )

    # Start or restart a game:
    # 1. Validate phase, assignment, balance, and bank size.
    # 2. Reset per-game state and sample seven distinct questions.
    # 3. Open the first question and its 15s answer window.
    def start(self) -> None:
        if self.phase not in ("lobby", "game_over"):
            raise GameError("not_in_lobby", "start is only available in the lobby or after a game")
        if any(player.team is None for player in self.players.values()):
            raise GameError("cannot_start", "every player must join a team")
        counts = self.team_counts()
        if counts["A"] < 1 or counts["A"] != counts["B"]:
            raise GameError("cannot_start", "teams must be equal size and at least 1 each")
        if len(self.questions) < QUESTIONS_PER_GAME:
            raise GameError("cannot_start", f"at least {QUESTIONS_PER_GAME} questions are required")

        self._reset_to_lobby()
        self.round_questions = self.rng.sample(self.questions, QUESTIONS_PER_GAME)
        self._begin_question(self.round_questions[0])

    # True when every connected player has submitted a pick this question;
    # departed players' stale answers are ignored.
    def _everyone_answered(self) -> bool:
        return all(known_id in self.answers for known_id in self.players)

    # Record one final pick for the current question:
    # 1. Reject anything outside the answer window.
    # 2. Reject unknown players, bad indices, and duplicate picks.
    # 3. Store the chosen option index.
    # 4. Close the window early when every connected player has picked.
    def answer(self, player_id: int, option: int) -> None:
        if self.phase != "question":
            raise GameError("not_accepting_answers", "no question is accepting answers")
        if self.answer_deadline is not None and self.clock() >= self.answer_deadline:
            raise GameError("not_accepting_answers", "the answer window has closed")
        if player_id not in self.players:
            raise GameError("bad_field", "unknown player")
        if not isinstance(option, int) or isinstance(option, bool):
            raise GameError("bad_field", "option must be an integer index")
        if not 0 <= option < len(self.current_options):
            raise GameError("bad_field", "option must be a valid index")
        if player_id in self.answers:
            raise GameError("already_answered", "you have already answered this question")
        self.answers[player_id] = option
        if self._everyone_answered():
            self.answer_deadline = self.clock()

    # Advance the clock-driven phases:
    # 1. After 15s, score the question and show the reveal.
    # 2. After 5s, open the next question or sudden death on a tie.
    # 3. Otherwise finish the game.
    def tick(self) -> str | None:
        """Advance timed phases, returning the transition or None."""
        now = self.clock()
        if self.phase == "question" and self.answer_deadline is not None:
            if now >= self.answer_deadline:
                self._score_question(now)
                return "reveal"
        elif self.phase == "reveal" and self.reveal_until is not None:
            if now >= self.reveal_until:
                if self.question_number < QUESTIONS_PER_GAME:
                    self._begin_question(self.round_questions[self.question_number])
                    return "question"
                if self.question_number == QUESTIONS_PER_GAME and not self.sudden_death:
                    if self.scores["A"] == self.scores["B"] and self._begin_sudden_death():
                        return "question"
                self._finish_game()
                return "game_over"
        return None

    # Snapshot the question and shuffled option text for clients.
    def question_state(self) -> dict[str, Any]:
        if self.phase != "question" or self.current_question is None:
            raise GameError("not_accepting_answers", "no question is active")
        return {
            "number": self.question_number,
            "total": QUESTIONS_PER_GAME,
            "sudden_death": self.sudden_death,
            "text": self.current_question["text"],
            "options": [option["text"] for option in self.current_options],
            "time_limit": ANSWER_SECONDS,
        }

    # Build the reveal board:
    # 1. Collect the players who chose each option.
    # 2. Sort options by points, highest first.
    # 3. Attach round and running team scores.
    def reveal_state(self) -> dict[str, Any]:
        if self.phase != "reveal" or self.current_question is None:
            raise GameError("not_accepting_answers", "no reveal is active")
        options = []
        for index, option in enumerate(self.current_options):
            chosen_by = [
                player.name
                for player in self.players.values()
                if self.answers.get(player.id) == index
            ]
            options.append(
                {"text": option["text"], "points": option["points"], "chosen_by": chosen_by}
            )
        options.sort(key=lambda item: item["points"], reverse=True)
        return {
            "number": self.question_number,
            "sudden_death": self.sudden_death,
            "options": options,
            "round_points": dict(self.round_points),
            "total_points": dict(self.scores),
            "next_in": REVEAL_SECONDS,
        }

    # Final winner, scores, and reason (complete or team_empty).
    def game_over_state(self) -> dict[str, Any]:
        if self.phase != "game_over":
            raise GameError("not_accepting_answers", "the game is not over")
        return {
            "winner": self.winner,
            "scores": dict(self.scores),
            "reason": self.game_over_reason,
        }

    # Roster, team counts, and whether the host may start.
    def lobby_state(self) -> dict[str, Any]:
        return {
            "players": [
                {"id": player.id, "name": player.name, "team": player.team}
                for player in self.players.values()
            ],
            "teams": self.team_counts(),
            "can_start": self.can_start(),
        }

    # Return a finished game to the lobby without keeping scores.
    def lobby(self) -> None:
        if self.phase != "game_over":
            raise GameError("not_in_lobby", "lobby is only available after a game")
        self._reset_to_lobby()

    # Open one question:
    # 1. Copy and shuffle its options so the board order is server-owned.
    # 2. Clear picks and round points, then advance the number.
    # 3. Start the answer deadline 15s from now.
    def _begin_question(self, question: dict[str, Any], sudden_death: bool = False) -> None:
        self.current_question = question
        self.current_options = [dict(option) for option in question["options"]]
        self.rng.shuffle(self.current_options)
        self.answers = {}
        self.round_points = {"A": 0, "B": 0}
        self.question_number += 1
        self.sudden_death = sudden_death
        self.phase = "question"
        self.answer_deadline = self.clock() + ANSWER_SECONDS
        self.reveal_until = None

    # Use one unused question as the tiebreaker, if any remain.
    def _begin_sudden_death(self) -> bool:
        unused_questions = [
            question for question in self.questions if question not in self.round_questions
        ]
        if not unused_questions:
            return False
        self._begin_question(self.rng.choice(unused_questions), sudden_death=True)
        return True

    # Award points at the deadline:
    # 1. Add each player's picked value to their team's round total.
    # 2. Add round totals to the running scores.
    # 3. Switch to reveal for five seconds.
    def _score_question(self, now: float) -> None:
        self.round_points = {"A": 0, "B": 0}
        for player in self.players.values():
            option_index = self.answers.get(player.id)
            if option_index is None or player.team is None:
                continue
            points = self.current_options[option_index]["points"]
            self.round_points[player.team] += points
        self.scores["A"] += self.round_points["A"]
        self.scores["B"] += self.round_points["B"]
        self.phase = "reveal"
        self.reveal_until = now + REVEAL_SECONDS

    # Decide the winner from scores unless team-empty supplied one.
    def _finish_game(self, winner: str | None = None, reason: str = "complete") -> None:
        self.phase = "game_over"
        self.game_over_reason = reason
        if winner is None:
            if self.scores["A"] > self.scores["B"]:
                winner = "A"
            elif self.scores["B"] > self.scores["A"]:
                winner = "B"
            else:
                winner = "draw"
        self.winner = winner
        self.answer_deadline = None
        self.reveal_until = None

    # Clear every per-game field, keeping players and their ids.
    def _reset_to_lobby(self) -> None:
        self.phase = "lobby"
        self.question_number = 0
        self.round_questions: list[dict[str, Any]] = []
        self.current_question: dict[str, Any] | None = None
        self.current_options: list[dict[str, Any]] = []
        self.answers: dict[int, int] = {}
        self.round_points = {"A": 0, "B": 0}
        self.scores = {"A": 0, "B": 0}
        self.answer_deadline: float | None = None
        self.reveal_until: float | None = None
        self.winner: str | None = None
        self.game_over_reason: str | None = None
        self.sudden_death = False
