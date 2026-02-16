---
name: orchestrator-causality-board
description: SQL-WAL orchestration board with semantic preflight checksums, regret-weighted routing, counterfactual memory, perspective compiler, and replayable causality edges. Use when coordinating multi-agent execution with anti-duplication and verifiable handoffs.
---

# Orchestrator Causality Board

Use `board.py` as the single coordination surface.

## Core loop

1. `task-create` or `task-set` to claim work.
2. `preflight` to emit intent/target/stop hashes.
3. `post` evidence/progress events during execution.
4. `verify` against preflight hashes before completion.
5. `handoff` when perspective changes.
6. `done` status only after evidence.

## Novel features

- **Counterfactual ledger**
  - `counterfactual` / `counterfactual-list`
  - Store rejected alternatives + reason to reduce repeated dead ends.

- **Semantic checksums**
  - `preflight`, `verify`
  - Detect drift between intended and observed execution semantics.

- **Regret-weighted routing**
  - `stat`, `route`
  - Track completion/rework/failure by actor+task_type and route to lowest-regret candidate.

- **Perspective compiler**
  - `compile-view --view planner|executor|reviewer`
  - Project one task into role-specific action views.

- **Causality graph replay**
  - `edge`, `trace`
  - Link evidence/decisions/handoffs for replayable provenance.

## Minimal command examples

```bash
python3 board.py init
python3 board.py task-create --task-id FIB-301 --title "Fix codec" --owner pi --task-type codec --status queued
python3 board.py preflight --actor pi --task-id FIB-301 --intent "fix codec" --target "internal/fib_coder" --stop-condition "go test ./... passes"
python3 board.py post --actor pi --kind evidence --task-id FIB-301 --status running --summary "reproduced failure" --details-json '{"cmd":"go test ./...","result":"fail"}'
python3 board.py verify --actor blaueklaue --preflight-event-id 12 --intent "fix codec" --target "internal/fib_coder" --stop-condition "go test ./... passes" --link
python3 board.py stat --actor pi --task-type codec --outcome completion
python3 board.py route --task-type codec --candidates pi,picobot,picoclaw,tgpt
python3 board.py handoff --from pi --to blaueklaue --task-id FIB-301 --summary "patch ready"
python3 board.py edge --from-event-id 12 --to-event-id 20 --relation supports
python3 board.py trace --task-id FIB-301
```

## Acceptance gate

Reject delegate output unless it has:
- fresh branch/HEAD context,
- explicit command/test evidence,
- scope fit,
- explicit status (pass/fail/blocked).

## Fusion gate (ETag + JSON)

Delegate responses must include strict JSON + etag object:

```json
{"status":"ok|fail","evidence":"...","exit_code":0,"next":"...","etag":{"contract_ok":1,"semantic_ok":1,"snr":0.97}}
```

Use drill:

```bash
python3 scripts/agent_fusion_drill.py --workdir /home/claw/.openclaw/workspace
```

Promote output only if `contract_ok=1`, `semantic_ok=1`, and evidence is non-empty.
