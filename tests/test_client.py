import queue
import select
import socket
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import Hernia_CJ_LE4_2_protocol as protocol
from Sabandal_SP_LE4_2_client import Client, _endpoint, _read


class NetworkTests(unittest.TestCase):
    def test_input_fields(self):
        self.assertEqual(_endpoint("127.0.0.1", "5050", " Jo "), ("127.0.0.1", 5050, "Jo"))
        for args in [("invalid", "5050", "Jo"), ("127.0.0.1", "65536", "Jo"),
                     ("127.0.0.1", "1", "x\x01y"), ("127.0.0.1", "1", " ")]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                _endpoint(*args)

    def test_reader_orders_messages_before_eof(self):
        events = queue.Queue()
        sender, receiver = socket.socketpair()
        with sender, receiver:
            worker = threading.Thread(target=_read, args=(receiver, events), daemon=True)
            worker.start()
            sender.sendall(b'{"type":"one"}\n{"type":"two"}\n')
            sender.shutdown(socket.SHUT_WR)
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual([events.get_nowait(), events.get_nowait()],
                             [{"type": "one"}, {"type": "two"}])
            self.assertIn("closed", events.get_nowait())

    def test_connect_deadline(self):
        client = Mock()
        client.state = "connecting"
        client.deadline = time.monotonic() - 1
        Client._poll(client)
        client._disconnect.assert_called_once_with("Connection timed out after 5 seconds.")
        client.root.after.assert_called_once_with(50, client._poll)


class LobbySessionTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        self.root.withdraw()
        self.client = Client(self.root)
        self.addCleanup(self.client.close)
        self.listener = socket.socket()
        self.addCleanup(self.listener.close)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen()
        self.listener.settimeout(2)
        self.client.port.set(str(self.listener.getsockname()[1]))
        self.client.name.set("Jo")
        self.client.connect()
        self.peer, _ = self.listener.accept()
        self.addCleanup(self.peer.close)
        self.peer.settimeout(2)
        self.wait_for(lambda: self.client.state == "registering")
        self.buffer = bytearray()
        self.assertEqual(protocol.recv_message(self.peer, self.buffer),
                         {"type": "hello", "version": 1, "name": "Jo"})

    def wait_for(self, condition):
        deadline = time.monotonic() + 3
        while not condition() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.005)
        self.assertTrue(condition())

    def texts(self, widget):
        labels = []
        for child in widget.winfo_children():
            if isinstance(child, tk.Label):
                labels.append(child.cget("text"))
            labels.extend(self.texts(child))
        return labels

    def test_registration_team_update_and_errors(self):
        lobby = {"players": [{"id": 7, "name": "Jo", "team": None}],
                 "teams": {"A": 0, "B": 0}, "can_start": False}
        protocol.send_message(self.peer, {"type": "welcome", "version": 1, "player_id": 7,
                                         "name": "Jo", "team": None, "lobby": lobby})
        self.wait_for(lambda: self.client.state == "lobby")
        self.assertIn("Unassigned · Jo (you)", self.texts(self.client.body))
        self.client._join("A")
        self.assertEqual(protocol.recv_message(self.peer, self.buffer),
                         {"type": "join_team", "team": "A"})
        lobby["players"][0]["team"] = "A"
        lobby["teams"]["A"] = 1
        protocol.send_message(self.peer, {"type": "lobby_state", "lobby": lobby})
        self.wait_for(lambda: "Jo  (you)" in self.texts(self.client.body))
        protocol.send_message(self.peer, {"type": "error", "fatal": False, "code": "team_full",
                                         "message": "Team full"})
        self.wait_for(lambda: self.client.notice.get() == "Team full")
        self.assertEqual(self.client.state, "lobby")
        protocol.send_message(self.peer, {"type": "error", "fatal": True, "code": "bad_field",
                                         "message": "Session ended"})
        self.peer.shutdown(socket.SHUT_WR)
        self.wait_for(lambda: self.client.state == "offline")
        self.assertEqual(self.client.notice.get(), "Session ended")
        self.assertIsNone(self.client.sock)

    def test_close_releases_socket_while_waiting_for_welcome(self):
        self.client.close()
        self.assertEqual(self.peer.recv(1), b"")

    def send(self, kind, **fields):
        protocol.send_message(self.peer, {"type": kind, **fields})

    def register(self):
        self.lobby = {"players": [{"id": 7, "name": "Jo", "team": "A"}],
                      "teams": {"A": 1, "B": 0}, "can_start": False}
        self.send("welcome", version=1, player_id=7, name="Jo", team="A", lobby=self.lobby)
        self.wait_for(lambda: self.client.state == "lobby")

    def question(self, sudden=False):
        self.options = ["Read a book", "Call a friend", "Watch a movie", "Go outside", "Bake"]
        self.send("question", number=8 if sudden else 1, total=7, sudden_death=sudden,
                  text="What would you do on a rainy afternoon?", options=self.options,
                  time_limit=15)
        self.wait_for(lambda: self.client.state == "question")

    def reveal(self, sudden=False):
        rows = [{"text": self.options[i], "points": points, "chosen_by": picks}
                for i, points, picks in [(2, 40, ["Jo", "Lee"]), (1, 20, []), (0, 20, []),
                                          (3, 12, []), (4, 8, [])]]
        self.send("reveal", number=8 if sudden else 1, sudden_death=sudden, options=rows,
                  round_points={"A": 40, "B": 0}, total_points={"A": 140, "B": 100}, next_in=5)
        self.wait_for(lambda: self.client.state == "reveal")

    def test_answer_reveal_result_and_rematch(self):
        self.register()
        self.question()
        c = self.client
        self.assertEqual([b["text"] for b in c.buttons], self.options)
        self.assertIn("15 s", c.clock_text.get())
        c.buttons[2].invoke()
        c.buttons[1].invoke()
        answer = protocol.recv_message(self.peer, self.buffer)
        self.assertEqual(answer, {"type": "answer", "option": 2})
        self.assertFalse(self.buffer or select.select([self.peer], [], [], 0)[0])
        c.phase_end = time.monotonic()
        c._countdown()
        self.send("answer_ack", option=2)
        self.wait_for(lambda: c.notice.get() == "Answer accepted.")
        self.send("player_left", player_id=9, name="Kim", team="B")
        self.wait_for(lambda: "Kim left Team B." in self.texts(c.body))
        self.assertEqual(c.notice.get(), "Answer accepted.")
        self.reveal()
        for label in ["1.  Watch a movie", "40 pts", "Jo, Lee", "No picks",
                      "Team A\n140 total\n+40 this round"]:
            self.assertIn(label, self.texts(c.body))
        c.phase_end = time.monotonic()
        c._countdown()
        self.assertEqual(c.state, "reveal")
        self.send("game_over", winner="A", scores={"A": 140, "B": 100}, reason="complete")
        self.wait_for(lambda: c.state == "game_over")
        self.assertIn("Team A wins!", self.texts(c.body))
        self.question()
        self.assertIsNone(c.selected)
        c.buttons[0].invoke()
        answer = protocol.recv_message(self.peer, self.buffer)
        self.assertEqual(answer, {"type": "answer", "option": 0})
        self.send("game_over", winner="B", scores={"A": 40, "B": 0}, reason="team_empty")
        self.wait_for(lambda: "Team B wins!" in self.texts(c.body))
        self.assertIn("A team ran out of players.", self.texts(c.body))
        self.send("lobby_state", lobby=self.lobby)
        self.wait_for(lambda: c.state == "lobby")
        self.assertIsNone(c.phase_end)

    def test_expiry_rejection_and_malformed_reveal(self):
        self.register()
        self.question()
        c = self.client
        c.phase_end = time.monotonic()
        c.buttons[0].invoke()
        self.assertTrue(all(b["state"] == "disabled" for b in c.buttons))
        self.assertFalse(select.select([self.peer], [], [], 0)[0])
        self.send("error", code="not_accepting_answers", fatal=False, message="Round closed")
        self.wait_for(lambda: c.notice.get() == "Round closed")
        self.send("reveal", number=1, sudden_death=False, options=[], next_in=5)
        self.wait_for(lambda: c.state == "offline")
        self.assertIn("Invalid reveal", c.notice.get())

    def test_sudden_death_and_gui_sizes(self):
        self.register()
        self.root.deiconify()
        self.question(sudden=True)
        self.assertIn("Sudden death", self.texts(self.client.body))
        self.check_sizes()
        self.reveal(sudden=True)
        self.check_sizes()
        self.send("game_over", winner="draw", scores={"A": 140, "B": 140}, reason="complete")
        self.wait_for(lambda: self.client.state == "game_over")
        self.check_sizes()
        for label in ["Draw", "After sudden death"]:
            self.assertIn(label, self.texts(self.client.body))
        self.peer.shutdown(socket.SHUT_WR)
        self.wait_for(lambda: self.client.state == "offline")
        self.assertIn("closed", self.client.notice.get())

    def test_gameplay_send_failure(self):
        self.register()
        self.question()
        with patch("Hernia_CJ_LE4_2_protocol.send_message", side_effect=protocol.SendTimeout("Send timed out")):
            self.client.buttons[0].invoke()
        self.assertEqual(self.client.state, "offline")
        self.assertEqual(self.client.notice.get(), "Send timed out")

    def test_long_content_and_duplicate_rejection(self):
        self.register()
        self.root.deiconify()
        self.send("question", number=7, total=7, sudden_death=False, text="Long prompt " * 13,
                  options=[("Long answer " * 5)[:56] + str(i) for i in range(5)], time_limit=15)
        self.wait_for(lambda: self.client.state == "question")
        self.check_sizes()
        self.client.buttons[4].invoke()
        self.send("error", code="already_answered", fatal=False, message="Already answered")
        self.wait_for(lambda: self.client.notice.get() == "Already answered")
        self.assertTrue(all(b["state"] == "disabled" for b in self.client.buttons))
        rows = [{"text": ("Long answer " * 5)[:56] + str(i), "points": points, "chosen_by": []}
                for i, points in enumerate([30, 25, 20, 15, 10])]
        rows[4]["chosen_by"] = ["Jo"] + ["Player number " + str(i) for i in range(5)]
        self.send("reveal", number=7, sudden_death=False, options=rows,
                  round_points={"A": 30, "B": 30}, total_points={"A": 60, "B": 60}, next_in=5)
        self.wait_for(lambda: self.client.state == "reveal")
        self.check_sizes()
        self.send("server_closing", message="Host ended session")
        self.wait_for(lambda: self.client.state == "offline")
        self.assertEqual(self.client.notice.get(), "Host ended session")

    def check_sizes(self):
        for size in ("680x600", "490x470"):
            self.root.geometry(size)
            self.root.update()
            canvas = next(w for w in self.client.body.winfo_children() if isinstance(w, tk.Canvas))
            self.assertTrue(canvas.winfo_ismapped())
            self.assertGreater(canvas.winfo_height(), 80)
            self.assertLessEqual(canvas.bbox("all")[2], canvas.winfo_width())
