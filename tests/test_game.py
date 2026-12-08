import json
import random
import tempfile
import unittest
from pathlib import Path

from Aspera_EJ_LE4_2_game import (
    ANSWER_SECONDS,
    QUESTIONS_PER_GAME,
    REVEAL_SECONDS,
    Game,
    GameError,
    load_questions,
)


def make_questions(count: int = 12) -> list[dict]:
    return [
        {
            "id": number,
            "text": f"Question {number}?",
            "options": [
                {"text": f"Q{number} option {index}", "points": 30 - index * 5}
                for index in range(5)
            ],
        }
        for number in range(1, count + 1)
    ]


class QuestionBankTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "questions.json"

    def test_shipped_bank_starts_game(self) -> None:
        path = Path(__file__).resolve().parents[1] / "data" / "questions.json"
        bank = load_questions(path)
        game = Game(questions=bank)
        for name, team in [("Alice", "A"), ("Bob", "B")]:
            game.join_team(game.add_player(name).id, team)
        game.start()
        self.assertEqual(len(game.question_state()["options"]), 5)

    def test_valid_file_preserves_values_and_order(self) -> None:
        bank = make_questions(13)
        bank[0].update(id=-1, text="a" * 160)
        for index, points in enumerate([60, 20, 20, 0, 0]):
            bank[0]["options"][index].update(text=str(index) * 60, points=points)
        self.path.write_text(json.dumps(bank), encoding="utf-8")
        self.assertEqual(load_questions(str(self.path)), bank)

    def test_missing_or_unreadable_content(self) -> None:
        for content, reason in [(None, "questions.json"), (b"[", "line 1"), (b"\xff", "utf-8")]:
            with self.subTest(content=content):
                if content is not None:
                    self.path.write_bytes(content)
                with self.assertRaisesRegex(ValueError, reason) as error:
                    load_questions(self.path)
                self.assertIn(str(self.path), str(error.exception))

    def test_invalid_bank_files(self) -> None:
        cases = [
            ({}, "array"),
            (make_questions(11), "at least 12"),
            ([None] + make_questions(11), "question 1 must be an object"),
        ]
        for field, value, reason in [
            ("id", 2, "duplicate id"), ("id", True, "id must be an integer"),
            ("text", " ", "question 1.text"), ("text", "x" * 161, "question 1.text"),
            ("options", {}, "5 options"), ("options", [1] * 4, "5 options"),
            ("options", [1] * 6, "5 options"), ("options", [1] * 5, "option 1 must be an object"),
        ]:
            bank = make_questions()
            bank[0][field] = value
            cases.append((bank, reason))
        for field, value, reason in [
            ("text", "", "option 1.text"), ("text", "x" * 61, "option 1.text"),
            ("text", " q1  OPTION 1 ", "duplicate option text"),
            ("points", -1, "nonnegative integer"), ("points", True, "nonnegative integer"),
            ("points", 30.0, "nonnegative integer"), ("points", 29, "total 100"),
        ]:
            bank = make_questions()
            bank[0]["options"][0][field] = value
            cases.append((bank, reason))
        bank = make_questions()
        del bank[0]["options"][0]["points"]
        cases.append((bank, "option 1.points"))
        bank = make_questions()
        for option in bank[0]["options"]:
            option["points"] = 20
        cases.append((bank, "one highest-scoring option"))
        for number, (bank, reason) in enumerate(cases):
            with self.subTest(case=number, reason=reason):
                self.path.write_text(json.dumps(bank), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, reason):
                    load_questions(self.path)


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class GameLobbyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.questions = make_questions()
        self.game = Game(
            clock=self.clock,
            questions=self.questions,
            rng=random.Random(1),
        )

    def add(self, name: str, team: str | None = None):
        player = self.game.add_player(name)
        if team is not None:
            self.game.join_team(player.id, team)
        return player

    def test_starts_empty_in_lobby(self) -> None:
        self.assertEqual(self.game.phase, "lobby")
        self.assertEqual(self.game.team_counts(), {"A": 0, "B": 0})
        self.assertFalse(self.game.can_start())
        self.assertEqual(
            self.game.lobby_state(),
            {"players": [], "teams": {"A": 0, "B": 0}, "can_start": False},
        )
        self.assertIs(self.game.clock, self.clock)

    def test_add_player_assigns_server_ids_and_never_reuses_them(self) -> None:
        alice = self.game.add_player("Alice")
        bob = self.game.add_player("Bob")
        self.assertEqual((alice.id, bob.id), (1, 2))
        self.assertEqual((alice.name, bob.name), ("Alice", "Bob"))
        self.assertIsNone(alice.team)
        self.game.remove_player(alice.id)
        cara = self.game.add_player("Cara")
        self.assertEqual(cara.id, 3)

    def test_duplicate_name_is_case_insensitive_without_consuming_id(self) -> None:
        self.game.add_player("Alice")
        for duplicate in ("Alice", "alice"):
            with self.subTest(name=duplicate):
                with self.assertRaises(GameError) as caught:
                    self.game.add_player(duplicate)
                self.assertEqual(caught.exception.code, "name_taken")
        cara = self.game.add_player("Cara")
        self.assertEqual(cara.id, 2)

    def test_team_balance_rejects_second_player_on_same_team_t3(self) -> None:
        alice = self.game.add_player("Alice")
        bob = self.game.add_player("Bob")
        self.game.join_team(alice.id, "A")
        with self.assertRaises(GameError) as caught:
            self.game.join_team(bob.id, "A")
        self.assertEqual(caught.exception.code, "team_full")
        self.assertEqual(self.game.team_counts(), {"A": 1, "B": 0})
        self.assertIsNone(self.game.players[bob.id].team)

    def test_switch_that_unbalances_is_rejected(self) -> None:
        alice = self.add("Alice", "A")
        bob = self.add("Bob", "B")
        with self.assertRaises(GameError) as caught:
            self.game.join_team(alice.id, "B")
        self.assertEqual(caught.exception.code, "team_full")
        self.assertEqual(self.game.team_counts(), {"A": 1, "B": 1})
        self.assertEqual(self.game.players[alice.id].team, "A")
        self.assertEqual(self.game.players[bob.id].team, "B")

    def test_switch_that_keeps_balance_is_allowed(self) -> None:
        alice = self.add("Alice", "A")
        self.add("Bob", "B")
        self.add("Cara", "A")
        self.game.join_team(alice.id, "B")
        self.assertEqual(self.game.team_counts(), {"A": 1, "B": 2})
        self.assertEqual(self.game.players[alice.id].team, "B")

    def test_can_start_requires_equal_assigned_teams(self) -> None:
        self.add("Alice", "A")
        self.assertFalse(self.game.can_start())
        self.add("Bob", "B")
        self.assertTrue(self.game.can_start())
        cara = self.add("Cara")
        self.assertFalse(self.game.can_start())
        self.game.join_team(cara.id, "B")
        self.assertFalse(self.game.can_start())
        self.add("Dana", "A")
        self.assertTrue(self.game.can_start())

    def test_start_refused_for_1v0_2v1_and_unassigned_t4(self) -> None:
        cases = [
            [("Alice", "A")],
            [("Alice", "A"), ("Bob", "B"), ("Cara", "A")],
            [("Alice", "A"), ("Bob", "B"), ("Cara", None)],
        ]
        for assignments in cases:
            with self.subTest(assignments=assignments):
                game = Game(
                    clock=self.clock,
                    questions=self.questions,
                    rng=random.Random(1),
                )
                for name, team in assignments:
                    player = game.add_player(name)
                    if team is not None:
                        game.join_team(player.id, team)
                with self.assertRaises(GameError) as caught:
                    game.start()
                self.assertEqual(caught.exception.code, "cannot_start")
                self.assertEqual(game.phase, "lobby")

    def test_start_with_equal_teams_enters_question_phase(self) -> None:
        self.add("Alice", "A")
        self.add("Bob", "B")
        self.assertTrue(self.game.can_start())
        self.game.start()
        self.assertEqual(self.game.phase, "question")
        self.assertEqual(self.game.question_number, 1)
        self.assertFalse(self.game.can_start())
        with self.assertRaises(GameError) as caught:
            self.game.start()
        self.assertEqual(caught.exception.code, "not_in_lobby")

    def test_lobby_disconnect_updates_roster(self) -> None:
        self.add("Alice", "A")
        bob = self.add("Bob", "B")
        removed = self.game.remove_player(bob.id)
        self.assertEqual(removed, bob)
        self.assertEqual(
            self.game.lobby_state(),
            {
                "players": [{"id": 1, "name": "Alice", "team": "A"}],
                "teams": {"A": 1, "B": 0},
                "can_start": False,
            },
        )
        self.assertIsNone(self.game.remove_player(bob.id))

    def test_new_players_refused_after_start(self) -> None:
        self.add("Alice", "A")
        self.add("Bob", "B")
        self.game.start()
        with self.assertRaises(GameError) as caught:
            self.game.add_player("Cara")
        self.assertEqual(caught.exception.code, "game_in_progress")
        self.assertEqual(len(self.game.players), 2)

    def test_team_join_rejects_bad_team_and_unknown_player(self) -> None:
        alice = self.game.add_player("Alice")
        with self.assertRaises(GameError) as caught:
            self.game.join_team(alice.id, "C")
        self.assertEqual(caught.exception.code, "bad_field")
        with self.assertRaises(GameError) as caught:
            self.game.join_team(99, "A")
        self.assertEqual(caught.exception.code, "bad_field")
        self.assertIsNone(self.game.players[alice.id].team)

    def test_team_join_refused_after_start(self) -> None:
        alice = self.add("Alice", "A")
        self.add("Bob", "B")
        self.game.start()
        with self.assertRaises(GameError) as caught:
            self.game.join_team(alice.id, "B")
        self.assertEqual(caught.exception.code, "not_in_lobby")


class GameRoundTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.game, (self.alice, self.bob) = self.started_game(
            [("Alice", "A"), ("Bob", "B")]
        )

    def started_game(self, assignments):
        game = Game(
            clock=self.clock,
            questions=make_questions(),
            rng=random.Random(42),
        )
        players = []
        for name, team in assignments:
            player = game.add_player(name)
            game.join_team(player.id, team)
            players.append(player)
        game.start()
        return game, players

    def option_index(self, game, points):
        return next(
            index
            for index, option in enumerate(game.current_options)
            if option["points"] == points
        )

    def finish_question(self, game: Game, alice_points: int = 30, bob_points: int = 25) -> None:
        game.answer(self.alice.id, self.option_index(game, alice_points))
        game.answer(self.bob.id, self.option_index(game, bob_points))
        self.clock.now = game.answer_deadline
        self.assertEqual(game.tick(), "reveal")
        self.clock.now = game.reveal_until

    def play_to_game_over(self, alice_points: int = 30, bob_points: int = 25) -> None:
        for round_number in range(1, QUESTIONS_PER_GAME + 1):
            self.finish_question(self.game, alice_points, bob_points)
            if round_number < QUESTIONS_PER_GAME:
                self.assertEqual(self.game.tick(), "question")
        self.assertEqual(self.game.tick(), "game_over")

    def play_tied_regulation(self) -> None:
        for round_number in range(1, QUESTIONS_PER_GAME + 1):
            self.finish_question(self.game, 30, 30)
            if round_number < QUESTIONS_PER_GAME:
                self.assertEqual(self.game.tick(), "question")

    def test_start_samples_seven_unique_questions_and_hides_points(self) -> None:
        self.assertEqual(self.game.phase, "question")
        self.assertEqual(self.game.question_number, 1)
        self.assertEqual(self.game.answer_deadline, self.clock.now + ANSWER_SECONDS)
        self.assertEqual(len(self.game.round_questions), QUESTIONS_PER_GAME)
        self.assertEqual(
            len({question["id"] for question in self.game.round_questions}),
            QUESTIONS_PER_GAME,
        )
        self.assertIn(self.game.current_question, self.game.round_questions)
        self.assertEqual(len(self.game.current_options), 5)
        self.assertCountEqual(
            [(option["text"], option["points"]) for option in self.game.current_options],
            [
                (option["text"], option["points"])
                for option in self.game.current_question["options"]
            ],
        )

        state = self.game.question_state()
        self.assertEqual(state["number"], 1)
        self.assertEqual(state["total"], QUESTIONS_PER_GAME)
        self.assertFalse(state["sudden_death"])
        self.assertEqual(state["text"], self.game.current_question["text"])
        self.assertEqual(
            state["options"],
            [option["text"] for option in self.game.current_options],
        )
        self.assertEqual(state["time_limit"], ANSWER_SECONDS)
        self.assertTrue(all(isinstance(option, str) for option in state["options"]))

    def test_tick_before_deadline_does_nothing(self) -> None:
        self.clock.now = self.game.answer_deadline - 0.01
        self.assertIsNone(self.game.tick())
        self.assertEqual(self.game.phase, "question")

    def test_answer_accepts_first_and_rejects_duplicate_t7(self) -> None:
        index = self.option_index(self.game, 30)
        other = self.option_index(self.game, 25)
        self.clock.now = self.game.answer_deadline - 0.01
        self.game.answer(self.alice.id, index)
        with self.assertRaises(GameError) as caught:
            self.game.answer(self.alice.id, other)
        self.assertEqual(caught.exception.code, "already_answered")
        self.assertEqual(self.game.answers, {self.alice.id: index})

    def test_answer_rejects_after_deadline_t8(self) -> None:
        index = self.option_index(self.game, 30)
        self.clock.now = self.game.answer_deadline
        with self.assertRaises(GameError) as caught:
            self.game.answer(self.alice.id, index)
        self.assertEqual(caught.exception.code, "not_accepting_answers")
        self.assertNotIn(self.alice.id, self.game.answers)
        self.assertEqual(self.game.tick(), "reveal")

    def test_answer_rejects_outside_question_phase(self) -> None:
        self.clock.now = self.game.answer_deadline
        self.assertEqual(self.game.tick(), "reveal")
        with self.assertRaises(GameError) as caught:
            self.game.answer(self.alice.id, 0)
        self.assertEqual(caught.exception.code, "not_accepting_answers")

    def test_answer_rejects_invalid_option_and_unknown_player(self) -> None:
        for option in (-1, 5, True):
            with self.subTest(option=option), self.assertRaises(GameError) as caught:
                self.game.answer(self.alice.id, option)
            self.assertEqual(caught.exception.code, "bad_field")
        with self.assertRaises(GameError) as caught:
            self.game.answer(99, 0)
        self.assertEqual(caught.exception.code, "bad_field")

    def test_all_players_answered_closes_window_early(self) -> None:
        self.clock.now = self.game.answer_deadline - 10
        self.game.answer(self.alice.id, self.option_index(self.game, 30))
        self.assertEqual(self.game.answer_deadline, self.clock.now + 10)
        self.game.answer(self.bob.id, self.option_index(self.game, 25))
        self.assertEqual(self.game.answer_deadline, self.clock.now)
        self.assertEqual(self.game.tick(), "reveal")
        self.assertEqual(self.game.phase, "reveal")

    def test_last_unanswered_player_leaving_closes_window_early(self) -> None:
        game, (alice, bob, cara, dana) = self.started_game(
            [("Alice", "A"), ("Bob", "B"), ("Cara", "A"), ("Dana", "B")]
        )
        high = self.option_index(game, 30)
        low = self.option_index(game, 25)
        self.clock.now = game.answer_deadline - 10
        game.answer(alice.id, high)
        game.answer(bob.id, low)
        game.answer(cara.id, high)
        self.assertEqual(game.answer_deadline, self.clock.now + 10)
        game.remove_player(dana.id)
        self.assertEqual(game.answer_deadline, self.clock.now)
        self.assertEqual(game.tick(), "reveal")

    def test_departed_answerer_does_not_close_window_early(self) -> None:
        game, (alice, bob, cara, dana) = self.started_game(
            [("Alice", "A"), ("Bob", "B"), ("Cara", "A"), ("Dana", "B")]
        )
        high = self.option_index(game, 30)
        low = self.option_index(game, 25)
        self.clock.now = game.answer_deadline - 10
        game.answer(alice.id, high)
        game.answer(bob.id, low)
        game.answer(dana.id, low)
        # Cara has not picked, so Alice leaving must keep the window open
        # even though her stale pick stays in the answers map.
        game.remove_player(alice.id)
        self.assertEqual(game.answer_deadline, self.clock.now + 10)
        # Cara's pick closes the window despite Alice's stale entry.
        game.answer(cara.id, high)
        self.assertEqual(game.answer_deadline, self.clock.now)
        self.assertEqual(game.tick(), "reveal")

    def test_missing_and_same_team_answers_score_correctly_t6(self) -> None:
        game, (alice, bob, cara, dana) = self.started_game(
            [("Alice", "A"), ("Bob", "B"), ("Cara", "A"), ("Dana", "B")]
        )
        high = self.option_index(game, 30)
        low = self.option_index(game, 25)
        game.answer(alice.id, high)
        game.answer(cara.id, high)
        game.answer(bob.id, low)
        self.assertEqual(game.round_points, {"A": 0, "B": 0})
        self.assertNotIn(dana.id, game.answers)

        self.clock.now = game.answer_deadline
        self.assertEqual(game.tick(), "reveal")
        self.assertEqual(game.round_points, {"A": 60, "B": 25})
        self.assertEqual(game.scores, {"A": 60, "B": 25})

        reveal = game.reveal_state()
        self.assertEqual(
            [option["points"] for option in reveal["options"]],
            [30, 25, 20, 15, 10],
        )
        by_points = {option["points"]: option["chosen_by"] for option in reveal["options"]}
        self.assertEqual(by_points[30], ["Alice", "Cara"])
        self.assertEqual(by_points[25], ["Bob"])
        self.assertEqual(by_points[20], [])
        self.assertEqual(reveal["round_points"], {"A": 60, "B": 25})
        self.assertEqual(reveal["total_points"], {"A": 60, "B": 25})
        self.assertEqual(reveal["next_in"], REVEAL_SECONDS)

    def test_reveal_waits_five_seconds_then_advances(self) -> None:
        self.clock.now = self.game.answer_deadline
        self.assertEqual(self.game.tick(), "reveal")
        reveal_until = self.game.reveal_until
        self.assertEqual(reveal_until, self.clock.now + REVEAL_SECONDS)
        self.clock.now = reveal_until - 0.01
        self.assertIsNone(self.game.tick())
        self.assertEqual(self.game.phase, "reveal")

        self.clock.now = reveal_until
        self.assertEqual(self.game.tick(), "question")
        self.assertEqual(self.game.phase, "question")
        self.assertEqual(self.game.question_number, 2)
        self.assertEqual(self.game.answers, {})
        self.assertEqual(self.game.answer_deadline, reveal_until + ANSWER_SECONDS)

    def test_seven_questions_end_game_with_scores(self) -> None:
        for round_number in range(1, QUESTIONS_PER_GAME + 1):
            self.assertEqual(self.game.phase, "question")
            self.assertEqual(self.game.question_number, round_number)
            self.game.answer(self.alice.id, self.option_index(self.game, 30))
            self.game.answer(self.bob.id, self.option_index(self.game, 25))
            self.clock.now = self.game.answer_deadline
            self.assertEqual(self.game.tick(), "reveal")

            self.clock.now = self.game.reveal_until
            if round_number < QUESTIONS_PER_GAME:
                self.assertEqual(self.game.tick(), "question")
            else:
                self.assertEqual(self.game.tick(), "game_over")

        self.assertEqual(self.game.phase, "game_over")
        self.assertEqual(self.game.winner, "A")
        self.assertEqual(self.game.scores, {"A": 210, "B": 175})
        self.assertEqual(
            self.game.game_over_state(),
            {
                "winner": "A",
                "scores": {"A": 210, "B": 175},
                "reason": "complete",
            },
        )

    def test_sudden_death_win_after_seven_question_tie_t12(self) -> None:
        self.play_tied_regulation()
        self.assertEqual(self.game.scores, {"A": 210, "B": 210})
        self.assertEqual(self.game.tick(), "question")

        self.assertTrue(self.game.sudden_death)
        self.assertEqual(self.game.question_number, QUESTIONS_PER_GAME + 1)
        self.assertNotIn(self.game.current_question, self.game.round_questions)
        self.assertEqual(len(self.game.round_questions), QUESTIONS_PER_GAME)
        state = self.game.question_state()
        self.assertEqual(state["number"], QUESTIONS_PER_GAME + 1)
        self.assertEqual(state["total"], QUESTIONS_PER_GAME)
        self.assertTrue(state["sudden_death"])

        self.finish_question(self.game, 30, 25)
        reveal = self.game.reveal_state()
        self.assertEqual(reveal["number"], QUESTIONS_PER_GAME + 1)
        self.assertTrue(reveal["sudden_death"])
        self.assertEqual(self.game.tick(), "game_over")
        self.assertEqual(self.game.winner, "A")
        self.assertEqual(self.game.scores, {"A": 240, "B": 235})
        self.assertEqual(self.game.game_over_reason, "complete")

    def test_second_tie_in_sudden_death_is_draw_t12(self) -> None:
        self.play_tied_regulation()
        self.assertEqual(self.game.tick(), "question")
        self.assertTrue(self.game.sudden_death)

        self.finish_question(self.game, 30, 30)
        self.assertEqual(self.game.question_number, QUESTIONS_PER_GAME + 1)
        self.assertEqual(self.game.tick(), "game_over")
        self.assertEqual(self.game.winner, "draw")
        self.assertEqual(self.game.scores, {"A": 240, "B": 240})
        self.assertEqual(self.game.game_over_reason, "complete")

    def test_mid_game_disconnect_keeps_points_and_continues_t10(self) -> None:
        game, (alice, bob, cara, dana) = self.started_game(
            [("Alice", "A"), ("Bob", "B"), ("Cara", "A"), ("Dana", "B")]
        )
        for player, points in ((alice, 30), (cara, 25), (bob, 20), (dana, 15)):
            game.answer(player.id, self.option_index(game, points))
        self.clock.now = game.answer_deadline
        self.assertEqual(game.tick(), "reveal")
        self.clock.now = game.reveal_until
        self.assertEqual(game.tick(), "question")
        self.assertEqual(game.scores, {"A": 55, "B": 35})

        game.answer(bob.id, self.option_index(game, 30))
        self.assertIs(game.remove_player(bob.id), bob)
        self.assertEqual(game.phase, "question")
        self.assertEqual(game.team_counts(), {"A": 2, "B": 1})
        self.assertEqual(game.scores, {"A": 55, "B": 35})

        game.answer(alice.id, self.option_index(game, 30))
        game.answer(cara.id, self.option_index(game, 25))
        self.clock.now = game.answer_deadline
        self.assertEqual(game.tick(), "reveal")
        self.assertEqual(game.round_points, {"A": 55, "B": 0})
        self.assertEqual(game.scores, {"A": 110, "B": 35})
        reveal = game.reveal_state()
        by_points = {option["points"]: option["chosen_by"] for option in reveal["options"]}
        self.assertEqual(by_points[30], ["Alice"])

    def test_empty_team_ends_game_and_preserves_scores_t10(self) -> None:
        self.finish_question(self.game, 10, 30)
        self.assertEqual(self.game.tick(), "question")
        self.assertEqual(self.game.scores, {"A": 10, "B": 30})

        self.assertIs(self.game.remove_player(self.bob.id), self.bob)
        self.assertEqual(self.game.phase, "game_over")
        self.assertEqual(self.game.winner, "A")
        self.assertEqual(self.game.game_over_reason, "team_empty")
        self.assertEqual(
            self.game.game_over_state(),
            {"winner": "A", "scores": {"A": 10, "B": 30}, "reason": "team_empty"},
        )

    def test_zero_players_returns_to_lobby(self) -> None:
        self.game.remove_player(self.bob.id)
        self.assertEqual(self.game.phase, "game_over")
        self.assertEqual(self.game.winner, "A")

        self.game.remove_player(self.alice.id)
        self.assertEqual(self.game.phase, "lobby")
        self.assertIsNone(self.game.winner)
        self.assertIsNone(self.game.game_over_reason)
        self.assertEqual(self.game.scores, {"A": 0, "B": 0})
        self.assertEqual(self.game.players, {})
        self.assertEqual(
            self.game.lobby_state(),
            {"players": [], "teams": {"A": 0, "B": 0}, "can_start": False},
        )

    def test_rematch_start_resets_scores_and_keeps_teams_t12(self) -> None:
        self.play_to_game_over()
        self.assertEqual(self.game.scores, {"A": 210, "B": 175})
        players = list(self.game.players.values())

        self.game.start()
        self.assertEqual(self.game.phase, "question")
        self.assertEqual(self.game.question_number, 1)
        self.assertEqual(self.game.scores, {"A": 0, "B": 0})
        self.assertEqual(self.game.round_points, {"A": 0, "B": 0})
        self.assertEqual(self.game.team_counts(), {"A": 1, "B": 1})
        self.assertEqual(list(self.game.players.values()), players)
        self.assertIsNone(self.game.winner)
        self.assertIsNone(self.game.game_over_reason)
        self.assertFalse(self.game.sudden_death)
        self.assertEqual(len(self.game.round_questions), QUESTIONS_PER_GAME)

    def test_rematch_start_rejected_when_teams_unequal(self) -> None:
        self.play_to_game_over()
        self.game.remove_player(self.bob.id)

        with self.assertRaises(GameError) as caught:
            self.game.start()
        self.assertEqual(caught.exception.code, "cannot_start")
        self.assertEqual(self.game.phase, "game_over")
        self.assertEqual(self.game.scores, {"A": 210, "B": 175})

    def test_lobby_returns_to_lobby_and_resets_scores_t12(self) -> None:
        self.play_to_game_over()
        self.game.lobby()

        self.assertEqual(self.game.phase, "lobby")
        self.assertEqual(self.game.scores, {"A": 0, "B": 0})
        self.assertEqual(self.game.round_points, {"A": 0, "B": 0})
        self.assertEqual(self.game.question_number, 0)
        self.assertEqual(self.game.round_questions, [])
        self.assertIsNone(self.game.current_question)
        self.assertEqual(self.game.current_options, [])
        self.assertEqual(self.game.team_counts(), {"A": 1, "B": 1})
        self.assertTrue(self.game.can_start())
        self.assertIsNone(self.game.winner)
        self.assertIsNone(self.game.game_over_reason)
        self.assertFalse(self.game.sudden_death)
