# Formation

## Objective
Create a shared, low-overhead coordination layer for multi-agent execution that:
- preserves evidence and decisions,
- reduces duplicated work,
- supports perspective shifts (planner/executor/reviewer),
- and remains resilient under partial failures.

## Design Choice: SQLite + WAL

Why SQLite WAL instead of chat-only coordination:
- **Single source of truth** for task lifecycle and event history.
- **Append-first event stream** with cheap reads for all agents.
- **Concurrency-friendly** (`journal_mode=WAL`) for multi-reader + serialized writer workload.
- **Low operational burden** (no separate DB service required).

## Data Model

### `tasks`
Represents current state:
- `task_id` (PK)
- `title`, `owner`, `status`, `priority`
- `acceptance`
- timestamps

### `events`
Append-only execution history:
- `id` (monotonic)
- `ts`, `actor`, `perspective`, `kind`
- `task_id`, `status`, `summary`
- `details_json` (commands, test results, refs)
- optional `dedupe_key`

This split enables:
- fast “current status” lookup (`tasks`)
- full provenance/time-ordered replay (`events`)

## Operational Principles

1. **Read before write**: agents check existing board state before acting.
2. **Claim explicitly**: ownership + status update before execution.
3. **Evidence-first events**: no narrative claims without command/test/diff refs.
4. **Perspective switching by event**: handoff events formalize role changes.
5. **Anti-duplication by history reuse**: new work references prior event artifacts.

## Outcome
A durable orchestration substrate that allows imperfect triage without redoing the same work repeatedly.