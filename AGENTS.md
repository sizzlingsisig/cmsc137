# AGENTS.md — Survey Showdown

Two-team TCP survey game. Python 3.10+, standard library only.
`SPEC.md` defines behavior; `PROTOCOL.md` defines the wire format. Read both before changing either.

## Commands
- Server: `python server.py` (default `0.0.0.0:5050`)
- Client: `python client.py`
- Tests: `python -m unittest discover -s tests -v`

## Layout
- `protocol.py` — newline-delimited JSON framing and send/recv helpers.
- `game.py` — pure rules and state; no sockets or threads; clock injected.
- `server.py` — accept loop, reader threads, game loop, console, message mapping.
- `client.py` — Tkinter UI plus one socket reader thread.
- `data/questions.json` — question bank.
- `tests/` — unittest suites and a headless bot.
- `TASKS.md` — implementation checklist derived from `SPEC.md`; update as tickets complete.

## Tasks
- `TASKS.md` is the ticket breakdown of `SPEC.md`; the spec is authoritative.
- Update `TASKS.md` when a ticket completes: check the box, update the status
  count, and add the completion date.
- Keep `.tmp/tasks/survey-showdown/` in sync with `TASKS.md`.
- A ticket is done only when its acceptance criteria and tests pass.
- Keep completed tickets in the list as the record; do not delete them.

## Keep it simple
- Standard library only. No new dependencies, async, frameworks, or generic abstractions. 
- Smallest change that works. No config layers, plugin points, or features outside the spec.
- Plain functions and simple classes. Messages are dicts. No class hierarchies.
- One module owns one concern. Split a file when it stops fitting in your head, not preemptively.
- PEP 8, 4 spaces, `snake_case`, `PascalCase`, max 100 columns.
- Type hints on public functions and module boundaries; skip obvious locals.

## Comments
- Comment blocks that need context, and explain *why*. Do not narrate what a line does.
- No docstring on every function. One short docstring only when the contract is not obvious.
- No banner comments, commented-out code, or stale TODOs.
- Prefer clear names over comments; if a block needs a paragraph, extract a function.

## Architecture rules
- The game loop is the only writer of game state. Reader threads parse and enqueue; they never mutate state or send.
- All framing goes through `protocol.py`. Never `json.loads` a raw socket read elsewhere.
- The server owns names, teams, scores, and deadlines. Ignore client-supplied copies.
- Tkinter runs only on the main thread; the client reader thread only pushes messages to a queue.
- Protocol is v1. Any behavior change updates `PROTOCOL.md` first.

## Done means
- `python -m unittest discover -s tests` passes.
- The demo in `SPEC.md` runs end to end with four clients.
- Malformed input and disconnects never produce a traceback.
