import socket
import threading
import time
import unittest
from pathlib import Path
from typing import Any

import Hernia_CJ_LE4_2_protocol as protocol
from Aspera_EJ_LE4_2_game import load_questions
from Hernia_CJ_LE4_2_server import Server
from tests.bot import Bot

ROOT = Path(__file__).resolve().parents[1]


class FakeClock:
    def __init__(self) -> None:
        self._now = 100.0
        self._lock = threading.Lock()

    def __call__(self) -> float:
        with self._lock:
            return self._now

    def advance(self, seconds: int) -> None:
        with self._lock:
            self._now += seconds


class IntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.server = Server(
            "127.0.0.1",
            0,
            load_questions(ROOT / "data" / "questions.json"),
            clock=self.clock,
        )
        self.server._console_loop = lambda: None
        self.server_thread = threading.Thread(target=self.server.serve_forever)
        self.server_thread.start()
        self.bots: list[Bot] = []
        self.bot_threads: list[threading.Thread] = []
        self.port = self.server.listener.getsockname()[1]
        self.addCleanup(self.stop_server)

    def stop_server(self) -> None:
        self.server.events.put(("command", None, "quit"))
        self.server_thread.join(3)
        for bot in self.bots:
            bot.close()
        for thread in self.bot_threads:
            thread.join(3)
        self.assertFalse(self.server_thread.is_alive(), "server did not stop")
        self.assertTrue(all(not thread.is_alive() for thread in self.bot_threads))

    def add_bot(
        self,
        name: str,
        team: str,
        answers: list[int | None] | None = None,
    ) -> Bot:
        bot = Bot("127.0.0.1", self.port, name, answers=answers, team=team)
        self.bots.append(bot)
        return bot

    def receive(self, client: socket.socket, buffer: bytearray) -> dict[str, Any]:
        message = protocol.recv_message(client, buffer)
        if message is None:
            self.fail("server closed the connection")
        return message

    def test_tcp_framing_and_oversized_client_isolation(self) -> None:
        healthy = socket.create_connection(("127.0.0.1", self.port), timeout=2)
        healthy.settimeout(2)
        self.addCleanup(healthy.close)
        buffer = bytearray()

        hello = protocol.encode_message(
            {"type": "hello", "version": 1, "name": "Healthy"}
        )
        unknown = protocol.encode_message({"type": "unknown"})
        healthy.sendall(hello + unknown)
        self.assertEqual(self.receive(healthy, buffer)["type"], "welcome")
        rejected = self.receive(healthy, buffer)
        self.assertEqual((rejected["code"], rejected["fatal"]), ("unknown_type", False))

        team_change = protocol.encode_message({"type": "join_team", "team": "A"})
        healthy.sendall(team_change[:5])
        time.sleep(0.02)
        healthy.sendall(team_change[5:])
        lobby = self.receive(healthy, buffer)["lobby"]
        self.assertEqual(lobby["teams"], {"A": 1, "B": 0})

        oversized = socket.create_connection(("127.0.0.1", self.port), timeout=2)
        oversized.settimeout(2)
        self.addCleanup(oversized.close)
        oversized.sendall(b"x" * (protocol.MAX_LINE_BYTES + 1))
        error = self.receive(oversized, bytearray())
        self.assertEqual((error["code"], error["fatal"]), ("line_too_long", True))
        self.assertEqual(oversized.recv(1), b"")

        healthy.sendall(protocol.encode_message({"type": "unknown"}))
        rejected = self.receive(healthy, buffer)
        self.assertEqual((rejected["code"], rejected["fatal"]), ("unknown_type", False))
        self.assertTrue(self.server_thread.is_alive())

    def test_nonanswering_bot_scores_zero(self) -> None:
        alice = self.add_bot("Alice", "A", answers=[0])
        bob = self.add_bot("Bob", "B", answers=[None])
        self.server.events.put(("command", None, "start"))

        question = alice.receive_type("question")
        self.assertEqual(bob.receive_type("question"), question)
        self.assertEqual(alice.answer_question(question), 0)
        self.assertIsNone(bob.answer_question(question))
        self.assertEqual(alice.receive_type("answer_ack")["option"], 0)

        self.clock.advance(15)
        reveal = alice.receive_type("reveal")
        self.assertEqual(bob.receive_type("reveal"), reveal)
        self.assertEqual(reveal["round_points"]["B"], 0)
        self.assertEqual(reveal["round_points"]["A"], reveal["total_points"]["A"])
        self.assertNotIn(
            "Bob",
            [name for option in reveal["options"] for name in option["chosen_by"]],
        )

    def test_active_game_rejects_late_join_without_affecting_players(self) -> None:
        alice = self.add_bot("Alice", "A")
        bob = self.add_bot("Bob", "B")
        self.server.events.put(("command", None, "start"))
        alice_question = alice.receive_type("question")
        bob_question = bob.receive_type("question")
        self.assertEqual(alice_question, bob_question)

        late = socket.create_connection(("127.0.0.1", self.port), timeout=2)
        late.settimeout(2)
        self.addCleanup(late.close)
        protocol.send_message(
            late, {"type": "hello", "version": 1, "name": "Late"}
        )
        error = self.receive(late, bytearray())
        self.assertEqual((error["code"], error["fatal"]), ("game_in_progress", True))
        self.assertEqual(late.recv(1), b"")

        alice.answer_question(alice_question)
        bob.answer_question(bob_question)
        self.assertEqual(alice.receive_type("answer_ack")["option"], 0)
        self.assertEqual(bob.receive_type("answer_ack")["option"], 0)
        self.clock.advance(15)
        self.assertEqual(alice.receive_type("reveal")["number"], 1)
        self.assertEqual(bob.receive_type("reveal")["number"], 1)
        self.assertTrue(self.server_thread.is_alive())

    def test_six_bots_complete_three_vs_three_with_consistent_scores(self) -> None:
        bots = [
            self.add_bot(
                f"Player{index + 1}",
                "A" if index % 2 == 0 else "B",
                answers=[0],
            )
            for index in range(6)
        ]
        self.assertEqual(
            [bot.team for bot in bots], ["A", "B", "A", "B", "A", "B"]
        )
        self.bot_threads = [
            threading.Thread(target=bot.play_until_game_over) for bot in bots
        ]
        for thread in self.bot_threads:
            thread.start()
        self.server.events.put(("command", None, "start"))

        totals = {"A": 0, "B": 0}
        for round_number in range(1, 9):
            for bot in bots:
                bot.wait_for("answers_sent", round_number)
                bot.wait_for("acknowledgements_received", round_number)

            self.clock.advance(15)
            for bot in bots:
                bot.wait_for("reveals_received", round_number)

            reveal = bots[0].reveals[round_number - 1]
            self.assertTrue(all(bot.reveals[round_number - 1] == reveal for bot in bots))
            self.assertEqual(
                [option["points"] for option in reveal["options"]],
                sorted(
                    (option["points"] for option in reveal["options"]),
                    reverse=True,
                ),
            )
            chosen = [option for option in reveal["options"] if option["chosen_by"]]
            self.assertEqual(len(chosen), 1)
            self.assertEqual(
                set(chosen[0]["chosen_by"]), {bot.name for bot in bots}
            )
            expected_round = {"A": 3 * chosen[0]["points"], "B": 3 * chosen[0]["points"]}
            self.assertEqual(reveal["round_points"], expected_round)
            for team in ("A", "B"):
                totals[team] += expected_round[team]
            self.assertEqual(reveal["total_points"], totals)
            self.assertEqual(reveal["sudden_death"], round_number == 8)

            self.clock.advance(5)
            if round_number < 8:
                for bot in bots:
                    bot.wait_for("questions_received", round_number + 1)

        for bot in bots:
            bot.wait_for("game_overs_received", 1)
            self.assertIsNone(bot.failure)
            self.assertEqual(
                bot.result,
                {"type": "game_over", "winner": "draw", "scores": totals, "reason": "complete"},
            )
