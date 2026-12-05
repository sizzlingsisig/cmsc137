import queue
import socket
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import Mock

import protocol
from client import Client, _endpoint, _read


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
