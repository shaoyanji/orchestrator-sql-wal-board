# Workflow

## Standard Loop (per delegated task)

1. **Discover context**
   - `board.py tasks`
   - `board.py list --task-id <TASK_ID>` (if existing)

2. **Claim / initialize task**
   - `task-create` (new) or `task-set --status in_progress --owner <agent>`

3. **Execute bounded step**
   - run only one explicit objective for this turn
   - keep stop condition fixed (time/iteration/result)

4. **Post evidence event**
   - `post --kind progress|evidence`
   - include `details_json` with command, path, result

5. **Handoff if perspective changes**
   - `handoff --from <agentA> --to <agentB>`

6. **Finalize task**
   - `task-set --status done|blocked`
   - `post --kind done|blocker`

## Event Kinds (recommended)

- `claim`
- `progress`
- `evidence`
- `decision`
- `handoff`
- `blocker`
- `done`

## Perspectives

- `planner`
- `executor`
- `reviewer`
- `handoff`

## Quality Gates

A delegate output is accepted only if it has:
- **freshness** (ran on current branch/state),
- **evidence** (command output/diff/test result),
- **scope fit** (answers requested objective),
- **explicit status** (pass/fail/blocked).

## Example

```bash
python3 orchestrator/board.py task-create \
  --task-id FIB-201 \
  --title "Fix codec round-trip mismatch" \
  --owner pi --status queued --priority high

python3 orchestrator/board.py task-set --task-id FIB-201 --status in_progress --owner pi

python3 orchestrator/board.py post \
  --actor pi --kind evidence --task-id FIB-201 --status running \
  --perspective executor \
  --summary "Reproduced failure in TestLosslessCompression" \
  --details-json '{"cmd":"go test ./...","result":"fail"}'

python3 orchestrator/board.py handoff \
  --from pi --to blaueklaue --task-id FIB-201 \
  --summary "Patch ready for review"
```

## Anti-duplication rule
Before any new subtask, agent must check board history and reuse prior evidence unless stale.