import select
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path

import Hernia_CJ_LE4_2_protocol as protocol

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "Hernia_CJ_LE4_2_server.py"
QUESTIONS = ROOT / "data" / "questions.json"


class ServerProcessTests(unittest.TestCase):
    def setUp(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.process = subprocess.Popen(
            [
                sys.executable,
                str(SERVER),
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--questions",
                str(QUESTIONS),
            ],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.addCleanup(self.stop_server)
        self.buffers: dict[socket.socket, bytearray] = {}
        self.wait_until_listening()

    def wait_until_listening(self) -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                output, _ = self.process.communicate()
                self.fail(f"server exited during startup:\n{output}")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                    return
            except OSError:
                time.sleep(0.02)
        self.fail("server did not start listening")

    def stop_server(self) -> None:
        if self.process.poll() is None:
            assert self.process.stdin is not None
            self.process.stdin.write("quit\n")
            self.process.stdin.flush()
        try:
            output, _ = self.process.communicate(timeout=4)
        except subprocess.TimeoutExpired:
            self.process.kill()
            output, _ = self.process.communicate()
            self.fail(f"server did not stop after quit:\n{output}")
        if self.process.returncode not in (0, None):
            self.fail(f"server exited with {self.process.returncode}:\n{output}")
        self.output = output

    def connect(self) -> socket.socket:
        client = socket.create_connection(("127.0.0.1", self.port), timeout=2)
        client.settimeout(2)
        self.addCleanup(client.close)
        return client

    def send(self, client: socket.socket, message: dict) -> None:
        protocol.send_message(client, message)

    def receive(self, client: socket.socket) -> dict:
        message = protocol.recv_message(client, self.buffers.setdefault(client, bytearray()))
        self.assertIsNotNone(message)
        return message

    def register(self, client: socket.socket, name: str) -> dict:
        self.send(client, {"type": "hello", "version": 1, "name": name})
        return self.receive(client)

    def test_registration_lobby_balance_and_console_commands(self) -> None:
        alice = self.connect()
        welcome = self.register(alice, "Alice")
        self.assertEqual(welcome["type"], "welcome")
        self.assertEqual(welcome["player_id"], 1)
        self.assertEqual(welcome["lobby"]["players"][0]["name"], "Alice")

        bob = self.connect()
        bob_welcome = self.register(bob, "Bob")
        self.assertEqual(bob_welcome["type"], "welcome")
        self.assertEqual(self.receive(alice)["type"], "lobby_state")

        self.send(alice, {"type": "join_team", "team": "A"})
        self.assertEqual(self.receive(alice)["lobby"]["teams"], {"A": 1, "B": 0})
        self.assertEqual(self.receive(bob)["lobby"]["teams"], {"A": 1, "B": 0})

        self.send(bob, {"type": "join_team", "team": "A"})
        rejected = self.receive(bob)
        self.assertEqual((rejected["code"], rejected["fatal"]), ("team_full", False))

        self.send(bob, {"type": "join_team", "team": "B"})
        self.assertEqual(self.receive(alice)["lobby"]["teams"], {"A": 1, "B": 1})
        self.assertEqual(self.receive(bob)["lobby"]["can_start"], True)

        self.send(bob, {"type": "unknown"})
        rejected = self.receive(bob)
        self.assertEqual((rejected["code"], rejected["fatal"]), ("unknown_type", False))

        assert self.process.stdin is not None
        self.process.stdin.write("status\nhelp\nnot-a-command\n")
        self.process.stdin.flush()
        self.send(bob, {"type": "answer", "option": 0})
        self.assertEqual(self.receive(bob)["code"], "not_accepting_answers")
        bob.shutdown(socket.SHUT_RDWR)
        bob.close()
        departed = self.receive(alice)["lobby"]
        self.assertEqual(departed["teams"], {"A": 1, "B": 0})
        self.assertEqual([player["name"] for player in departed["players"]], ["Alice"])
        self.stop_server()
        self.assertIn("Phase: lobby", self.output)
        self.assertIn("Alice", self.output)
        self.assertIn("Commands: start, lobby, status, help, quit", self.output)
        self.assertIn("Unknown command: 'not-a-command'", self.output)
        self.assertEqual(self.receive(alice)["type"], "server_closing")

    def test_malformed_and_oversized_clients_do_not_affect_others(self) -> None:
        healthy = self.connect()
        self.assertEqual(self.register(healthy, "Stable")["type"], "welcome")

        malformed = self.connect()
        malformed.sendall(b"{bad json}\n")
        error = self.receive(malformed)
        self.assertEqual((error["code"], error["fatal"]), ("bad_json", True))
        self.assertEqual(malformed.recv(1), b"")

        oversized = self.connect()
        oversized.sendall(b"x" * (protocol.MAX_LINE_BYTES + 1))
        error = self.receive(oversized)
        self.assertEqual((error["code"], error["fatal"]), ("line_too_long", True))
        self.assertEqual(oversized.recv(1), b"")

        duplicate = self.connect()
        error = self.register(duplicate, "stable")
        self.assertEqual((error["code"], error["fatal"]), ("name_taken", True))
        self.assertEqual(duplicate.recv(1), b"")

        self.send(healthy, {"type": "unknown"})
        error = self.receive(healthy)
        self.assertEqual((error["code"], error["fatal"]), ("unknown_type", False))
        self.send(healthy, {"type": "join_team", "team": "A"})
        self.assertEqual(self.receive(healthy)["type"], "lobby_state")

    def test_non_hello_first_message_is_fatal(self) -> None:
        client = self.connect()
        self.send(client, {"type": "join_team", "team": "A"})
        error = self.receive(client)
        self.assertEqual((error["code"], error["fatal"]), ("bad_handshake", True))
        self.assertEqual(client.recv(1), b"")

    def test_invalid_hello_fields_are_fatal(self) -> None:
        bad_version = self.connect()
        self.send(bad_version, {"type": "hello", "version": True, "name": "Alice"})
        error = self.receive(bad_version)
        self.assertEqual((error["code"], error["fatal"]), ("bad_version", True))
        self.assertEqual(bad_version.recv(1), b"")

        bad_name = self.connect()
        self.send(bad_name, {"type": "hello", "version": 1, "name": "Bad\nName"})
        error = self.receive(bad_name)
        self.assertEqual((error["code"], error["fatal"]), ("bad_name", True))
        self.assertEqual(bad_name.recv(1), b"")

    def test_start_rejects_unbalanced_teams_without_sending_a_question(self) -> None:
        alice = self.connect()
        self.assertEqual(self.register(alice, "Alice")["type"], "welcome")
        self.send(alice, {"type": "join_team", "team": "A"})
        self.assertEqual(self.receive(alice)["type"], "lobby_state")

        assert self.process.stdin is not None
        self.process.stdin.write("start\n")
        self.process.stdin.flush()
        readable, _, _ = select.select([alice], [], [], 0.2)
        self.assertEqual(readable, [])

        self.stop_server()
        self.assertIn("Cannot start: teams must be equal size and at least 1 each", self.output)

    def test_silent_handshake_expires_after_ten_seconds(self) -> None:
        client = self.connect()
        client.settimeout(12)
        started = time.monotonic()
        self.assertEqual(client.recv(1), b"")
        elapsed = time.monotonic() - started
        self.assertGreaterEqual(elapsed, 9.5)
        self.assertLess(elapsed, 11.5)


if __name__ == "__main__":
    unittest.main()
