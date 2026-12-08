# Survey Showdown

A two-team TCP survey game. Players predict the most popular answers to Filipino survey
questions; the server reveals point values after every round. This repository is the CMSC 141
Mini Project. `README.md` is the only documentation file — each code file also carries its
owner's name at the top and short comments above each section.

## Authors and files

| File | Owner | Role |
|---|---|---|
| `Sabandal_SP_LE4_2_client.py` | Sabandal SP | Tkinter player window, connection, UI queue |
| `Aspera_EJ_LE4_2_game.py` | Aspera EJ | Lobby rules, timed rounds, scoring |
| `Hernia_CJ_LE4_2_protocol.py` | Hernia CJ | JSON framing and socket send/receive helpers |
| `Hernia_CJ_LE4_2_server.py` | Hernia CJ | Accept loop, reader threads, game loop, console |
| `data/questions.json` | Team | 12 Filipino survey questions with 5 weighted options each |
| `tests/` | Team | unittest suites and a headless bot |

## Quick start

Python 3.10 or newer with Tcl/Tk support is required. The project uses only the standard
library.

```sh
python --version
python -m tkinter          # close the test window
python Hernia_CJ_LE4_2_server.py
```

In a second terminal, start one player window:

```sh
python Sabandal_SP_LE4_2_client.py
```

The client defaults to `127.0.0.1:5050`. Enter a unique 1–16 character name and click
**Connect**. Repeat in more terminals for more players.

## Playing and scoring

1. **Lobby.** Each player clicks **Team A** (blue) or **Team B** (red). A move may leave at
   most a one-player difference. The host starts only when teams are equal, each has at least
   one player, and everyone has chosen a team.
2. **Question.** Seven questions are sampled without replacement. Each has five shuffled
   answers with hidden point values. A player has 15 seconds for one final pick.
3. **Reveal.** The board shows the five answers in descending point order, the players who
   chose each, round points, and running totals. It stays up for five seconds. A missed or
   late answer scores zero.
4. **Result.** The higher total wins. A tie after seven rounds triggers one sudden-death
   question from the unused pool; a second tie is a draw. If a team loses its last player,
   the other team wins. With no players left, the game returns to the lobby.

Each question's option values total 100. A team earns its chosen option's value once per
player who picked it, so a team can score more than 100 in a round.

At Game Over, the host can type `start` for a rematch with the same teams and zeroed scores,
or `lobby` to let players change teams.

## Host console commands

Type these inside the running server terminal:

| Command | Purpose |
|---|---|
| `help` | List the commands. |
| `status` | Show phase, players, teams, and scores. |
| `start` | Start a game, or rematch from Game Over. |
| `lobby` | Return to team selection from Game Over. |
| `quit` | Notify players, close connections, and stop the server. |

## Networking and message format

Each player has one IPv4 TCP connection to the server. A frame is one UTF-8 JSON object per
line, at most 4096 bytes before the newline, with a string `type`. All framing goes through
`Hernia_CJ_LE4_2_protocol.py`. Sends wait up to one second for writability; the client allows
five seconds to connect and the server allows ten seconds for `hello`.

| Direction | Message types |
|---|---|
| Client → server | `hello` (version, name), `join_team` (team), `answer` (option index) |
| Server → client | `welcome`, `lobby_state`, `question`, `answer_ack`, `reveal`, `game_over`, `player_left`, `error`, `server_closing` |

The server owns names, teams, scores, and deadlines; client-supplied copies are ignored. In
the server, reader threads only parse and enqueue messages. One game-loop thread is the only
writer of game state and the only sender. In the client, one socket reader thread only pushes
messages to a queue; Tk widgets are touched only on the main thread, which polls the queue
every 50 ms.

## Localhost and LAN

**One computer.** Start the server once. Open one terminal per player and run the client with
`127.0.0.1` and port `5050`.

**Same LAN.** Start the server with its default `0.0.0.0` bind address. Give players the
host's LAN IPv4 address and the listening port. On a player machine, `127.0.0.1` points back
to that machine; `0.0.0.0` is only a server bind address. The host firewall must allow inbound
TCP on the chosen port. Useful server options:

```sh
python Hernia_CJ_LE4_2_server.py --host 127.0.0.1 --port 5050 --questions data/questions.json
```

## Tests

```sh
python -m unittest discover -s tests -v
```

The suite covers framing, game rules with a fake clock, server networking, Tk screens with a
scripted peer, and headless bot games. Run on a graphical desktop for the GUI checks.

## Four-client demonstration

1. Start the server and four clients named Alice, Bob, Cara, and Dana. Assign them A, B, A, B.
   Each window should highlight its own player and show a 2v2 roster.
2. In the server terminal, type `status`, then `start`. All four windows should show the same
   question and answer order with values hidden.
3. Have Alice and Cara pick the same answer, Bob pick a different answer, and Dana abstain.
   At reveal, Team A should earn twice that answer's value, Team B should earn Bob's value,
   and Dana should add zero.
4. Play all seven rounds, then verify the winner or the sudden-death question. Keep the
   windows open and type `start` again to replay with the same teams and reset totals.
5. Type `lobby` to demonstrate team changes, then `quit` to end the session.

## Troubleshooting

| Symptom | First check |
|---|---|
| Python cannot open a script | Run from the repository root and use the filenames above. |
| Tk will not import or open | Use Python 3.10+ with Tcl/Tk and an active graphical session; retry `python -m tkinter`. |
| Connection refused or timed out | Confirm the server is running and both ends use the same IP and port. |
| Localhost works but LAN fails | Check the bind address, host LAN address, port, and firewall. |
| Port busy or question bank error | Choose another `--port`, or check the path and field named in the validation error. |
| Name rejected or game in progress | Use a distinct 1–16 character name; late joiners must wait for the host to return to Lobby. |
| Team change or `start` refused | Alternate team picks; starting requires equal, nonempty teams and no unassigned players. |
| Pick locked or rejected | Only the first timely answer counts; the server clock decides, the client clock is a guide. |
