#!/usr/bin/env python3
import argparse
import json
import re
import subprocess
import sys
from typing import Any

AGENTS = {
    "picobot": ["picobot", "agent", "-m"],
    "picoclaw": ["picoclaw", "agent", "-m"],
    "pi": ["pi", "-p"],
}

PROMPT = (
    'Run: sqlite3 board.db "select 1;" then return ONE-LINE JSON only with keys '
    'status,evidence,exit_code,next,etag. '
    'etag must be object with keys contract_ok (0|1), semantic_ok (0|1), snr (0..1). '
    'Example: {"status":"ok","evidence":"1","exit_code":0,"next":"",'
    '"etag":{"contract_ok":1,"semantic_ok":1,"snr":0.97}}'
)

REQUIRED_KEYS = {"status", "evidence", "exit_code", "next", "etag"}
REQUIRED_ETAG = {"contract_ok", "semantic_ok", "snr"}


def run(agent: str, workdir: str, timeout: int) -> tuple[int, str, str]:
    cmd = AGENTS[agent] + [PROMPT]
    p = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def extract_json(text: str) -> str | None:
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    for ln in reversed(lines):
        if ln.startswith("{") and ln.endswith("}"):
            return ln
    m = re.findall(r"\{.*\}", text, flags=re.DOTALL)
    return m[-1] if m else None


def validate(obj: dict[str, Any]) -> tuple[bool, str]:
    if set(obj.keys()) != REQUIRED_KEYS:
        return False, f"keys:{sorted(obj.keys())}"
    if obj["status"] not in ("ok", "fail"):
        return False, "status"
    if not isinstance(obj["evidence"], str):
        return False, "evidence"
    if not isinstance(obj["exit_code"], int):
        return False, "exit_code"
    if not isinstance(obj["next"], str):
        return False, "next"
    et = obj["etag"]
    if not isinstance(et, dict) or set(et.keys()) != REQUIRED_ETAG:
        return False, "etag_keys"
    if et["contract_ok"] not in (0, 1) or et["semantic_ok"] not in (0, 1):
        return False, "etag_binary"
    try:
        snr = float(et["snr"])
    except Exception:
        return False, "etag_snr"
    if snr < 0 or snr > 1:
        return False, "etag_snr_range"
    return True, "ok"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agents", default="picobot,picoclaw,pi")
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--timeout", type=int, default=70)
    args = ap.parse_args()

    agents = [a.strip() for a in args.agents.split(",") if a.strip()]
    results = []
    all_ok = True
    for a in agents:
        rc, out, err = run(a, args.workdir, args.timeout)
        j = extract_json(out)
        if not j:
            results.append({"agent": a, "ok": False, "reason": "no_json", "rc": rc, "stdout_tail": out[-400:], "stderr_tail": err[-200:]})
            all_ok = False
            continue
        try:
            obj = json.loads(j)
        except Exception as e:
            results.append({"agent": a, "ok": False, "reason": f"invalid_json:{e}", "raw": j, "rc": rc})
            all_ok = False
            continue
        ok, reason = validate(obj)
        results.append({"agent": a, "ok": ok, "reason": reason, "rc": rc, "payload": obj})
        if not ok:
            all_ok = False

    print(json.dumps({"ok": all_ok, "results": results}, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
