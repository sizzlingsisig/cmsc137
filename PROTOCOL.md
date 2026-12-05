# Survey Showdown — Wire Protocol v1

**Status:** frozen. Any field or behavior change requires a new version.

## 1. Transport and framing

- TCP over IPv4, default port 5050, UTF-8.
- One JSON object per line, terminated by `\n`. No pretty-printing, no blank lines.
- Maximum 4096 bytes before the newline; longer is fatal.
- Top-level value must be an object with a string `type`.
- Unknown fields are ignored; missing required fields are errors.
- Client identity is the connection. The server never trusts identity, team, or score fields.

## 2. Handshake

1. Client connects.
2. Client sends `hello` within 10 seconds.
3. Server replies `welcome` or a fatal `error`.
4. Silent clients are closed without a reply.

`hello` is accepted once per connection.

## 3. Messages

| Direction | `type` | Purpose |
|---|---|---|
| C→S | `hello` | Register name |
| C→S | `join_team` | Pick or switch team in lobby |
| C→S | `answer` | Submit an option index |
| S→C | `welcome` | Registration accepted; initial state |
| S→C | `lobby_state` | Roster or teams changed |
| S→C | `question` | New question; answer clock starts |
| S→C | `answer_ack` | Answer accepted |
| S→C | `reveal` | Board, picks, round and total scores |
| S→C | `player_left` | Mid-game disconnect |
| S→C | `game_over` | Winner and final scores |
| S→C | `error` | Rejected input |
| S→C | `server_closing` | Server shutting down |

### `hello` (C→S)

| Field | Type | Notes |
|---|---|---|
| `type` | string | `"hello"` |
| `version` | int | `1` |
| `name` | string | 1–16 chars after strip; no control chars |

```json
{"type": "hello", "version": 1, "name": "Alice"}
```

### `welcome` (S→C)

| Field | Type | Notes |
|---|---|---|
| `type` | string | `"welcome"` |
| `version` | int | `1` |
| `player_id` | int | Server-assigned, starts at 1, never reused |
| `name` | string | As registered |
| `team` | string \| null | `"A"`, `"B"`, or null |
| `lobby` | object | Lobby snapshot (below) |

### Lobby object

```json
{
  "players": [
    {"id": 1, "name": "Alice", "team": "A"},
    {"id": 2, "name": "Bob", "team": null}
  ],
  "teams": {"A": 1, "B": 0},
  "can_start": false
}
```

`can_start` is true only when both teams are equal size (≥ 1) and every
connected player has a team.

### `lobby_state` (S→C)

| Field | Type | Notes |
|---|---|---|
| `type` | string | `"lobby_state"` |
| `lobby` | object | Full snapshot; replaces the client's roster |

### `join_team` (C→S)

| Field | Type | Notes |
|---|---|---|
| `type` | string | `"join_team"` |
| `team` | string | `"A"` or `"B"` |

Lobby only. Rejected with `team_full` if the move would make sizes differ by more than 1.

### `question` (S→C)

| Field | Type | Notes |
|---|---|---|
| `type` | string | `"question"` |
| `number` | int | 1-based; sudden death is `total + 1` |
| `total` | int | 7 |
| `sudden_death` | bool | True for the tiebreaker |
| `text` | string | Question prompt |
| `options` | array[string] | Exactly 5, presentation order |
| `time_limit` | int | Seconds (15) |

`answer.option` indexes this array. Point values are never sent here.

### `answer` (C→S)

| Field | Type | Notes |
|---|---|---|
| `type` | string | `"answer"` |
| `option` | int | 0–4 in the current `question.options` |

### `answer_ack` (S→C)

| Field | Type | Notes |
|---|---|---|
| `type` | string | `"answer_ack"` |
| `option` | int | Echoes the accepted index |

### `reveal` (S→C)

| Field | Type | Notes |
|---|---|---|
| `type` | string | `"reveal"` |
| `number` | int | Same as the question |
| `sudden_death` | bool | Same as the question |
| `options` | array[object] | `{text, points, chosen_by[]}`, sorted by points descending |
| `round_points` | object | `{"A": int, "B": int}` earned this question |
| `total_points` | object | `{"A": int, "B": int}` cumulative |
| `next_in` | int | Seconds until the next message (5) |

### `player_left` (S→C)

| Field | Type | Notes |
|---|---|---|
| `type` | string | `"player_left"` |
| `player_id` | int | Departed player |
| `name` | string | Departed player |
| `team` | string | `"A"` or `"B"` |

Sent only for disconnects during an active game or game-over. Lobby disconnects
are conveyed by `lobby_state`.

### `game_over` (S→C)

| Field | Type | Notes |
|---|---|---|
| `type` | string | `"game_over"` |
| `winner` | string | `"A"`, `"B"`, or `"draw"` |
| `scores` | object | `{"A": int, "B": int}` |
| `reason` | string | `"complete"` or `"team_empty"` |

### `error` (S→C)

| Field | Type | Notes |
|---|---|---|
| `type` | string | `"error"` |
| `code` | string | See below |
| `message` | string | Human-readable |
| `fatal` | bool | Close after sending when true |

| Code | Fatal | Cause |
|---|---|---|
| `bad_handshake` | yes | First message is not `hello` |
| `bad_json` | yes | Invalid JSON or not an object |
| `line_too_long` | yes | Line exceeds 4096 bytes |
| `bad_version` | yes | Version is not 1 |
| `bad_name` | yes | Empty, too long, or control chars |
| `name_taken` | yes | Case-insensitive duplicate |
| `game_in_progress` | yes | `hello` while a game is active |
| `unknown_type` | no | Unrecognized `type` |
| `bad_field` | no | Missing or invalid field |
| `not_in_lobby` | no | `join_team` outside the lobby |
| `team_full` | no | Move would break the balance rule |
| `already_answered` | no | Second answer for the current question |
| `not_accepting_answers` | no | No question active, or deadline passed |

### `server_closing` (S→C)

| Field | Type | Notes |
|---|---|---|
| `type` | string | `"server_closing"` |
| `message` | string | Reason |

## 4. Server rules

- Register only in the lobby; late connections get a fatal `game_in_progress`.
- `join_team` only in the lobby; `|size(A) - size(B)| <= 1` after every move.
- Start (console only): equal teams, at least 1 each, every connected player assigned.
- Answer: only during a question, before the deadline, once per player.
- Deadlines use a monotonic clock. Client countdowns are cosmetic.
- Scores and reveals come only from server state.
- A send failure or 1-second writability timeout disconnects that client.

## 5. Sequences

```
Client A                 Server                  Client B
   |---- hello ----------->|                        |
   |<--- welcome ----------|                        |
   |<--- lobby_state ------|----------------------->|
   |---- join_team --------|                        |
   |<--- lobby_state ------|----------------------->|
   |                       |<---- join_team --------|
   |<--- lobby_state ------|----------------------->|
   |                       |   (console: start)     |
   |<--- question ---------|----------------------->|
   |---- answer ---------->|                        |
   |<--- answer_ack -------|                        |
   |                       |<---- answer -----------|
   |<--- reveal -----------|----------------------->|
   |<--- question ---------|----------------------->|   (next round)
```

## 6. Constants

| Name | Value |
|---|---|
| Protocol version | 1 |
| Default port | 5050 |
| Max line | 4096 bytes |
| Handshake timeout | 10 s |
| Answer window | 15 s |
| Reveal window | 5 s |
| Questions per game | 7 |
| Options per question | 5 |
| Points per question | 100 |
| Name length | 1–16 chars |
