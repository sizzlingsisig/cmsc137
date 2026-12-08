# Sabandal SP — Mini Project — client role
"""Survey Showdown desktop client."""

import errno
import ipaddress
import math
import queue
import select
import socket
import threading
import time
import tkinter as tk
import unicodedata
from tkinter import font
from typing import Any

import Hernia_CJ_LE4_2_protocol as protocol

# Palette shared by every Tk screen.
NAVY = "#101a30"
PANEL = "#1d2c47"
WHITE = "#f6f8ff"
MUTED = "#bdcee7"
BLUE = "#76baff"
RED = "#ff969c"
GOLD = "#ffda80"


# Reader thread: queue frames as events; a string means disconnect.
def _read(sock: socket.socket, events: queue.Queue) -> None:
    buffer = bytearray()
    try:
        while (message := protocol.recv_message(sock, buffer)) is not None:
            events.put(message)
        reason = "The server closed the connection."
    except (protocol.ProtocolError, OSError) as exc:
        reason = str(exc)
    events.put(reason)


# Validate the connect form:
# 1. Parse Server IP as IPv4.
# 2. Parse a port from 1 to 65535.
# 3. Trim the name and reject controls or empty text.
def _endpoint(host: str, port: str, name: str) -> tuple[str, int, str]:
    try:
        address = str(ipaddress.IPv4Address(host.strip()))
    except ValueError:
        raise ValueError("Enter a valid IPv4 address.") from None
    if not port.strip().isascii() or not port.strip().isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("Enter a port from 1 to 65535.")
    name = name.strip()
    if not 1 <= len(name) <= 16 or any(unicodedata.category(char) == "Cc" for char in name):
        raise ValueError("Enter a name of 1–16 characters without control characters.")
    return address, int(port), name


# Read a typed server field or fail with a clear message.
def _field(payload: dict, field_name: str, expected_type: type):
    value = payload.get(field_name)
    if type(value) is not expected_type:
        raise ValueError(f"Invalid server field: {field_name}.")
    return value


# Validate an error or closing message and return its display text.
def _error_reason(message: dict[str, Any], message_type: str) -> str:
    reason = message.get("message")
    if not isinstance(reason, str):
        raise ValueError(f"Invalid {message_type} message.")
    if message_type == "error" and (
        type(message.get("fatal")) is not bool or not isinstance(message.get("code"), str)
    ):
        raise ValueError("Invalid error message.")
    return reason


# Check the welcome payload before trusting the assigned id.
def _valid_welcome(message: dict[str, Any]) -> bool:
    return (
        type(message.get("version")) is int
        and message["version"] == 1
        and type(message.get("player_id")) is int
        and isinstance(message.get("name"), str)
        and message.get("team") in (None, "A", "B")
    )


# Advance a pending TCP connect:
# 1. Give up after 5 seconds.
# 2. Poll the socket for writability.
# 3. Send hello once the connection succeeds.
def _check_connecting(client: "Client") -> None:
    if client.state != "connecting":
        return
    if time.monotonic() >= client.deadline:
        raise TimeoutError("Connection timed out after 5 seconds.")
    _, ready, errored = select.select([], [client.sock], [client.sock], 0)
    if ready or errored:
        socket_error = client.sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
        if socket_error:
            raise OSError(
                socket_error, f"Could not reach the server (socket error {socket_error})."
            )
        client._connected()


# Feed up to 64 queued events to the UI thread; a string ends the session.
def _drain_events(client: "Client") -> None:
    for _ in range(64):
        event = client.events.get_nowait()
        if isinstance(event, str):
            client._disconnect(event)
            return
        client._dispatch(event)


# One Tk window and its socket state; only the main thread calls these.
class Client:
    # Set up the window:
    # 1. Store fonts, connection state, and form variables.
    # 2. Build the Connect screen and start the 50ms poll.
    # 3. Wire window close and Enter-to-connect.
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        root.title("Survey Showdown")
        root.geometry("680x600")
        root.minsize(490, 470)
        root.configure(bg=NAVY)
        font_family = font.nametofont("TkDefaultFont").actual("family")
        self.font_base = (font_family, -16)
        self.font_bold = (font_family, -18, "bold")
        self.font_title = (font_family, -34, "bold")
        self.sock = None
        self.events = queue.Queue()
        self.player_id = None
        self.state = "offline"
        self.host = tk.StringVar(root, "127.0.0.1")
        self.port = tk.StringVar(root, "5050")
        self.name = tk.StringVar(root)
        self.notice = tk.StringVar(root)
        self.clock_text = tk.StringVar(root)
        self.phase_end = None
        self.selected = None
        self.buttons = []
        self.sudden_death = False
        self.body = tk.Frame(root, bg=NAVY, padx=24, pady=16)
        self.body.pack(fill="both", expand=True)
        self._connect_screen()
        self.timer = root.after(50, self._poll)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Return>", lambda _: self.connect() if self.state == "offline" else None)

    # Replace the current screen contents with a heading.
    def _screen(self, heading: str) -> None:
        for widget in self.body.winfo_children():
            widget.destroy()
        self._label(self.body, heading, self.font_title, WHITE).pack(anchor="w", pady=(0, 12))

    # Styled label that matches its parent background.
    def _label(self, parent, text, face, color):
        return tk.Label(parent, text=text, font=face, fg=color, bg=parent["bg"], anchor="w")

    # Styled button using the game palette.
    def _button(self, parent, text, color, command):
        return tk.Button(parent, text=text, command=command, bg=color, fg=NAVY,
                         activebackground=WHITE, activeforeground=NAVY, font=self.font_bold,
                         relief="flat", padx=16, pady=6, cursor="hand2")

    # Show the notice line below the current screen heading.
    def _status(self) -> None:
        tk.Label(self.body, textvariable=self.notice, bg=NAVY, fg=GOLD, font=self.font_base,
                 anchor="w", justify="left", wraplength=430).pack(fill="x", pady=8)

    # Build IP, port, name fields and the Connect button.
    def _connect_screen(self) -> None:
        self._screen("Survey Showdown")
        form = tk.Frame(self.body, bg=PANEL, padx=20, pady=12)
        form.pack(fill="x")
        self.entries = []
        for field_label, variable in [("Server IP", self.host), ("Port", self.port),
                                      ("Name", self.name)]:
            self._label(form, field_label, self.font_base, MUTED).pack(fill="x")
            input_field = tk.Entry(form, textvariable=variable, font=self.font_base, bg=NAVY,
                                   fg=WHITE, insertbackground=WHITE, relief="flat")
            input_field.pack(fill="x", ipady=5, pady=(3, 8))
            self.entries.append(input_field)
        self.submit = self._button(form, "Connect", GOLD, self.connect)
        self.submit.pack(anchor="w", pady=4)
        self.entries[-1].focus_set()
        self._status()

    # Start connecting:
    # 1. Validate the form and open a nonblocking socket.
    # 2. Disable the form and set a 5s deadline.
    # 3. Send hello at once, or let _poll finish the connect.
    def connect(self) -> None:
        if self.state != "offline":
            return
        try:
            host, port, self.register_name = _endpoint(self.host.get(), self.port.get(),
                                                      self.name.get())
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.setblocking(False)
            self.state = "connecting"
            self.deadline = time.monotonic() + 5
            for widget in [*self.entries, self.submit]:
                widget.configure(state="disabled")
            self.notice.set("Connecting…")
            connect_result = self.sock.connect_ex((host, port))
            if connect_result == 0:
                self._connected()
            elif connect_result not in (
                errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, 10035
            ):
                raise OSError(connect_result, f"Connection failed ({connect_result})")
        except (ValueError, OSError, protocol.ProtocolError) as exc:
            self._disconnect(str(exc))

    # Send hello and start the reader thread.
    def _connected(self) -> None:
        self.sock.setblocking(True)
        hello = {"type": "hello", "version": 1, "name": self.register_name}
        protocol.send_message(self.sock, hello)
        self.state = "registering"
        self.notice.set("Connected. Waiting for registration…")
        threading.Thread(target=_read, args=(self.sock, self.events), daemon=True).start()

    # Tk tick every 50ms:
    # 1. Advance any pending connection.
    # 2. Drain queued server events.
    # 3. Refresh the countdown, then schedule the next tick.
    def _poll(self) -> None:
        try:
            _check_connecting(self)
            _drain_events(self)
        except queue.Empty:
            pass
        except (ValueError, OSError, protocol.ProtocolError) as exc:
            self._disconnect(str(exc))
        if self.state in ("question", "reveal"):
            self._countdown()
        self.timer = self.root.after(50, self._poll)

    # Route each server message to the matching screen handler.
    def _dispatch(self, message: dict[str, Any]) -> None:
        message_type = message["type"]
        if message_type in ("server_closing", "error"):
            reason = _error_reason(message, message_type)
            if message_type == "server_closing" or message["fatal"]:
                self._disconnect(reason)
            else:
                self.notice.set(reason)
                if self.state == "question" and message["code"] in (
                        "already_answered", "not_accepting_answers"):
                    self._lock_answers()
        elif message_type == "welcome" and self.state == "registering":
            if not _valid_welcome(message):
                raise ValueError("Invalid welcome from server.")
            self.player_id = message["player_id"]
            self._lobby(message.get("lobby"))
            self.notice.set(f"Joined as {message['name']}.")
        elif message_type == "lobby_state" and self.state in ("lobby", "game_over"):
            if self.state == "game_over":
                self._clear_round()
                self.notice.set("")
            self._lobby(message.get("lobby"))
        elif message_type == "question" and self.state in ("lobby", "reveal", "game_over"):
            self._question(message)
        elif message_type == "answer_ack" and self.state == "question":
            index = _field(message, "option", int)
            if index != self.selected:
                raise ValueError("Unexpected answer acknowledgement.")
            self.notice.set("Answer accepted.")
        elif message_type == "reveal" and self.state == "question":
            self._reveal(message)
        elif message_type == "game_over" and self.state in ("question", "reveal"):
            self._result(message)
        elif message_type == "player_left" and self.state in ("question", "reveal", "game_over"):
            _field(message, "player_id", int)
            if message.get("team") not in ("A", "B"):
                raise ValueError("Invalid departing player's team.")
            self.departure.configure(
                text=f"{_field(message, 'name', str)} left Team {message['team']}."
            )

    # Forget the previous question before the next screen.
    def _clear_round(self) -> None:
        self.phase_end = None
        self.selected = None
        self.buttons = []
        self.sudden_death = False
        self.clock_text.set("")

    # Build the shared Question, Reveal, and Game Over layout:
    # 1. Reset round state and switch screen.
    # 2. Add clock, departure notice, and status line.
    # 3. Add a scrollable panel for the board contents.
    def _play_screen(self, state, heading):
        self._clear_round()
        self.state = state
        self.notice.set("")
        self._screen(heading)
        if state != "game_over":
            tk.Label(self.body, textvariable=self.clock_text, bg=NAVY, fg=GOLD,
                     font=self.font_bold).pack(anchor="e")
        self.departure = self._label(self.body, "", self.font_base, MUTED)
        self.departure.pack(side="bottom", anchor="w")
        self._status()
        canvas = tk.Canvas(self.body, bg=PANEL, highlightthickness=0)
        scroll = tk.Scrollbar(self.body, command=canvas.yview)
        scroll.pack(side="right", fill="y")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(fill="both", expand=True)
        panel = tk.Frame(canvas, bg=PANEL, padx=12, pady=8)
        window = canvas.create_window(0, 0, anchor="nw", window=panel)
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        panel.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        return panel

    # Make a label or button wrap with its panel width.
    def _wrapped(self, widget):
        widget.configure(anchor="w", justify="left", wraplength=380)
        widget.pack(fill="x", pady=3)
        widget.bind("<Configure>", lambda e: widget.configure(wraplength=max(40, e.width - 40)))

    # Create a label that wraps to its parent width and pack it.
    def _line(self, parent, text, face, color):
        return self._wrapped(self._label(parent, text, face, color))

    # Show one question:
    # 1. Validate number, option list, and timing.
    # 2. Reset the screen and start the 15s countdown.
    # 3. Create one clickable button per option.
    def _question(self, message):
        question_number = _field(message, "number", int)
        question_total = _field(message, "total", int)
        sudden_death = _field(message, "sudden_death", bool)
        prompt = _field(message, "text", str)
        options = _field(message, "options", list)
        time_limit = _field(message, "time_limit", int)
        if (
            len(options) != 5
            or any(type(option_text) is not str for option_text in options)
            or question_total != 7
            or time_limit != 15
            or not (
                question_number == 8 if sudden_death else 1 <= question_number <= question_total
            )
        ):
            raise ValueError("Invalid question from server.")
        heading = (
            "Sudden death" if sudden_death
            else f"Question {question_number} of {question_total}"
        )
        panel = self._play_screen("question", heading)
        self.question_number, self.sudden_death = question_number, sudden_death
        self.phase_end = time.monotonic() + time_limit
        self._line(panel, prompt, (self.font_base[0], -23, "bold"), WHITE)
        for index, text in enumerate(options):
            button = self._button(panel, text, MUTED, lambda i=index: self._answer(i))
            self.buttons.append(button)
            self._wrapped(button)
        self._countdown()

    # Disable all option buttons after a pick or timeout.
    def _lock_answers(self):
        for button in self.buttons:
            button.configure(state="disabled", disabledforeground=NAVY)

    # Update the clock label and lock answers at zero.
    def _countdown(self):
        seconds = max(0, math.ceil(self.phase_end - time.monotonic()))
        caption = "Time left" if self.state == "question" else "Next update"
        countdown_text = f"{caption}  ·  {seconds} s"
        if self.clock_text.get() != countdown_text:
            self.clock_text.set(countdown_text)
            if self.state == "question" and seconds == 0:
                self._lock_answers()
                if self.selected is None and not self.notice.get():
                    self.notice.set("Time’s up.")

    # Submit the player's single pick:
    # 1. Ignore clicks after a pick or timeout.
    # 2. Highlight the choice and lock the board.
    # 3. Send the index and report send failures.
    def _answer(self, index):
        if self.state != "question" or self.selected is not None:
            return
        self._countdown()
        if self.buttons[index]["state"] == "disabled":
            return
        self.selected = index
        self.buttons[index].configure(bg=GOLD)
        self._lock_answers()
        try:
            protocol.send_message(self.sock, {"type": "answer", "option": index})
            self.notice.set("Answer sent.")
        except (protocol.ProtocolError, OSError) as exc:
            self._disconnect(str(exc))

    # Show team totals, plus round points when provided.
    def _scores(self, panel, totals, rounds=None):
        row = tk.Frame(panel, bg=PANEL)
        row.pack(fill="x", pady=8)
        for team, color in (("A", BLUE), ("B", RED)):
            score = _field(totals, team, int)
            text = f"Team {team}\n{score} total"
            if rounds is not None:
                text += f"\n+{_field(rounds, team, int)} this round"
            self._label(row, text, self.font_bold, color).pack(side="left", expand=True)

    # Show the answer board:
    # 1. Verify it belongs to the current question.
    # 2. Draw scores and five ranked answers with their pickers.
    # 3. Start the 5s countdown to the next update.
    def _reveal(self, message):
        sudden_death = _field(message, "sudden_death", bool)
        if (
            _field(message, "number", int) != self.question_number
            or sudden_death != self.sudden_death
            or _field(message, "next_in", int) != 5
        ):
            raise ValueError("Invalid reveal for this question.")
        options = _field(message, "options", list)
        if len(options) != 5 or any(type(row) is not dict for row in options):
            raise ValueError("Invalid reveal options.")
        panel = self._play_screen(
            "reveal", "Sudden death results" if sudden_death else "Survey results"
        )
        self.sudden_death = sudden_death
        self.phase_end = time.monotonic() + message["next_in"]
        self._scores(
            panel,
            _field(message, "total_points", dict),
            _field(message, "round_points", dict),
        )
        for rank, option in enumerate(options, 1):
            answer_text = _field(option, "text", str)
            points = _field(option, "points", int)
            chosen_by = _field(option, "chosen_by", list)
            if any(type(name) is not str for name in chosen_by):
                raise ValueError("Invalid player picks.")
            answer_row = tk.Frame(panel, bg=PANEL)
            answer_row.pack(fill="x")
            self._label(answer_row, f"{points} pts", self.font_bold, GOLD).pack(side="right")
            self._line(answer_row, f"{rank}.  {answer_text}", self.font_bold, WHITE)
            self._line(panel, ", ".join(chosen_by) or "No picks", self.font_base, MUTED)
        self._countdown()

    # Show winner, reason, and final scores; wait for the host.
    def _result(self, message):
        winner, reason = message.get("winner"), message.get("reason")
        if winner not in ("A", "B", "draw") or reason not in ("complete", "team_empty"):
            raise ValueError("Invalid game result.")
        sudden_death = self.sudden_death
        panel = self._play_screen("game_over", "Game over")
        heading = "Draw" if winner == "draw" else f"Team {winner} wins!"
        self._line(panel, heading, self.font_title, GOLD)
        if reason == "team_empty" or sudden_death:
            detail = ("A team ran out of players." if reason == "team_empty"
                      else "After sudden death")
            self._line(panel, detail, self.font_base, MUTED)
        self._scores(panel, _field(message, "scores", dict))
        self.notice.set("Waiting for host…")

    # Draw the lobby:
    # 1. Validate the roster snapshot.
    # 2. Group players by team, marking this player.
    # 3. Build both team cards and the unassigned list.
    def _lobby(self, snapshot: Any) -> None:
        if (not isinstance(snapshot, dict) or not isinstance(snapshot.get("players"), list)
                or type(snapshot.get("can_start")) is not bool
                or not isinstance(snapshot.get("teams"), dict)
                or any(type(snapshot["teams"].get(team)) is not int for team in ("A", "B"))):
            raise ValueError("Invalid lobby snapshot.")
        players_by_team = {"A": [], "B": [], None: []}
        for player in snapshot["players"]:
            if (not isinstance(player, dict) or type(player.get("id")) is not int
                    or not isinstance(player.get("name"), str) or "team" not in player
                    or player["team"] not in ("A", "B", None)):
                raise ValueError("Invalid player in lobby snapshot.")
            is_self = player["id"] == self.player_id
            players_by_team[player["team"]].append((player["name"], is_self))
        self.state = "lobby"
        self._screen("Team lobby")
        self._label(self.body, "Ready · Waiting for host" if snapshot["can_start"]
                    else "Waiting for balanced teams", self.font_base, MUTED).pack(anchor="w")
        self._status()
        board = tk.Frame(self.body, bg=NAVY)
        board.pack(fill="both", expand=True)
        board.grid_rowconfigure(0, weight=1)
        for col, (team, color) in enumerate([("A", BLUE), ("B", RED)]):
            board.grid_columnconfigure(col, weight=1, uniform="team")
            card = tk.Frame(board, bg=PANEL, padx=10, pady=10)
            card.grid(row=0, column=col, sticky="nsew", padx=3)
            count = snapshot["teams"][team]
            self._label(card, f"Team {team}  ·  {count}", self.font_bold, color).pack(fill="x")
            self._button(card, f"Join Team {team}", color,
                         lambda t=team: self._join(t)).pack(side="bottom", fill="x")
            for name, is_self in players_by_team[team]:
                display_name = name + ("  (you)" if is_self else "")
                self._label(card, display_name, self.font_bold if is_self else self.font_base,
                            GOLD if is_self else WHITE).pack(fill="x")
        waiting_names = ", ".join(
            name + (" (you)" if is_self else "")
            for name, is_self in players_by_team[None]
        )
        unassigned_label = self._label(
            self.body, "Unassigned · " + (waiting_names or "None"), self.font_base, MUTED
        )
        unassigned_label.configure(justify="left")
        unassigned_label.pack(fill="x", pady=8)
        unassigned_label.bind(
            "<Configure>",
            lambda event: unassigned_label.configure(wraplength=event.width),
        )

    # Ask the server to move this player to a team.
    def _join(self, team: str) -> None:
        try:
            protocol.send_message(self.sock, {"type": "join_team", "team": team})
            self.notice.set(f"Requested Team {team}.")
        except (OSError, protocol.ProtocolError) as exc:
            self._disconnect(str(exc))

    # Tear down the session:
    # 1. Clear round state and close the socket.
    # 2. Reset the queue, id, and state to offline.
    def _release(self) -> None:
        self._clear_round()
        if self.sock is not None:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.sock.close()
            self.sock = None
        self.events = queue.Queue()
        self.player_id = None
        self.state = "offline"

    # Return to Connect and show why the session ended.
    def _disconnect(self, reason: str) -> None:
        self._release()
        self._connect_screen()
        self.notice.set(reason)

    # Cancel the poll, release the socket, and destroy the window.
    def close(self) -> None:
        if self.timer is None:
            return
        self.root.after_cancel(self.timer)
        self.timer = None
        self._release()
        self.root.destroy()


# Create the Tk root and run the client event loop.
def main() -> None:
    root = tk.Tk()
    Client(root)
    root.mainloop()


if __name__ == "__main__":
    main()
