# Survey Showdown

Survey Showdown is a two-team classroom game about predicting popular answers. Each player
uses a Tkinter window to pick one of five answers. When time runs out, a survey board
reveals what each choice was worth and who picked it. The host runs the game from a console.

## Contents

- [Implementation status](#implementation-status)
- [Quick start](#quick-start)
- [Playing and scoring](#playing-and-scoring)
- [How messages travel](#how-messages-travel)
- [Repository guide](#repository-guide)
- [Hosting and console commands](#hosting-and-console-commands)
- [Localhost and LAN setup](#localhost-and-lan-setup)
- [Running the tests](#running-the-tests)
- [Four-client demonstration and rematch](#four-client-demonstration-and-rematch)
- [Troubleshooting](#troubleshooting)

## Implementation status

| What you can evaluate | Evidence at client revision `030958a` |
|---|---|
| Protocol framing, lobby and game rules, scoring, and question-bank validation | Tickets 01–05 are complete. The project includes 12 authored questions. |
| Connect, Lobby, Question, Reveal, and Game Over screens | Implemented. The client revision baseline had 58 passing automated tests with a Tk display available; the current full suite has 70 tests. |
| Hosting and multiplayer procedures below | Tickets 06–07 provide the TCP server, lobby, and full game loop. Ticket 10 adds headless coverage for T1–T4 and T6–T13, including a six-bot 3v3 game; T5 and GUI acceptance remain manual. |
| Live acceptance | Ticket 08 awaits a two-client lobby check and Ticket 09 awaits a four-client 2v2 game and rematch. The manual GUI checks and final T1–T13 acceptance review remain outstanding. |

## Quick start

Use Python **3.10 or newer** with Tkinter and a graphical desktop. Python’s standard library
provides all application and test dependencies. Open a checkout containing `client.py`
(for example, the `feature/client-gameplay` revision). In a terminal, change to the
repository root, the directory containing `SPEC.md` and `client.py`.

```sh
python --version
python -m tkinter
```

Close the Tk test window, then launch one player window:

```sh
python client.py
```

The Connect screen defaults to IP `127.0.0.1` and port `5050`. Enter a unique name
(1–16 characters after trimming, with no control characters). With a server listening,
choose **Connect** to register and see the lobby. To exercise the client on its own,
follow [Running the tests](#running-the-tests).

## Playing and scoring

1. **Lobby.** Pick blue Team A or red Team B. Each move must leave the team sizes within one
   player of each other. The host can start when the teams are equal, each has at least one
   player, and everyone has chosen a team.
2. **Question.** Seven questions are sampled without replacement. Each has five shuffled
   choices with hidden point values. Each player has 15 seconds to submit one final pick.
3. **Reveal.** The board shows all five answers in descending point order, the players who
   chose each, round scores, and running totals. It stays up for five seconds. Every player's
   pick counts, including teammates who picked the same answer.
4. **Result.** The higher total wins. A tie after seven rounds triggers one unused
   sudden-death question. A second tie is a draw.

**Worked round.** Suppose the board values are 32, 28, 22, 12, and 6 (100 in total).
Alice and Cara on Team A both picked the 32-point answer. Bob on Team B picked the
22-point answer, and Dana missed the deadline. A earns **64** and B earns **22**.
If the teams previously had 50 and 40, the reveal shows totals of **114** and **62**.
The board's 100 points describe answer popularity; they do not cap what a team can earn.

A missed or late answer earns zero. A player who disconnects before scoring earns zero for
that question; previously awarded points stay with the team. Play continues while both
teams have players. If one team empties, the remaining team wins. With no players left,
the game returns to the lobby.

## How messages travel

The diagram shows one client and the server design in the specification. Each connected
player has their own TCP connection. Arrows trace an answer out and a reply back.

```mermaid
flowchart LR
    subgraph Client
        UI["Tk main thread"]
        CR["Socket reader thread"]
        CQ["Thread-safe UI queue"]
        CR -->|enqueue| CQ
        CQ -->|poll every 50 ms| UI
    end
    subgraph Server
        Accept["Accept loop"] -->|starts one per client| SR["Reader thread"]
        SR -->|enqueue| SQ["Inbound queue"]
        Console["Host console thread"] --> SQ
        SQ --> Game["Game loop: state, timers, sends"]
    end
    UI -->|answer over TCP| SR
    Game -->|acknowledgement or broadcast over TCP| CR
```

- **Sockets and framing.** IPv4 TCP delivers an ordered stream of bytes. One read can
  contain part of a message or several messages. The shared protocol helpers buffer bytes
  and split on newline, decoding one UTF-8 JSON object per line (at most 4096 bytes before
  the newline). Each object has a string `type`.
- **Threads and queues.** Readers can wait for socket data without blocking the UI or
  changing game state. Thread-safe queues pass parsed messages to their owner. Only the
  client main thread touches Tk widgets and sends player actions. On the server the game
  loop owns mutations and sends; the console thread enqueues host commands.
- **Server authority.** A click sends a zero-based index, for example
  `{"type":"answer","option":2}` for the third displayed choice. The connection identifies
  the player. The server enforces its deadline, acknowledges accepted answers, and supplies
  the reveal, scores, and next phase. The client countdown is a visual guide.

## Repository guide

| Path | Purpose |
|---|---|
| [client.py](client.py) | Tkinter screens, connection lifecycle, reader and UI queue |
| [game.py](game.py) | Question loading, lobby rules, timed rounds, and scoring |
| [protocol.py](protocol.py) | JSON framing and shared socket send/receive helpers |
| [data/questions.json](data/questions.json) | Survey prompts, options, and point values |
| [tests/test_game.py](tests/test_game.py) | Question-bank and game-rule tests with a controlled clock |
| [tests/test_protocol.py](tests/test_protocol.py) | Framing, size limits, and socket behavior |
| [tests/bot.py](tests/bot.py) / [tests/test_integration.py](tests/test_integration.py) | Configurable headless clients and end-to-end TCP integration tests |
| [tests/test_client.py](tests/test_client.py) | Client lifecycle, scripted TCP exchanges, and Tk screen tests |
| [SPEC.md](SPEC.md) / [PROTOCOL.md](PROTOCOL.md) | Authoritative behavior, acceptance scenarios, and frozen v1 message definitions |
| [AGENTS.md](AGENTS.md) / [TASKS.md](TASKS.md) | Contributor conventions, ticket dependencies, and completion criteria |

## Hosting and console commands

From the repository root, launch the server with:

```sh
python server.py
```

The documented options are `--host` (default `0.0.0.0`), `--port` (default `5050`), and
`--questions` (default `data/questions.json`). For example, to listen only on this computer:

```sh
python server.py --host 127.0.0.1
```

Type the following **inside the running server console**:

| Command | When and why |
|---|---|
| `help` | List available commands. |
| `status` | Inspect the phase, connected players, teams, and scores. |
| `start` | Start with equal, fully assigned teams; after Game Over, reset scores for a rematch with those teams. |
| `lobby` | From Game Over, reset scores and return to team selection or admit new players. |
| `quit` | Notify connected clients, close connections, and exit. |

## Localhost and LAN setup

**One computer.** Open one terminal for the server and a separate terminal for each
player. Start the server once. In each player terminal run `python client.py`. Use
`127.0.0.1`, the server's port, and a different player name in each window.

**Multiple computers on one LAN.**

1. Put the host and players on the same LAN. Run the server on the host with its
   specified default bind address, `0.0.0.0`, which listens on all IPv4 interfaces.
2. Find the host's LAN IPv4 address in the network settings for its active Wi-Fi or
   Ethernet adapter. Give that address and the listening port to the players.
3. On each player computer, open the client checkout and run `python client.py`. Enter
   the **host's LAN address** in Server IP. On a player's computer, `127.0.0.1` points
   back to that same computer. `0.0.0.0` is a server bind address.
4. Register, choose teams, and compare rosters before the operator enters `start`.

## Running the tests

From the repository root:

```sh
python -m unittest discover -s tests -v
```

The server tests launch local server processes or use loopback sockets with a controlled
clock; the client tests use a scripted TCP peer and exercise the Tk event loop. Run on a
graphical desktop to include the GUI checks; inspect the summary for skipped tests on a
headless machine. See [Implementation status](#implementation-status) for the recorded
client baseline.

## Four-client demonstration and rematch

Use this as the live acceptance checklist with the server and client revisions under
evaluation. Allow about 2 minutes 20 seconds of timed play per seven-round game,
plus registration, host commands, and any tiebreaker.

1. Start one server and four client windows. Connect **Alice, Bob, Cara, Dana**. Assign
   them in order to **A, B, A, B**. Check that each client highlights its own player
   and shows both teams at 2v2.
2. At the server console, enter `status`, then `start`. Verify that all four clients
   show the same question and answer order and that points are hidden.
3. Have Alice and Cara pick the same answer, Bob pick a different answer, and Dana
   abstain. Check that submitted picks lock. At reveal, compare the four boards:
   A should earn twice its chosen value, B should earn Bob's value, and Dana adds zero.
4. Play through seven reveals. Compare picks, round awards, and running totals. Check the
   announced winner, or play the sudden-death question if tied. Keep the windows open.
5. From Game Over, enter `start` again. Complete a second game on the same connections.
   Verify the same teams, a new Question 1, fresh answer controls, and totals starting
   from zero. To demonstrate a tie deliberately, have corresponding players on opposing
   teams choose identical answers throughout regulation.
6. After the rematch, enter `lobby` to demonstrate team changes, then `quit` to end the
   session. Record the revisions and observed results alongside the [acceptance tests](SPEC.md#9-acceptance-tests).

## Troubleshooting

| Symptom | First check |
|---|---|
| Python cannot open a script | Run from the repository root. For a missing `server.py`, check the revision against [Implementation status](#implementation-status). |
| Tk fails to import or open a window | Use a Python 3.10+ installation with Tcl/Tk support and an active graphical session. Retry `python -m tkinter`. |
| Connection refused or timed out | Confirm the server is running and that both ends use the same IP destination and port. The client allows five seconds to establish TCP. |
| Localhost works but LAN clients fail | Check the bind address, host LAN address, matching port, and whether the host firewall permits inbound TCP on that port for the classroom network. Ask the network administrator whether classroom Wi-Fi isolates devices. |
| Port busy or invalid question file | Check for another listener or choose a free port with `--port` and enter it on every client. For a bank error, check the questions path and the field named in the validation error. |
| Name rejected or game already in progress | Choose a distinct 1–16 character name; duplicates are case-insensitive. New players must wait for the host to return to Lobby. |
| Team change or start refused | Alternate team assignments. A move may leave at most a one-player difference; starting requires equal teams, at least one on each, and everyone assigned. |
| Pick locked or rejected near zero | Only the first timely answer counts. The server clock determines acceptance; wait for the reveal to confirm the recorded picks. |
