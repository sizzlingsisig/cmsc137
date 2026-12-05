"""Pure lobby and game rules with an injected clock and RNG."""

import random
import time
from dataclasses import dataclass
from typing import Any, Callable

QUESTIONS_PER_GAME = 7
ANSWER_SECONDS = 15
REVEAL_SECONDS = 5


class GameError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class Player:
    id: int
    name: str
    team: str | None = None


class Game:
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        questions: list[dict[str, Any]] | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.clock = clock
        self.questions = questions or []
        self.rng = rng if rng is not None else random.Random()
        self.phase = "lobby"
        self.players: dict[int, Player] = {}
        self._next_id = 1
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
        return player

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

    def team_counts(self) -> dict[str, int]:
        return {
            "A": sum(1 for player in self.players.values() if player.team == "A"),
            "B": sum(1 for player in self.players.values() if player.team == "B"),
        }

    def can_start(self) -> bool:
        counts = self.team_counts()
        return (
            self.phase == "lobby"
            and counts["A"] >= 1
            and counts["A"] == counts["B"]
            and all(player.team is not None for player in self.players.values())
        )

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

    def game_over_state(self) -> dict[str, Any]:
        if self.phase != "game_over":
            raise GameError("not_accepting_answers", "the game is not over")
        return {
            "winner": self.winner,
            "scores": dict(self.scores),
            "reason": self.game_over_reason,
        }

    def lobby_state(self) -> dict[str, Any]:
        return {
            "players": [
                {"id": player.id, "name": player.name, "team": player.team}
                for player in self.players.values()
            ],
            "teams": self.team_counts(),
            "can_start": self.can_start(),
        }

    def lobby(self) -> None:
        if self.phase != "game_over":
            raise GameError("not_in_lobby", "lobby is only available after a game")
        self._reset_to_lobby()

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

    def _begin_sudden_death(self) -> bool:
        unused = [question for question in self.questions if question not in self.round_questions]
        if not unused:
            return False
        self._begin_question(self.rng.choice(unused), sudden_death=True)
        return True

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

    def _reset_to_lobby(self) -> None:
        self.phase = "lobby"
        self.question_number = 0
        self.round_questions = []
        self.current_question = None
        self.current_options = []
        self.answers = {}
        self.round_points = {"A": 0, "B": 0}
        self.scores = {"A": 0, "B": 0}
        self.answer_deadline = None
        self.reveal_until = None
        self.winner = None
        self.game_over_reason = None
        self.sudden_death = False
