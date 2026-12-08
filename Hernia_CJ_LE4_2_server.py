# Hernia CJ — Mini Project — server role
"""Authoritative TCP server for Survey Showdown."""

import argparse
import logging
import queue
import socket
import sys
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable

import Hernia_CJ_LE4_2_protocol as protocol
from Aspera_EJ_LE4_2_game import Game, GameError, load_questions

# Deadlines: 10s handshake, 0.2s accept poll, 0.1s loop fallback.
HANDSHAKE_SECONDS = 10
ACCEPT_TIMEOUT = 0.2
LOOP_TIMEOUT = 0.1

# One logger shared by the accept, game, and console threads.
logger = logging.getLogger("survey_showdown.server")


# Validate a trimmed name without touching the socket.
def _name_problem(name: str) -> str | None:
    """Return the rule a trimmed name breaks, or None when it is valid."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return "name must be valid UTF-8"
    if not 1 <= len(name) <= 16 or any(unicodedata.category(char) == "Cc" for char in name):
        return "name must be 1-16 characters without controls"
    return None


# One reader thread per client:
# 1. Queue each parsed message with its socket.
# 2. Queue a disconnect on EOF, bad framing, or socket error.
def _read_client(
    sock: socket.socket,
    events: queue.Queue[tuple[str, socket.socket | None, Any]],
) -> None:
    buffer = bytearray()
    try:
        while (message := protocol.recv_message(sock, buffer)) is not None:
            events.put(("message", sock, message))
        events.put(("disconnect", sock, None))
    except protocol.LineTooLong as exc:
        events.put(("protocol_error", sock, ("line_too_long", str(exc))))
    except protocol.BadMessage as exc:
        events.put(("protocol_error", sock, ("bad_json", str(exc))))
    except (protocol.ConnectionClosed, OSError) as exc:
        events.put(("disconnect", sock, str(exc)))


# Accept loop plus a game loop; readers only enqueue events.
class Server:
    # Prepare shared state and bind the listener:
    # 1. Store questions, clock, and the event queue.
    # 2. Track clients and handshake deadlines.
    # 3. Bind with SO_REUSEADDR and set a short accept timeout.
    def __init__(
        self,
        host: str,
        port: int,
        questions: list[dict[str, Any]],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.questions = questions
        self.clock = clock
        self.events: queue.Queue[tuple[str, socket.socket | None, Any]] = queue.Queue()
        self.stopping = threading.Event()
        self.clients: dict[socket.socket, int | None] = {}
        self.handshake_deadlines: dict[socket.socket, float] = {}
        self.game: Game | None = None
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.listener.bind((host, port))
            self.listener.listen()
            self.listener.settimeout(ACCEPT_TIMEOUT)
        except OSError:
            self.listener.close()
            raise

    # Run the accept loop:
    # 1. Start the game and console threads.
    # 2. Accept clients and spawn a reader for each.
    # 3. On shutdown, close the listener and join the game thread.
    def serve_forever(self) -> None:
        game_thread = threading.Thread(target=self._game_loop, name="game-loop")
        console_thread = threading.Thread(
            target=self._console_loop, name="console", daemon=True
        )
        game_thread.start()
        console_thread.start()
        logger.info("Listening on %s:%s", *self.listener.getsockname()[:2])

        try:
            while not self.stopping.is_set():
                try:
                    client, address = self.listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    if not self.stopping.is_set():
                        logger.exception("Accept loop failed")
                        self._queue_quit()
                    break

                self.events.put(("accepted", client, (address, time.monotonic())))
                threading.Thread(
                    target=_read_client,
                    args=(client, self.events),
                    name="client-reader",
                    daemon=True,
                ).start()
        except KeyboardInterrupt:
            self._queue_quit()
        finally:
            if not self.stopping.is_set():
                self._queue_quit()
            self.listener.close()
            game_thread.join()

    # Sole owner of game state: handle events, expire handshakes, advance timers.
    def _game_loop(self) -> None:
        self.game = Game(clock=self.clock, questions=self.questions)
        while not self.stopping.is_set():
            try:
                event = self.events.get(timeout=self._next_wait())
            except queue.Empty:
                pass
            else:
                self._handle_event(event)
            self._expire_handshakes()
            if not self.stopping.is_set():
                self._tick_game()

    # Sleep until the earliest handshake or phase deadline.
    def _next_wait(self) -> float:
        waits = [
            max(0.0, deadline - time.monotonic())
            for deadline in self.handshake_deadlines.values()
        ]
        game = self._game()
        if game.phase == "question" and game.answer_deadline is not None:
            waits.append(max(0.0, game.answer_deadline - game.clock()))
        elif game.phase == "reveal" and game.reveal_until is not None:
            waits.append(max(0.0, game.reveal_until - game.clock()))
        return min([LOOP_TIMEOUT, *waits])

    # Broadcast any phase transition reported by the game.
    def _tick_game(self) -> None:
        game = self._game()
        transition = game.tick()
        if transition == "question":
            self._broadcast_question()
        elif transition == "reveal":
            logger.info("Question %s revealed", game.question_number)
            self._broadcast({"type": "reveal", **game.reveal_state()})
        elif transition == "game_over":
            self._announce_game_over(game.game_over_state())

    # Send the current question to every registered player.
    def _broadcast_question(self) -> None:
        state = self._game().question_state()
        logger.info(
            "Question started: number=%s sudden_death=%s",
            state["number"],
            state["sudden_death"],
        )
        self._broadcast({"type": "question", **state})

    # Log and broadcast the final result.
    def _announce_game_over(self, result: dict[str, Any]) -> None:
        logger.info(
            "Game over: winner=%s reason=%s scores=%s",
            result["winner"],
            result["reason"],
            result["scores"],
        )
        self._broadcast({"type": "game_over", **result})

    # Route accepts, messages, protocol errors, disconnects, and commands.
    def _handle_event(self, event: tuple[str, socket.socket | None, Any]) -> None:
        event_type, client, event_data = event
        if event_type == "accepted":
            assert client is not None
            address, accepted_at = event_data
            self.clients[client] = None
            self.handshake_deadlines[client] = accepted_at + HANDSHAKE_SECONDS
            logger.info("Connection accepted from %s", address)
            if time.monotonic() >= self.handshake_deadlines[client]:
                self._remove_client(client, broadcast=False)
        elif event_type == "message":
            assert client is not None
            self._handle_message(client, event_data)
        elif event_type == "protocol_error":
            assert client is not None
            error_code, message = event_data
            logger.warning("Protocol error from %s: %s", self._peer(client), message)
            self._send_error(client, error_code, message, fatal=True)
        elif event_type == "disconnect":
            assert client is not None
            self._remove_client(client)
        elif event_type == "command":
            self._handle_command(event_data)

    # Validate message order:
    # 1. Ignore unknown sockets and expired handshakes.
    # 2. Require hello as the first message.
    # 3. Route later messages by type.
    def _handle_message(self, client: socket.socket, message: dict[str, Any]) -> None:
        if client not in self.clients:
            return
        deadline = self.handshake_deadlines.get(client)
        if deadline is not None:
            if time.monotonic() >= deadline:
                logger.info("Handshake timed out for %s", self._peer(client))
                self._remove_client(client, broadcast=False)
                return
            if message["type"] != "hello":
                self._send_error(
                    client, "bad_handshake", "the first message must be hello", fatal=True
                )
                return
            self._register(client, message)
            return

        if message["type"] == "hello":
            self._send_error(
                client, "bad_field", "hello has already been accepted", fatal=False
            )
        elif message["type"] == "join_team":
            self._join_team(client, message)
        elif message["type"] == "answer":
            self._answer(client, message)
        else:
            self._send_error(
                client, "unknown_type", f"unknown message type {message['type']!r}",
                fatal=False,
            )

    # Register a new player:
    # 1. Validate version and name.
    # 2. Ask the game for an id; reject duplicates.
    # 3. Send welcome and refresh everyone else's lobby.
    def _register(self, client: socket.socket, message: dict[str, Any]) -> None:
        if type(message.get("version")) is not int or message["version"] != 1:
            self._send_error(client, "bad_version", "protocol version must be 1", True)
            return

        name = message.get("name")
        if not isinstance(name, str):
            self._send_error(client, "bad_name", "name must be a string", True)
            return
        name = name.strip()
        problem = _name_problem(name)
        if problem is not None:
            self._send_error(client, "bad_name", problem, True)
            return

        game = self._game()
        try:
            player = game.add_player(name)
        except GameError as exc:
            self._send_error(client, exc.code, str(exc), fatal=True)
            return

        self.clients[client] = player.id
        self.handshake_deadlines.pop(client, None)
        logger.info("Player joined: id=%s name=%r", player.id, player.name)
        self._send(
            client,
            {
                "type": "welcome",
                "version": 1,
                "player_id": player.id,
                "name": player.name,
                "team": player.team,
                "lobby": game.lobby_state(),
            },
        )
        self._broadcast_lobby(exclude=client)

    # Apply a team move and rebroadcast only if it changed.
    def _join_team(self, client: socket.socket, message: dict[str, Any]) -> None:
        player_id = self.clients[client]
        assert player_id is not None
        game = self._game()
        player = game.players.get(player_id)
        if player is None:
            self._remove_client(client)
            return
        previous_team = player.team
        try:
            game.join_team(player_id, message.get("team"))
        except GameError as exc:
            self._send_error(client, exc.code, str(exc), fatal=False)
            return

        if player.team != previous_team:
            logger.info("Player moved: id=%s team=%s", player.id, player.team)
            self._broadcast_lobby()

    # Let the game validate the pick, then acknowledge or reject it.
    def _answer(self, client: socket.socket, message: dict[str, Any]) -> None:
        player_id = self.clients[client]
        assert player_id is not None
        option = message.get("option")
        try:
            self._game().answer(player_id, option)
        except GameError as exc:
            self._send_error(client, exc.code, str(exc), fatal=False)
            return

        logger.info("Player answered: id=%s option=%s", player_id, option)
        self._send(client, {"type": "answer_ack", "option": option})

    # Console commands:
    # 1. help and status print information.
    # 2. start and lobby change the game and broadcast.
    # 3. quit notifies clients and stops the loop.
    def _handle_command(self, command: str) -> None:
        command = command.strip().casefold()
        if not command:
            return
        if command == "help":
            print("Commands: start, lobby, status, help, quit", flush=True)
        elif command == "status":
            game = self._game()
            counts = game.team_counts()
            print(
                f"Phase: {game.phase}; Team A: {counts['A']}; Team B: {counts['B']}; "
                f"Scores: A={game.scores['A']} B={game.scores['B']}",
                flush=True,
            )
            if game.players:
                for player in game.players.values():
                    team = player.team if player.team is not None else "unassigned"
                    print(
                        f"  [{player.id}] {player.name} (Team {team})",
                        flush=True,
                    )
            else:
                print("  No connected players.", flush=True)
        elif command == "start":
            try:
                self._game().start()
            except GameError as exc:
                logger.warning("Start refused: %s", exc)
                print(f"Cannot start: {exc}", flush=True)
            else:
                logger.info("Game started")
                self._broadcast_question()
        elif command == "lobby":
            try:
                self._game().lobby()
            except GameError as exc:
                logger.warning("Lobby command refused: %s", exc)
                print(f"Cannot return to lobby: {exc}", flush=True)
            else:
                logger.info("Returned to lobby")
                self._broadcast_lobby()
        elif command == "quit":
            logger.info("Shutting down")
            for client in list(self.clients):
                self._send(client, {"type": "server_closing", "message": "Server shutting down"})
            for client in list(self.clients):
                self._remove_client(client, broadcast=False)
            self.stopping.set()
        else:
            print(f"Unknown command: {command!r}. Type 'help' for commands.", flush=True)

    # Send the roster snapshot to all or one excluded client.
    def _broadcast_lobby(self, exclude: socket.socket | None = None) -> None:
        self._broadcast(
            {"type": "lobby_state", "lobby": self._game().lobby_state()},
            exclude=exclude,
        )

    # Send a message to registered clients only.
    def _broadcast(
        self, message: dict[str, Any], exclude: socket.socket | None = None
    ) -> None:
        for client, player_id in list(self.clients.items()):
            if player_id is not None and client is not exclude:
                self._send(client, message)

    # Reply with a coded error; fatal errors also close the socket.
    def _send_error(
        self, client: socket.socket, error_code: str, message: str, fatal: bool
    ) -> None:
        logger.warning(
            "Rejected message from %s: %s (%s)", self._peer(client), error_code, message
        )
        self._send(
            client,
            {"type": "error", "code": error_code, "message": message, "fatal": fatal},
        )
        if fatal:
            self._remove_client(client)

    # Send one frame, queueing a disconnect if the peer is gone.
    def _send(self, client: socket.socket, message: dict[str, Any]) -> None:
        try:
            protocol.send_message(client, message)
        except (protocol.ProtocolError, OSError) as exc:
            logger.warning("Send to %s failed: %s", self._peer(client), exc)
            self.events.put(("disconnect", client, None))

    # Drop connections that never sent hello in time.
    def _expire_handshakes(self) -> None:
        now = time.monotonic()
        expired_clients = [
            client
            for client, deadline in self.handshake_deadlines.items()
            if now >= deadline
        ]
        for client in expired_clients:
            logger.info("Handshake timed out for %s", self._peer(client))
            self._remove_client(client, broadcast=False)

    # Remove a client:
    # 1. Clear it from the maps and close the socket.
    # 2. Update the game roster.
    # 3. Broadcast lobby, departure, or team-empty results.
    def _remove_client(
        self, client: socket.socket, broadcast: bool = True
    ) -> None:
        was_registered = client in self.clients and self.clients[client] is not None
        player_id = self.clients.pop(client, None)
        self.handshake_deadlines.pop(client, None)
        try:
            client.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        client.close()

        if not was_registered or player_id is None:
            return
        game = self._game()
        # Snapshot the phase to detect a game-over transition below.
        phase = game.phase
        player = game.remove_player(player_id)
        if player is not None:
            logger.info("Player disconnected: id=%s name=%r", player.id, player.name)
            if not broadcast:
                return
            if phase == "lobby":
                if game.phase == "lobby":
                    self._broadcast_lobby()
                return
            if player.team in ("A", "B") and game.players:
                self._broadcast(
                    {
                        "type": "player_left",
                        "player_id": player.id,
                        "name": player.name,
                        "team": player.team,
                    }
                )
            if phase in ("question", "reveal") and game.phase == "game_over":
                self._announce_game_over(game.game_over_state())

    # Readable address for logs, even after disconnect.
    def _peer(self, client: socket.socket) -> str:
        try:
            return str(client.getpeername())
        except OSError:
            return "disconnected client"

    # Assert the game loop created the game before use.
    def _game(self) -> Game:
        assert self.game is not None
        return self.game

    # Enqueue a quit command from the accept loop or console.
    def _queue_quit(self) -> None:
        self.events.put(("command", None, "quit"))

    # Forward console lines to the game loop; EOF means quit.
    def _console_loop(self) -> None:
        for line in sys.stdin:
            self.events.put(("command", None, line))
        self._queue_quit()


# argparse type for a valid TCP port.
def _port(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("port must be an integer") from exc
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return port


# Start the server:
# 1. Parse host, port, and question-bank options.
# 2. Configure logging and load the validated bank.
# 3. Bind and run the accept loop.
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Survey Showdown server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=_port, default=5050)
    parser.add_argument(
        "--questions",
        default=str(Path(__file__).resolve().parent / "data" / "questions.json"),
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        questions = load_questions(args.questions)
        server = Server(args.host, args.port, questions)
    except (OSError, ValueError) as exc:
        logger.error("Could not start server: %s", exc)
        return 1

    server.serve_forever()
    return 0


# Run only when launched as a script.
if __name__ == "__main__":
    raise SystemExit(main())
