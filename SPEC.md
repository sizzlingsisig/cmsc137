# Survey Showdown — Specification

**Version:** 1.0 (locked) · **Stack:** Python 3.10+, standard library only
**Transport:** TCP (IPv4), newline-delimited JSON · **Demo:** 4 players (2v2), 6+ supported

## 1. Summary

Two teams answer seven multiple-choice survey questions. Every player answers
within 15 seconds; points come from how popular their choice was. The server
reveals the board, updates team scores, and announces the winner. Clients are
Tkinter apps; the server is driven from its console.

**Goals**
1. Demonstrate TCP: accept loop, thread per client, framing, broadcast, teardown.
2. Run 4–6 GUI clients without deadlocks or interleaved-message bugs.
3. Keep rules deterministic and demo-safe.

**Non-goals:** accounts, chat, reconnection, saved stats, spectators, multiple
game rooms, TLS, web/mobile clients, audio, animation.

## 2. Architecture

```
Client: Tk UI ⇄ UI queue ⇄ reader thread ⇄ TCP
Server: accept loop → reader thread per client → inbound queue → game loop
        console thread ──────────────────────► inbound queue
```

| Thread | Count | Owns |
|---|---|---|
| Accept loop (main) | 1 | listening socket, spawns reader threads |
| Reader | 1 per client | `recv`, framing, JSON parse, enqueue |
| Game loop | 1 | all game state, timers, all sends |
| Console | 1 | stdin commands, enqueue |

**Invariants**
- Only the game loop mutates game state.
- Reader threads never send and never call game logic.
- All game messages are sent by the game loop.
- The client reader thread only pushes messages to a queue; Tk runs on the main thread.

## 3. Game rules

### 3.1 Lobby and teams
- Two teams: `A` and `B`.
- Players pick a team; any move that makes sizes differ by more than 1 is rejected.
- A game starts only when both teams are equal size (≥ 1 each) and every
  connected player is assigned. The operator starts it from the console.
- New connections are refused while a game is active.

### 3.2 Round
- 7 questions sampled without replacement from at least 12 in `data/questions.json`.
- Exactly 5 options; shuffled per presentation; points hidden until the reveal.
- 15-second answer window, one final answer per player.
- 5-second reveal: options sorted by points, each player's pick, round points,
  totals. The next question then starts automatically.
- After the seventh reveal, the game ends.
- A tie goes to one sudden-death question from the unused pool; still tied = draw.

### 3.3 Scoring
- Each option has integer survey points; a question's options sum to 100.
- Team score += the points of the option each player chose.
- Teammates may choose the same option; both score.
- No answer, late answer, or disconnected player scores 0 for that question.
- Points already earned are never removed on disconnect.

### 3.4 Disconnects
- The player is removed immediately; the game continues.
- If a team reaches zero players, the other team wins (`reason: team_empty`).
- If no players remain, return to the lobby with no winner.
- In the lobby, a disconnect broadcasts an updated roster.

### 3.5 Rematch
- After game over the server waits in the game-over state.
- `start` resets scores and starts a new game with the same teams (requires equal sizes).
- `lobby` resets scores and returns to the lobby for team changes or new joins.

## 4. Protocol

[v1, frozen](PROTOCOL.md). Summary:

| Direction | Messages |
|---|---|
| C→S | `hello`, `join_team`, `answer` |
| S→C | `welcome`, `lobby_state`, `question`, `answer_ack`, `reveal`, `player_left`, `game_over`, `error`, `server_closing` |

- UTF-8 JSON, one object per line, 4096-byte line cap.
- The server validates everything; client-supplied identity, teams, and scores are ignored.
- Malformed input kills only the offending connection. Fatal errors are sent before closing.

## 5. Server

`python server.py [--host 0.0.0.0] [--port 5050] [--questions data/questions.json]`

| Command | Effect |
|---|---|
| `start` | Start from lobby; from game over, reset scores and start with current teams |
| `lobby` | From game over: reset scores, return to lobby |
| `status` | Print phase, teams, scores, connected players |
| `help` | List commands |
| `quit` | Send `server_closing`, close connections, exit |

- Timestamped log for joins, team moves, questions, answers, reveals, disconnects, errors.
- Bad commands print a reason and never crash the server.
- Handshake deadline 10s. Sends use a 1s writability check; stuck clients are dropped.
- `questions.json` is validated at startup; invalid data exits with a specific error.

## 6. Client

`python client.py` → IP, port, name → Connect.

| Screen | Contents |
|---|---|
| Connect | IP (default 127.0.0.1), port (5050), name, Connect, error label |
| Lobby | Players by team, Team A / Team B buttons, waiting/readiness hint |
| Question | "Question n of 7" or "Sudden death", text, 5 option buttons, countdown |
| Reveal | Options by points, picks, round points, totals, next-in countdown |
| Game over | Winner or Draw, final scores, "Waiting for host…" |

- Team A blue, Team B red; current player highlighted.
- Base font ≥ 14 px, question text ≥ 20 px.
- Connect timeout 5s. A fatal error or socket close returns to Connect with the reason.

## 7. Question data

`data/questions.json`: array of ≥ 12 objects. Unique integer `id`; `text` 1–160
chars; exactly 5 options; option text 1–60 chars; integer points ≥ 0 summing to
100. One clearly most-popular option; no duplicate meanings.

```json
{
  "id": 1,
  "text": "Name something people do when they wake up.",
  "options": [
    {"text": "Check their phone", "points": 32},
    {"text": "Brush their teeth", "points": 28},
    {"text": "Drink coffee", "points": 22},
    {"text": "Shower", "points": 12},
    {"text": "Go back to sleep", "points": 6}
  ]
}
```

## 8. Failure handling

| Situation | Behavior |
|---|---|
| Malformed JSON / oversized line | Fatal `error`, close that connection; server continues |
| Unknown type / bad field | Non-fatal `error`, ignore message |
| Duplicate or late answer | Non-fatal `error`, ignore |
| Slow or dead client on send | Drop that client; game continues |
| Invalid `start` | Console reason; no state change |
| Mid-game disconnect | Remove player, broadcast; end only if a team empties |
| Quit / Ctrl-C | Broadcast `server_closing`, close all, exit |
| Port busy / bad question file | Clear startup error, exit code 1 |

## 9. Acceptance tests

| # | Test | Expected |
|---|---|---|
| T1 | Two messages in one write; one message split across two writes | Each processed exactly once |
| T2 | Line > 4096 bytes | Fatal `line_too_long`; others unaffected |
| T3 | Alice → A, Bob → A | Bob rejected `team_full`; A=1, B=0 |
| T4 | `start` with 1v0, 2v1, or unassigned player | Refused; no question sent |
| T5 | 4 GUI clients, 2v2, full game | 7 reveals; scores match picks; winner announced |
| T6 | Player never answers | 0 points; reveal at 15s |
| T7 | Second answer | `already_answered`; first answer scored |
| T8 | Answer after deadline | `not_accepting_answers`; ignored |
| T9 | Connect during a question | Fatal `game_in_progress`; closed |
| T10 | Disconnect mid-game, then empty a team | `player_left`; game continues; `team_empty` |
| T11 | Malformed JSON; unknown type | Fatal close vs non-fatal error; server survives |
| T12 | Tie, then rematch | Sudden death runs; `start` resets scores |
| T13 | 6 headless bots, 3v3 | No exceptions; consistent scores |

## 10. Build order

1. `protocol.py` + framing tests.
2. `game.py` + rule tests with a fake clock.
3. `server.py` + headless bot: register → lobby → full game.
4. `data/questions.json`: 12 authored questions.
5. `client.py`: Connect → Lobby → Question → Reveal → Game over.
6. Run T1–T13, write `README.md`, rehearse the demo.

**Demo:** start server; four clients join `127.0.0.1:5050`; 2v2; `start`;
play seven questions; `start` again for a rematch.

**Done:** T1–T13 pass, two consecutive games run without a server restart, six
clients connect at once, README has run/demo steps, no third-party packages.
