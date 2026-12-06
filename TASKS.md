# Survey Showdown — Task Tickets

Implementation breakdown of `SPEC.md` v1.0. `SPEC.md` is authoritative; if a
ticket and the spec disagree, the spec wins. Wire format: `PROTOCOL.md`.
Coding rules: `AGENTS.md`.

**Status:** 8 / 11 complete

On completion: change `[ ]` to `[x]`, update the count, and add
`Done: YYYY-MM-DD`. Keep `.tmp/tasks/survey-showdown/` in sync. A ticket is
done only when its acceptance criteria and tests pass.

## Foundations

- [x] **01 — Protocol framing and send/recv helpers**
  - Depends on: none
  - Deliverables: `protocol.py`, `tests/test_protocol.py`
  - Done when: one JSON object per UTF-8 line; split and coalesced reads work;
    lines over 4096 bytes fail before parsing; sends use a 1s writability check;
    T1–T2 pass.
  - Spec: §4, §8.
  - Done: 2026-12-05

- [x] **02 — Lobby state and team rules**
  - Depends on: `01`
  - Deliverables: `game.py`, `tests/test_game.py`
  - Done when: lobby phase and server-owned names/ids; a move that makes
    `|A-B| > 1` is rejected with `team_full`; `start` requires equal teams of at
    least 1 and every player assigned; lobby disconnect updates the roster;
    T3–T4 pass.
  - Spec: §3.1, §3.4.
  - Done: 2026-12-05

- [x] **03 — Round loop and scoring**
  - Depends on: `02`
  - Deliverables: `game.py`, `tests/test_game.py`
  - Done when: 7 questions sampled without replacement; 5 options shuffled per
    presentation; one 15s answer per player; duplicate and late answers
    rejected; team score sums chosen option points; reveal sorted by points;
    fake-clock tests; T6–T8 pass.
  - Spec: §3.2, §3.3.
  - Done: 2026-12-05

- [x] **04 — Sudden death, disconnects, and rematch**
  - Depends on: `03`
  - Deliverables: `game.py`, `tests/test_game.py`
  - Done when: a tie after question 7 runs one sudden-death question; a second
    tie is a draw; mid-game disconnect continues play; empty team ends with
    `team_empty`; zero players returns to lobby; `start`/`lobby` reset scores;
    T10 and T12 pass.
  - Spec: §3.4, §3.5.
  - Done: 2026-12-05

- [x] **05 — Question bank and startup validation**
  - Depends on: `04`
  - Deliverables: `data/questions.json`, `game.py`, `tests/test_game.py`
  - Done when: at least 12 questions with unique ids; 5 options each; points
    sum to 100; loader rejects missing/short/duplicate/bad data with a clear
    error; tests cover valid and invalid files.
  - Spec: §5, §7.
  - Done: 2026-12-05

## Server + client

- [x] **06 — Server networking and lobby**
  - Depends on: `02`; can run alongside `03`–`05`
  - Deliverables: `server.py`
  - Done when: accept loop and one reader thread per client; 10s handshake;
    `hello`/`welcome`/`join_team`/`lobby_state`; team balance; readers only
    enqueue; console `status`/`help`/`quit`; malformed input closes only the
    offender; T2 and T11 pass.
  - Spec: §2, §4, §5, §8.
  - Done: 2026-12-06

- [x] **07 — Server game loop and full game**
  - Depends on: `05`, `06`
  - Deliverables: `server.py`, `tests/bot.py`
  - Done when: console `start` validates teams; game loop is the only state
    writer and sender; question/reveal/answer flow; duplicate and late answer
    errors; game over, sudden death, `team_empty`, and rematch paths; a bot can
    register and finish a game; `quit` broadcasts `server_closing`; T4, T6–T10,
    and T12 pass.
  - Spec: §3, §4, §5, §8.
  - Done: 2026-12-06

- [ ] **08 — Client connect and lobby screens**
  - Depends on: `06`; can run alongside `07`
  - Deliverables: `client.py`
  - Done when: Connect screen with defaults and 5s timeout; Lobby roster by
    team, current player highlighted, blue/red colors, Team A/B buttons; reader
    thread only enqueues; Tk polls with `after(50ms)`; two clients see roster
    updates; window close is clean.
  - Spec: §6.

- [ ] **09 — Client question, reveal, and game-over screens**
  - Depends on: `07`, `08`
  - Deliverables: `client.py`
  - Done when: Question screen with countdown and one answer; Reveal sorted by
    points with picks, round points, totals, and next-in countdown; Game over
    with winner/draw, scores, and waiting message; fatal errors return to
    Connect; four GUI clients finish 2v2 and a rematch; T5 passes.
  - Spec: §6.

## Verification

- [x] **10 — Headless bot and integration tests**
  - Depends on: `07`; can run alongside `08`–`09`
  - Deliverables: `tests/bot.py`, `tests/test_integration.py`
  - Done when: bot supports N clients with configurable name/team/answers;
    headless coverage for T1–T4 and T6–T13; six bots finish 3v3 with consistent
    scores; malformed input, disconnects, and late joins do not affect others;
    unittest discovery passes.
  - Spec: §9.
  - Done: 2026-12-06

- [ ] **11 — README, demo rehearsal, and acceptance pass**
  - Depends on: `09`, `10`
  - Deliverables: `README.md`
  - Done when: README has setup, server/client commands, console commands,
    test command, and four-client demo; T1–T13 checked; two consecutive games
    including a rematch run without a server restart; six clients connect at
    once; no third-party packages.
  - Spec: §9, §10.

## Exit criteria

- All 11 boxes checked.
- T1–T13 pass.
- Four GUI clients complete a 2v2 game and a rematch.
- Six headless clients complete a 3v3 game.
- README documents run and demo steps.
- Standard library only.
