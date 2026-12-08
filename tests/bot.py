"""Headless protocol bot used by server integration tests."""

import socket
import threading
import time
from typing import Any

import Hernia_CJ_LE4_2_protocol as protocol


class BotError(Exception):
    pass


class Bot:
    def __init__(
        self,
        host: str,
        port: int,
        name: str,
        answers: list[int | None] | None = None,
        team: str | None = None,
    ) -> None:
        if team not in (None, "A", "B"):
            raise ValueError("team must be 'A', 'B', or None")
        self.name = name
        self.answers = answers or [0]
        self.team = None
        self.socket = socket.create_connection((host, port), timeout=5)
        self.socket.settimeout(30)
        self.buffer = bytearray()
        self.condition = threading.Condition()
        self.questions_received = 0
        self.answers_sent = 0
        self.acknowledgements_received = 0
        self.reveals_received = 0
        self.game_overs_received = 0
        self.errors_received = 0
        self.reveals: list[dict[str, Any]] = []
        self.result: dict[str, Any] | None = None
        self.failure: Exception | None = None
        self.errors: list[dict[str, Any]] = []

        self.send({"type": "hello", "version": 1, "name": name})
        welcome = self.receive()
        self._raise_if_error(welcome)
        if welcome.get("type") != "welcome":
            raise BotError(f"expected welcome, received {welcome.get('type')!r}")
        self.player_id = welcome["player_id"]
        if team is not None:
            self.join_team(team)

    def send(self, message: dict[str, Any]) -> None:
        protocol.send_message(self.socket, message)

    def receive(self) -> dict[str, Any]:
        message = protocol.recv_message(self.socket, self.buffer)
        if message is None:
            raise BotError("server closed the connection")
        return message

    def receive_type(self, expected: str) -> dict[str, Any]:
        while True:
            message = self.receive()
            if message.get("type") == "error":
                if message.get("fatal") is True:
                    self._raise_if_error(message)
                self._record_error(message)
                continue
            if message.get("type") == expected:
                return message

    def join_team(self, team: str) -> None:
        self.send({"type": "join_team", "team": team})
        while True:
            message = self.receive()
            self._raise_if_error(message)
            if message.get("type") != "lobby_state":
                continue
            player = next(
                (row for row in message["lobby"]["players"] if row["id"] == self.player_id),
                None,
            )
            if player is not None and player["team"] == team:
                self.team = team
                return

    def answer_question(self, question: dict[str, Any]) -> int | None:
        number = question["number"]
        answer = self.answers[min(number - 1, len(self.answers) - 1)]
        if answer is not None:
            self.send({"type": "answer", "option": answer})
            with self.condition:
                self.answers_sent += 1
                self.condition.notify_all()
        return answer

    def play_until_game_over(self) -> dict[str, Any]:
        try:
            while True:
                message = self.receive()
                kind = message.get("type")
                if kind == "question":
                    with self.condition:
                        self.questions_received += 1
                        self.condition.notify_all()
                    self.answer_question(message)
                elif kind == "answer_ack":
                    with self.condition:
                        self.acknowledgements_received += 1
                        self.condition.notify_all()
                elif kind == "reveal":
                    with self.condition:
                        self.reveals.append(message)
                        self.reveals_received += 1
                        self.condition.notify_all()
                elif kind in ("lobby_state", "player_left"):
                    continue
                elif kind == "game_over":
                    with self.condition:
                        self.result = message
                        self.game_overs_received += 1
                        self.condition.notify_all()
                    return message
                elif kind == "error":
                    if message.get("fatal") is True:
                        self._raise_if_error(message)
                    self._record_error(message)
                elif kind == "server_closing":
                    raise BotError(str(message.get("message", "server is closing")))
                else:
                    raise BotError(f"unexpected message type {kind!r}")
        except (OSError, protocol.ProtocolError, BotError) as exc:
            with self.condition:
                self.failure = exc
                self.condition.notify_all()
            raise

    def wait_for(self, attribute: str, count: int, timeout: float = 5) -> None:
        deadline = time.monotonic() + timeout
        with self.condition:
            while getattr(self, attribute) < count:
                if self.failure is not None:
                    raise BotError(str(self.failure)) from self.failure
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"timed out waiting for {attribute} >= {count}")
                self.condition.wait(remaining)

    def close(self) -> None:
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.socket.close()

    @staticmethod
    def _raise_if_error(message: dict[str, Any]) -> None:
        if message.get("type") == "error":
            raise BotError(f"{message.get('code')}: {message.get('message')}")

    def _record_error(self, message: dict[str, Any]) -> None:
        with self.condition:
            self.errors.append(message)
            self.errors_received += 1
            self.condition.notify_all()
