# ETag + JSON Contract Fusion

This repo uses two gates together:

1. **Structural gate (JSON contract)**
   - Required response shape for delegates:
   - `{"status","evidence","exit_code","next","etag"}`

2. **Semantic gate (etag object)**
   - Required etag keys:
   - `{"contract_ok","semantic_ok","snr"}`
   - `contract_ok` and `semantic_ok` are binary (0/1)
   - `snr` is float in `[0,1]`

Only outputs that pass both gates are promotable.

## Drill all agents

```bash
python3 scripts/agent_fusion_drill.py --workdir /home/claw/.openclaw/workspace
```

Optional agents:

```bash
python3 scripts/agent_fusion_drill.py --agents picobot,picoclaw
```

## Promotion rule

Promote delegate result only if:
- JSON schema valid,
- etag valid,
- `etag.contract_ok == 1`,
- `etag.semantic_ok == 1`,
- and evidence is non-empty.
