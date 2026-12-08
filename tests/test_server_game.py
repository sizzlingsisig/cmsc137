import threading
import time
import unittest

from Aspera_EJ_LE4_2_game import load_questions
from Hernia_CJ_LE4_2_server import Server
from tests.bot import Bot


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


class ServerGameTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        questions = load_questions("data/questions.json")
        self.server = Server("127.0.0.1", 0, questions, clock=self.clock)
        self.server._console_loop = lambda: None
        self.server_thread = threading.Thread(target=self.server.serve_forever)
        self.server_thread.start()
        self.bots: list[Bot] = []
        self.game_threads: list[threading.Thread] = []
        self.addCleanup(self.stop_server)

        port = self.server.listener.getsockname()[1]
        self.alice = self.add_bot(port, "Alice")
        self.bob = self.add_bot(port, "Bob")
        self.alice.join_team("A")
        self.bob.join_team("B")

    def add_bot(self, port: int, name: str) -> Bot:
        bot = Bot("127.0.0.1", port, name, answers=[0])
        self.bots.append(bot)
        return bot

    def stop_server(self) -> None:
        for bot in self.bots:
            bot.close()
        self.server.events.put(("command", None, "quit"))
        self.server_thread.join(3)
        for thread in self.game_threads:
            thread.join(3)
        self.assertFalse(self.server_thread.is_alive(), "server did not stop")
        self.assertTrue(all(not thread.is_alive() for thread in self.game_threads))

    def start_bot_threads(self, bots: list[Bot]) -> None:
        for bot in bots:
            thread = threading.Thread(target=bot.play_until_game_over)
            thread.start()
            self.game_threads.append(thread)

    def test_disconnect_continues_until_a_team_is_empty(self) -> None:
        port = self.server.listener.getsockname()[1]
        cara = self.add_bot(port, "Cara")
        dana = self.add_bot(port, "Dana")
        cara.join_team("A")
        dana.join_team("B")

        self.server.events.put(("command", None, "start"))
        for bot in (self.alice, self.bob, cara, dana):
            bot.receive_type("question")

        cara.close()
        for bot in (self.alice, self.bob, dana):
            departure = bot.receive_type("player_left")
            self.assertEqual((departure["name"], departure["team"]), ("Cara", "A"))
        self.assertEqual(self.server.game.phase, "question")
        self.assertEqual(self.server.game.team_counts(), {"A": 1, "B": 2})

        self.alice.close()
        for bot in (self.bob, dana):
            departure = bot.receive_type("player_left")
            self.assertEqual((departure["name"], departure["team"]), ("Alice", "A"))
            result = bot.receive_type("game_over")
            self.assertEqual((result["winner"], result["reason"]), ("B", "team_empty"))

    def test_full_game_rematch_disconnect_and_lobby(self) -> None:
        self.server.events.put(("command", None, "start"))
        self.start_bot_threads([self.alice, self.bob])

        for number in range(1, 9):
            self.alice.wait_for("answers_sent", number)
            self.bob.wait_for("answers_sent", number)
            self.alice.wait_for("acknowledgements_received", number)
            self.bob.wait_for("acknowledgements_received", number)

            if number == 1:
                # Both bots already picked, so the window closed early and the
                # reveal began before this duplicate can be processed.
                self.alice.send({"type": "answer", "option": 0})
                self.alice.wait_for("errors_received", 1)
                self.assertEqual(self.alice.errors[0]["code"], "not_accepting_answers")

            self.clock.advance(15)
            self.alice.wait_for("reveals_received", number)
            self.bob.wait_for("reveals_received", number)
            alice_reveal = self.alice.reveals[number - 1]
            bob_reveal = self.bob.reveals[number - 1]
            self.assertEqual(alice_reveal, bob_reveal)
            self.assertEqual(alice_reveal["next_in"], 5)
            points = [option["points"] for option in alice_reveal["options"]]
            self.assertEqual(points, sorted(points, reverse=True))
            self.assertEqual(
                alice_reveal["round_points"]["A"],
                alice_reveal["round_points"]["B"],
            )

            if number == 1:
                self.bob.send({"type": "answer", "option": 0})
                self.bob.wait_for("errors_received", 1)
                self.assertEqual(self.bob.errors[0]["code"], "not_accepting_answers")

            self.clock.advance(5)
            if number < 8:
                self.alice.wait_for("questions_received", number + 1)
                self.bob.wait_for("questions_received", number + 1)

        self.alice.wait_for("game_overs_received", 1)
        self.bob.wait_for("game_overs_received", 1)
        self.assertEqual(self.alice.result["winner"], "draw")
        self.assertEqual(self.alice.result["reason"], "complete")
        self.assertEqual(len(self.alice.reveals), 8)
        self.assertTrue(self.alice.reveals[-1]["sudden_death"])

        self.server.events.put(("command", None, "start"))
        alice_question = self.alice.receive_type("question")
        bob_question = self.bob.receive_type("question")
        self.assertEqual(alice_question["number"], 1)
        self.assertEqual(bob_question["number"], 1)
        self.assertEqual(self.server.game.scores, {"A": 0, "B": 0})

        self.alice.close()
        departure = self.bob.receive_type("player_left")
        self.assertEqual((departure["name"], departure["team"]), ("Alice", "A"))
        result = self.bob.receive_type("game_over")
        self.assertEqual((result["winner"], result["reason"]), ("B", "team_empty"))

        self.server.events.put(("command", None, "lobby"))
        lobby = self.bob.receive_type("lobby_state")["lobby"]
        self.assertEqual(lobby["teams"], {"A": 0, "B": 1})
        self.assertEqual(self.server.game.phase, "lobby")
        self.assertEqual(self.server.game.scores, {"A": 0, "B": 0})

        port = self.server.listener.getsockname()[1]
        cara = self.add_bot(port, "Cara")
        cara.join_team("A")
        self.server.events.put(("command", None, "start"))
        self.bob.receive_type("question")
        cara.receive_type("question")

        self.bob.close()
        departure = cara.receive_type("player_left")
        self.assertEqual((departure["name"], departure["team"]), ("Bob", "B"))
        result = cara.receive_type("game_over")
        self.assertEqual((result["winner"], result["reason"]), ("A", "team_empty"))

        cara.close()
        deadline = time.monotonic() + 3
        while self.server.game.players and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(self.server.game.players)
        self.assertEqual(self.server.game.phase, "lobby")

        jo = self.add_bot(port, "Jo")
        self.assertEqual(jo.player_id, 4)


if __name__ == "__main__":
    unittest.main()
