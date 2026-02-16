# Orchestrator Board (SQL WAL)

A shared, append-only coordination board for multi-agent execution.

- DB: `/home/claw/.openclaw/workspace/orchestrator/board.db`
- CLI: `/home/claw/.openclaw/workspace/orchestrator/board.py`
- SQLite mode: `WAL` (concurrent reads + serialized writes)

## Why

Use this board as a single source of orchestration truth:
- task ownership + state
- event stream of progress/handoffs/blockers
- perspective changes (`planner`, `executor`, `reviewer`, `handoff`)
- evidence links to avoid duplicated work

## Core rules

1. Read board state before starting work.
2. Claim/update task state first.
3. Post progress with evidence pointers (paths, commands, test results).
4. Post handoff when switching agent perspective.
5. No summary without verify artifacts.

## Quick commands

```bash
# init schema + WAL
python3 orchestrator/board.py init

# create task
python3 orchestrator/board.py task-create \
  --task-id FIB-101 \
  --title "Fix fib_coder round-trip lossless decode" \
  --owner pi \
  --status queued \
  --priority high

# update task status
python3 orchestrator/board.py task-set --task-id FIB-101 --status in_progress --owner pi

# append event
python3 orchestrator/board.py post \
  --actor pi \
  --kind progress \
  --task-id FIB-101 \
  --status running \
  --perspective executor \
  --summary "Reproduced decode mismatch on TestLosslessCompression" \
  --details-json '{"cmd":"go test ./...","result":"fail"}'

# handoff to reviewer
python3 orchestrator/board.py handoff \
  --from pi --to blaueklaue \
  --task-id FIB-101 \
  --summary "Patch ready for verification"

# read stream
python3 orchestrator/board.py list --limit 30
python3 orchestrator/board.py list --task-id FIB-101 --limit 50
python3 orchestrator/board.py tasks --limit 20
```

## Event kinds (recommended)

- `claim` (task claimed)
- `progress` (intermediate state)
- `evidence` (test/diff/log artifact)
- `blocker` (cannot proceed)
- `decision` (triage/accept/reject)
- `handoff` (perspective switch)
- `done` (task complete)

## Perspective values

- `planner`
- `executor`
- `reviewer`
- `handoff`

## Anti-duplication pattern

Before starting a subtask:
1. `list --task-id ...`
2. reuse existing evidence/events
3. only run missing steps
4. post `decision` if rejecting prior output (with reason)
