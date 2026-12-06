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

import protocol

NAVY = "#101a30"
PANEL = "#1d2c47"
WHITE = "#f6f8ff"
MUTED = "#bdcee7"
BLUE = "#76baff"
RED = "#ff969c"
GOLD = "#ffda80"


def _read(sock: socket.socket, events: queue.Queue) -> None:
    buffer = bytearray()
    try:
        while (message := protocol.recv_message(sock, buffer)) is not None:
            events.put(message)
        reason = "The server closed the connection."
    except (protocol.ProtocolError, OSError) as exc:
        reason = str(exc)
    events.put(reason)


def _endpoint(host: str, port: str, name: str) -> tuple[str, int, str]:
    try:
        address = str(ipaddress.IPv4Address(host.strip()))
    except ValueError:
        raise ValueError("Enter a valid IPv4 address.") from None
    if not port.strip().isascii() or not port.strip().isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("Enter a port from 1 to 65535.")
    name = name.strip()
    if not 1 <= len(name) <= 16 or any(unicodedata.category(c) == "Cc" for c in name):
        raise ValueError("Enter a name of 1–16 characters without control characters.")
    return address, int(port), name


def _field(obj: dict, key: str, expected: type):
    value = obj.get(key)
    if type(value) is not expected:
        raise ValueError(f"Invalid server field: {key}.")
    return value


class Client:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        root.title("Survey Showdown")
        root.geometry("680x600")
        root.minsize(490, 470)
        root.configure(bg=NAVY)
        family = font.nametofont("TkDefaultFont").actual("family")
        self.base = (family, -16)
        self.bold = (family, -18, "bold")
        self.title = (family, -34, "bold")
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
        self.sudden = False
        self.body = tk.Frame(root, bg=NAVY, padx=24, pady=16)
        self.body.pack(fill="both", expand=True)
        self._connect_screen()
        self.timer = root.after(50, self._poll)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Return>", lambda _: self.connect() if self.state == "offline" else None)

    def _screen(self, heading: str) -> None:
        for widget in self.body.winfo_children():
            widget.destroy()
        self._label(self.body, heading, self.title, WHITE).pack(anchor="w", pady=(0, 12))

    def _label(self, parent, text, face, color):
        return tk.Label(parent, text=text, font=face, fg=color, bg=parent["bg"], anchor="w")

    def _button(self, parent, text, color, command):
        return tk.Button(parent, text=text, command=command, bg=color, fg=NAVY,
                         activebackground=WHITE, activeforeground=NAVY, font=self.bold,
                         relief="flat", padx=16, pady=6, cursor="hand2")

    def _status(self) -> None:
        tk.Label(self.body, textvariable=self.notice, bg=NAVY, fg=GOLD, font=self.base,
                 anchor="w", justify="left", wraplength=430).pack(fill="x", pady=8)

    def _connect_screen(self) -> None:
        self._screen("Survey Showdown")
        form = tk.Frame(self.body, bg=PANEL, padx=20, pady=12)
        form.pack(fill="x")
        self.entries = []
        for label, variable in [("Server IP", self.host), ("Port", self.port), ("Name", self.name)]:
            self._label(form, label, self.base, MUTED).pack(fill="x")
            entry = tk.Entry(form, textvariable=variable, font=self.base, bg=NAVY,
                             fg=WHITE, insertbackground=WHITE, relief="flat")
            entry.pack(fill="x", ipady=5, pady=(3, 8))
            self.entries.append(entry)
        self.submit = self._button(form, "Connect", GOLD, self.connect)
        self.submit.pack(anchor="w", pady=4)
        self.entries[-1].focus_set()
        self._status()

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
            result = self.sock.connect_ex((host, port))
            if result == 0:
                self._connected()
            elif result not in (errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, 10035):
                raise OSError(result, f"Connection failed ({result})")
        except (ValueError, OSError, protocol.ProtocolError) as exc:
            self._disconnect(str(exc))

    def _connected(self) -> None:
        self.sock.setblocking(True)
        hello = {"type": "hello", "version": 1, "name": self.register_name}
        protocol.send_message(self.sock, hello)
        self.state = "registering"
        self.notice.set("Connected. Waiting for registration…")
        threading.Thread(target=_read, args=(self.sock, self.events), daemon=True).start()

    def _poll(self) -> None:
        try:
            if self.state == "connecting":
                if time.monotonic() >= self.deadline:
                    raise TimeoutError("Connection timed out after 5 seconds.")
                _, ready, failed = select.select([], [self.sock], [self.sock], 0)
                if ready or failed:
                    error = self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                    if error:
                        raise OSError(error, f"Could not reach the server (socket error {error}).")
                    self._connected()
            for _ in range(64):
                event = self.events.get_nowait()
                if isinstance(event, str):
                    self._disconnect(event)
                    break
                self._dispatch(event)
        except queue.Empty:
            pass
        except (ValueError, OSError, protocol.ProtocolError) as exc:
            self._disconnect(str(exc))
        if self.state in ("question", "reveal"):
            self._countdown()
        self.timer = self.root.after(50, self._poll)

    def _dispatch(self, msg: dict[str, Any]) -> None:
        kind = msg["type"]
        if kind in ("server_closing", "error"):
            reason = msg.get("message")
            if not isinstance(reason, str) or (kind == "error" and
                    (type(msg.get("fatal")) is not bool or not isinstance(msg.get("code"), str))):
                raise ValueError(f"Invalid {kind} message.")
            if kind == "server_closing" or msg["fatal"]:
                self._disconnect(reason)
            else:
                self.notice.set(reason)
                if self.state == "question" and msg["code"] in (
                        "already_answered", "not_accepting_answers"):
                    self._lock_answers()
        elif kind == "welcome" and self.state == "registering":
            if (type(msg.get("version")) is not int or msg["version"] != 1
                    or type(msg.get("player_id")) is not int or not isinstance(msg.get("name"), str)
                    or "team" not in msg or msg["team"] not in (None, "A", "B")):
                raise ValueError("Invalid welcome from server.")
            self.player_id = msg["player_id"]
            self._lobby(msg.get("lobby"))
            self.notice.set(f"Joined as {msg['name']}.")
        elif kind == "lobby_state" and self.state in ("lobby", "game_over"):
            if self.state == "game_over":
                self._clear_round()
                self.notice.set("")
            self._lobby(msg.get("lobby"))
        elif kind == "question" and self.state in ("lobby", "reveal", "game_over"):
            self._question(msg)
        elif kind == "answer_ack" and self.state == "question":
            index = _field(msg, "option", int)
            if index != self.selected:
                raise ValueError("Unexpected answer acknowledgement.")
            self.notice.set("Answer accepted.")
        elif kind == "reveal" and self.state == "question":
            self._reveal(msg)
        elif kind == "game_over" and self.state in ("question", "reveal"):
            self._result(msg)
        elif kind == "player_left" and self.state in ("question", "reveal", "game_over"):
            _field(msg, "player_id", int)
            if msg.get("team") not in ("A", "B"):
                raise ValueError("Invalid departing player's team.")
            self.departure.configure(text=f"{_field(msg, 'name', str)} left Team {msg['team']}.")

    def _clear_round(self) -> None:
        self.phase_end = None
        self.selected = None
        self.buttons = []
        self.sudden = False
        self.clock_text.set("")

    def _play_screen(self, state, heading):
        self._clear_round()
        self.state = state
        self.notice.set("")
        self._screen(heading)
        if state != "game_over":
            tk.Label(self.body, textvariable=self.clock_text, bg=NAVY, fg=GOLD,
                     font=self.bold).pack(anchor="e")
        self.departure = self._label(self.body, "", self.base, MUTED)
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

    def _wrapped(self, widget):
        widget.configure(anchor="w", justify="left", wraplength=380)
        widget.pack(fill="x", pady=3)
        widget.bind("<Configure>", lambda e: widget.configure(wraplength=max(40, e.width - 40)))

    def _question(self, msg):
        number = _field(msg, "number", int)
        total = _field(msg, "total", int)
        sudden = _field(msg, "sudden_death", bool)
        prompt = _field(msg, "text", str)
        options = _field(msg, "options", list)
        limit = _field(msg, "time_limit", int)
        if (len(options) != 5 or any(type(s) is not str for s in options) or total != 7
                or limit != 15 or not (number == 8 if sudden else 1 <= number <= total)):
            raise ValueError("Invalid question from server.")
        heading = "Sudden death" if sudden else f"Question {number} of {total}"
        panel = self._play_screen("question", heading)
        self.number, self.sudden = number, sudden
        self.phase_end = time.monotonic() + limit
        self._wrapped(self._label(panel, prompt, (self.base[0], -23, "bold"), WHITE))
        for index, text in enumerate(options):
            button = self._button(panel, text, MUTED, lambda i=index: self._answer(i))
            self.buttons.append(button)
            self._wrapped(button)
        self._countdown()

    def _lock_answers(self):
        for button in self.buttons:
            button.configure(state="disabled", disabledforeground=NAVY)

    def _countdown(self):
        seconds = max(0, math.ceil(self.phase_end - time.monotonic()))
        caption = "Time left" if self.state == "question" else "Next update"
        display = f"{caption}  ·  {seconds} s"
        if self.clock_text.get() != display:
            self.clock_text.set(display)
            if self.state == "question" and seconds == 0:
                self._lock_answers()
                if self.selected is None and not self.notice.get():
                    self.notice.set("Time’s up.")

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

    def _scores(self, panel, totals, rounds=None):
        row = tk.Frame(panel, bg=PANEL)
        row.pack(fill="x", pady=8)
        for team, color in (("A", BLUE), ("B", RED)):
            score = _field(totals, team, int)
            text = f"Team {team}\n{score} total"
            if rounds is not None:
                text += f"\n+{_field(rounds, team, int)} this round"
            self._label(row, text, self.bold, color).pack(side="left", expand=True)

    def _reveal(self, msg):
        sudden = _field(msg, "sudden_death", bool)
        if (_field(msg, "number", int) != self.number or sudden != self.sudden
                or _field(msg, "next_in", int) != 5):
            raise ValueError("Invalid reveal for this question.")
        options = _field(msg, "options", list)
        if len(options) != 5 or any(type(row) is not dict for row in options):
            raise ValueError("Invalid reveal options.")
        panel = self._play_screen("reveal", "Sudden death results" if sudden else "Survey results")
        self.sudden = sudden
        self.phase_end = time.monotonic() + msg["next_in"]
        self._scores(panel, _field(msg, "total_points", dict), _field(msg, "round_points", dict))
        for rank, option in enumerate(options, 1):
            label = _field(option, "text", str)
            points = _field(option, "points", int)
            picks = _field(option, "chosen_by", list)
            if any(type(name) is not str for name in picks):
                raise ValueError("Invalid player picks.")
            line = tk.Frame(panel, bg=PANEL)
            line.pack(fill="x")
            self._label(line, f"{points} pts", self.bold, GOLD).pack(side="right")
            self._wrapped(self._label(line, f"{rank}.  {label}", self.bold, WHITE))
            self._wrapped(self._label(panel, ", ".join(picks) or "No picks", self.base, MUTED))
        self._countdown()

    def _result(self, msg):
        winner, reason = msg.get("winner"), msg.get("reason")
        if winner not in ("A", "B", "draw") or reason not in ("complete", "team_empty"):
            raise ValueError("Invalid game result.")
        sudden = self.sudden
        panel = self._play_screen("game_over", "Game over")
        heading = "Draw" if winner == "draw" else f"Team {winner} wins!"
        self._wrapped(self._label(panel, heading, self.title, GOLD))
        if reason == "team_empty" or sudden:
            detail = ("A team ran out of players." if reason == "team_empty"
                      else "After sudden death")
            self._wrapped(self._label(panel, detail, self.base, MUTED))
        self._scores(panel, _field(msg, "scores", dict))
        self.notice.set("Waiting for host…")

    def _lobby(self, snapshot: Any) -> None:
        if (not isinstance(snapshot, dict) or not isinstance(snapshot.get("players"), list)
                or type(snapshot.get("can_start")) is not bool
                or not isinstance(snapshot.get("teams"), dict)
                or any(type(snapshot["teams"].get(t)) is not int for t in ("A", "B"))):
            raise ValueError("Invalid lobby snapshot.")
        groups = {"A": [], "B": [], None: []}
        for player in snapshot["players"]:
            if (not isinstance(player, dict) or type(player.get("id")) is not int
                    or not isinstance(player.get("name"), str) or "team" not in player
                    or player["team"] not in ("A", "B", None)):
                raise ValueError("Invalid player in lobby snapshot.")
            own = player["id"] == self.player_id
            groups[player["team"]].append((player["name"], own))
        self.state = "lobby"
        self._screen("Team lobby")
        self._label(self.body, "Ready · Waiting for host" if snapshot["can_start"]
                    else "Waiting for balanced teams", self.base, MUTED).pack(anchor="w")
        self._status()
        board = tk.Frame(self.body, bg=NAVY)
        board.pack(fill="both", expand=True)
        board.grid_rowconfigure(0, weight=1)
        for col, (team, color) in enumerate([("A", BLUE), ("B", RED)]):
            board.grid_columnconfigure(col, weight=1, uniform="team")
            card = tk.Frame(board, bg=PANEL, padx=10, pady=10)
            card.grid(row=0, column=col, sticky="nsew", padx=3)
            count = snapshot["teams"][team]
            self._label(card, f"Team {team}  ·  {count}", self.bold, color).pack(fill="x")
            self._button(card, f"Join Team {team}", color,
                         lambda t=team: self._join(t)).pack(side="bottom", fill="x")
            for name, own in groups[team]:
                label = name + ("  (you)" if own else "")
                self._label(card, label, self.bold if own else self.base,
                            GOLD if own else WHITE).pack(fill="x")
        waiting = ", ".join(name + (" (you)" if own else "") for name, own in groups[None])
        unassigned = self._label(self.body, "Unassigned · " + (waiting or "None"), self.base, MUTED)
        unassigned.configure(justify="left")
        unassigned.pack(fill="x", pady=8)
        unassigned.bind("<Configure>", lambda event: unassigned.configure(wraplength=event.width))

    def _join(self, team: str) -> None:
        try:
            protocol.send_message(self.sock, {"type": "join_team", "team": team})
            self.notice.set(f"Requested Team {team}.")
        except (OSError, protocol.ProtocolError) as exc:
            self._disconnect(str(exc))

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

    def _disconnect(self, reason: str) -> None:
        self._release()
        self._connect_screen()
        self.notice.set(reason)

    def close(self) -> None:
        if self.timer is None:
            return
        self.root.after_cancel(self.timer)
        self.timer = None
        self._release()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    Client(root)
    root.mainloop()


if __name__ == "__main__":
    main()
