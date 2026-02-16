#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

DEFAULT_DB = os.path.expanduser("./board.db")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def h8(s: str) -> str:
    return hashlib.sha256((s or "").encode("utf-8")).hexdigest()[:16]


def connect(db_path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def init_schema(conn: sqlite3.Connection):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            created_ts TEXT NOT NULL,
            updated_ts TEXT NOT NULL,
            title TEXT NOT NULL,
            owner TEXT,
            status TEXT NOT NULL,
            priority TEXT DEFAULT 'normal',
            acceptance TEXT DEFAULT '',
            task_type TEXT DEFAULT 'general',
            notes_json TEXT NOT NULL DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            actor TEXT NOT NULL,
            perspective TEXT NOT NULL DEFAULT 'executor',
            kind TEXT NOT NULL,
            task_id TEXT,
            status TEXT,
            summary TEXT NOT NULL,
            details_json TEXT NOT NULL DEFAULT '{}',
            refs_json TEXT NOT NULL DEFAULT '[]',
            parent_id INTEGER,
            dedupe_key TEXT,
            source TEXT DEFAULT 'agent',
            intent_hash TEXT,
            target_hash TEXT,
            stop_hash TEXT,
            confidence REAL,
            FOREIGN KEY(task_id) REFERENCES tasks(task_id)
        );

        CREATE TABLE IF NOT EXISTS event_edges (
            edge_id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_event_id INTEGER NOT NULL,
            to_event_id INTEGER NOT NULL,
            relation TEXT NOT NULL,
            created_ts TEXT NOT NULL,
            UNIQUE(from_event_id, to_event_id, relation),
            FOREIGN KEY(from_event_id) REFERENCES events(id),
            FOREIGN KEY(to_event_id) REFERENCES events(id)
        );

        CREATE TABLE IF NOT EXISTS counterfactuals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            actor TEXT NOT NULL,
            rejected_option TEXT NOT NULL,
            rejection_reason TEXT NOT NULL,
            expected_regret REAL DEFAULT 0,
            created_ts TEXT NOT NULL,
            FOREIGN KEY(task_id) REFERENCES tasks(task_id)
        );

        CREATE TABLE IF NOT EXISTS agent_stats (
            actor TEXT NOT NULL,
            task_type TEXT NOT NULL,
            completions INTEGER NOT NULL DEFAULT 0,
            rework INTEGER NOT NULL DEFAULT 0,
            failures INTEGER NOT NULL DEFAULT 0,
            updated_ts TEXT NOT NULL,
            PRIMARY KEY(actor, task_type)
        );

        CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts DESC);
        CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, id DESC);
        CREATE INDEX IF NOT EXISTS idx_events_actor ON events(actor, id DESC);
        CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind, id DESC);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_events_dedupe ON events(dedupe_key) WHERE dedupe_key IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_edges_from ON event_edges(from_event_id);
        CREATE INDEX IF NOT EXISTS idx_edges_to ON event_edges(to_event_id);

        CREATE TRIGGER IF NOT EXISTS trg_tasks_updated
        AFTER UPDATE ON tasks
        FOR EACH ROW
        BEGIN
            UPDATE tasks SET updated_ts = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE task_id = OLD.task_id;
        END;
        """
    )
    conn.commit()


def parse_json_or_default(raw: str, default):
    if raw is None:
        return default
    return json.loads(raw)


def cmd_init(args):
    conn = connect(args.db)
    init_schema(conn)
    print(f"OK init {args.db}")


def cmd_task_create(args):
    conn = connect(args.db)
    init_schema(conn)
    now = utc_now()
    conn.execute(
        """
        INSERT OR REPLACE INTO tasks(task_id, created_ts, updated_ts, title, owner, status, priority, acceptance, task_type, notes_json)
        VALUES(
            ?,
            COALESCE((SELECT created_ts FROM tasks WHERE task_id = ?), ?),
            ?, ?, ?, ?, ?, ?, ?,
            COALESCE((SELECT notes_json FROM tasks WHERE task_id = ?), '{}')
        )
        """,
        (
            args.task_id,
            args.task_id,
            now,
            now,
            args.title,
            args.owner,
            args.status,
            args.priority,
            args.acceptance,
            args.task_type,
            args.task_id,
        ),
    )
    conn.commit()
    print(f"OK task {args.task_id} {args.status}")


def cmd_task_set(args):
    conn = connect(args.db)
    init_schema(conn)
    fields, vals = [], []
    for k in ("status", "owner", "priority", "acceptance", "task_type"):
        v = getattr(args, k, None)
        if v:
            fields.append(f"{k} = ?")
            vals.append(v)
    if not fields:
        print("ERR provide at least one field", file=sys.stderr)
        sys.exit(2)
    vals.append(args.task_id)
    conn.execute(f"UPDATE tasks SET {', '.join(fields)} WHERE task_id = ?", vals)
    if conn.total_changes == 0:
        print(f"ERR task not found: {args.task_id}", file=sys.stderr)
        sys.exit(1)
    conn.commit()
    print(f"OK task {args.task_id}")


def _insert_event(conn, *, actor, kind, summary, task_id=None, status=None, perspective="executor", details=None, refs=None, parent_id=None, dedupe_key=None, source="agent", intent_hash=None, target_hash=None, stop_hash=None, confidence=None):
    cur = conn.execute(
        """
        INSERT INTO events(ts, actor, perspective, kind, task_id, status, summary, details_json, refs_json, parent_id, dedupe_key, source, intent_hash, target_hash, stop_hash, confidence)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            utc_now(), actor, perspective, kind, task_id, status, summary,
            json.dumps(details or {}, separators=(",", ":")),
            json.dumps(refs or [], separators=(",", ":")),
            parent_id, dedupe_key, source, intent_hash, target_hash, stop_hash, confidence,
        ),
    )
    return cur.lastrowid


def cmd_post(args):
    conn = connect(args.db)
    init_schema(conn)
    try:
        eid = _insert_event(
            conn,
            actor=args.actor,
            kind=args.kind,
            summary=args.summary,
            task_id=args.task_id,
            status=args.status,
            perspective=args.perspective,
            details=parse_json_or_default(args.details_json, {}),
            refs=parse_json_or_default(args.refs_json, []),
            parent_id=args.parent_id,
            dedupe_key=args.dedupe_key,
            source=args.source,
            intent_hash=args.intent_hash,
            target_hash=args.target_hash,
            stop_hash=args.stop_hash,
            confidence=args.confidence,
        )
        conn.commit()
        print(f"OK event {eid}")
    except sqlite3.IntegrityError as e:
        print(f"DUP {e}")


def cmd_preflight(args):
    conn = connect(args.db)
    init_schema(conn)
    intent_hash = h8(args.intent)
    target_hash = h8(args.target)
    stop_hash = h8(args.stop_condition)
    eid = _insert_event(
        conn,
        actor=args.actor,
        kind="preflight",
        summary=f"preflight {args.intent[:80]}",
        task_id=args.task_id,
        status="ready",
        perspective=args.perspective,
        details={"intent": args.intent, "target": args.target, "stop": args.stop_condition},
        intent_hash=intent_hash,
        target_hash=target_hash,
        stop_hash=stop_hash,
        confidence=args.confidence,
    )
    conn.commit()
    print(json.dumps({"event_id": eid, "intent_hash": intent_hash, "target_hash": target_hash, "stop_hash": stop_hash}))


def cmd_verify(args):
    conn = connect(args.db)
    init_schema(conn)
    row = conn.execute("SELECT * FROM events WHERE id = ?", (args.preflight_event_id,)).fetchone()
    if not row:
        print("ERR preflight event not found", file=sys.stderr)
        sys.exit(1)
    observed_intent = h8(args.intent)
    observed_target = h8(args.target)
    observed_stop = h8(args.stop_condition)
    drift = {
        "intent": observed_intent != (row["intent_hash"] or ""),
        "target": observed_target != (row["target_hash"] or ""),
        "stop": observed_stop != (row["stop_hash"] or ""),
    }
    drift_score = sum(1 for v in drift.values() if v)
    status = "match" if drift_score == 0 else "drift"
    eid = _insert_event(
        conn,
        actor=args.actor,
        kind="verify",
        summary=f"verify {status}",
        task_id=row["task_id"],
        status=status,
        perspective="reviewer",
        details={"drift": drift, "drift_score": drift_score, "preflight_event_id": args.preflight_event_id},
        parent_id=args.preflight_event_id,
    )
    if args.link and drift_score > 0:
        conn.execute(
            "INSERT OR IGNORE INTO event_edges(from_event_id, to_event_id, relation, created_ts) VALUES(?,?,?,?)",
            (args.preflight_event_id, eid, "drifted_to", utc_now()),
        )
    conn.commit()
    print(json.dumps({"event_id": eid, "status": status, "drift": drift, "drift_score": drift_score}))


def cmd_edge(args):
    conn = connect(args.db)
    init_schema(conn)
    conn.execute(
        "INSERT OR IGNORE INTO event_edges(from_event_id, to_event_id, relation, created_ts) VALUES(?,?,?,?)",
        (args.from_event_id, args.to_event_id, args.relation, utc_now()),
    )
    conn.commit()
    print("OK edge")


def cmd_trace(args):
    conn = connect(args.db)
    init_schema(conn)
    rows = conn.execute(
        """
        SELECT e.edge_id,e.from_event_id,e.to_event_id,e.relation,e.created_ts,
               a.actor AS from_actor,a.kind AS from_kind,a.summary AS from_summary,
               b.actor AS to_actor,b.kind AS to_kind,b.summary AS to_summary
        FROM event_edges e
        JOIN events a ON a.id = e.from_event_id
        JOIN events b ON b.id = e.to_event_id
        WHERE (? IS NULL OR a.task_id = ? OR b.task_id = ?)
        ORDER BY e.edge_id DESC
        LIMIT ?
        """,
        (args.task_id, args.task_id, args.task_id, args.limit),
    ).fetchall()
    print(json.dumps([dict(r) for r in rows], indent=2))


def cmd_counterfactual(args):
    conn = connect(args.db)
    init_schema(conn)
    conn.execute(
        "INSERT INTO counterfactuals(task_id, actor, rejected_option, rejection_reason, expected_regret, created_ts) VALUES(?,?,?,?,?,?)",
        (args.task_id, args.actor, args.rejected_option, args.rejection_reason, args.expected_regret, utc_now()),
    )
    conn.commit()
    print("OK counterfactual")


def cmd_counterfactual_list(args):
    conn = connect(args.db)
    init_schema(conn)
    rows = conn.execute(
        "SELECT * FROM counterfactuals WHERE (? IS NULL OR task_id = ?) ORDER BY id DESC LIMIT ?",
        (args.task_id, args.task_id, args.limit),
    ).fetchall()
    print(json.dumps([dict(r) for r in rows], indent=2))


def cmd_stat(args):
    conn = connect(args.db)
    init_schema(conn)
    # outcome: completion|rework|failure
    col = {"completion": "completions", "rework": "rework", "failure": "failures"}[args.outcome]
    conn.execute(
        f"""
        INSERT INTO agent_stats(actor, task_type, completions, rework, failures, updated_ts)
        VALUES(?, ?, 0, 0, 0, ?)
        ON CONFLICT(actor, task_type) DO UPDATE SET updated_ts=excluded.updated_ts
        """,
        (args.actor, args.task_type, utc_now()),
    )
    conn.execute(
        f"UPDATE agent_stats SET {col} = {col} + 1, updated_ts = ? WHERE actor = ? AND task_type = ?",
        (utc_now(), args.actor, args.task_type),
    )
    conn.commit()
    print("OK stat")


def cmd_route(args):
    conn = connect(args.db)
    init_schema(conn)
    candidates = [c.strip() for c in args.candidates.split(",") if c.strip()]
    rows = conn.execute(
        "SELECT actor, completions, rework, failures FROM agent_stats WHERE task_type = ?",
        (args.task_type,),
    ).fetchall()
    stats = {r["actor"]: r for r in rows}

    scored = []
    for actor in candidates:
        r = stats.get(actor)
        if not r:
            regret = 0.5  # unknown prior
            completions = 0
        else:
            completions = r["completions"]
            denom = max(1, r["completions"] + r["rework"] + r["failures"])
            regret = (r["rework"] + r["failures"] * 1.5) / denom
        scored.append({"actor": actor, "regret": regret, "completions": completions})
    scored.sort(key=lambda x: (x["regret"], -x["completions"], x["actor"]))
    print(json.dumps({"task_type": args.task_type, "winner": scored[0], "ranking": scored}, indent=2))


def cmd_compile_view(args):
    conn = connect(args.db)
    init_schema(conn)
    task = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (args.task_id,)).fetchone()
    if not task:
        print("ERR task not found", file=sys.stderr)
        sys.exit(1)
    events = conn.execute(
        "SELECT id, ts, actor, kind, status, summary FROM events WHERE task_id = ? ORDER BY id DESC LIMIT 20",
        (args.task_id,),
    ).fetchall()

    if args.view == "planner":
        out = {
            "task_id": task["task_id"],
            "goal": task["title"],
            "status": task["status"],
            "owner": task["owner"],
            "next_action": "decide" if task["status"] in ("blocked", "queued") else "review evidence",
            "recent": [dict(r) for r in events[:5]],
        }
    elif args.view == "executor":
        out = {
            "task_id": task["task_id"],
            "do_now": task["title"],
            "acceptance": task["acceptance"],
            "status": task["status"],
            "recent_evidence": [dict(r) for r in events if r["kind"] in ("evidence", "progress")][:5],
        }
    else:  # reviewer
        out = {
            "task_id": task["task_id"],
            "verify": ["scope fit", "freshness", "evidence present", "status explicit"],
            "status": task["status"],
            "recent": [dict(r) for r in events[:8]],
        }
    print(json.dumps(out, indent=2))


def row_to_compact(r):
    return {
        "id": r["id"],
        "ts": r["ts"],
        "actor": r["actor"],
        "kind": r["kind"],
        "task_id": r["task_id"],
        "status": r["status"],
        "summary": r["summary"],
    }


def cmd_list(args):
    conn = connect(args.db)
    init_schema(conn)
    q = "SELECT * FROM events WHERE 1=1"
    vals = []
    if args.task_id:
        q += " AND task_id = ?"
        vals.append(args.task_id)
    if args.actor:
        q += " AND actor = ?"
        vals.append(args.actor)
    if args.kind:
        q += " AND kind = ?"
        vals.append(args.kind)
    if args.since_id:
        q += " AND id > ?"
        vals.append(args.since_id)
    q += " ORDER BY id DESC LIMIT ?"
    vals.append(args.limit)
    rows = conn.execute(q, vals).fetchall()
    print(json.dumps([row_to_compact(r) for r in rows], indent=2))


def cmd_tasks(args):
    conn = connect(args.db)
    init_schema(conn)
    rows = conn.execute(
        "SELECT task_id,title,owner,status,priority,task_type,updated_ts FROM tasks ORDER BY updated_ts DESC LIMIT ?",
        (args.limit,),
    ).fetchall()
    print(json.dumps([dict(r) for r in rows], indent=2))


def cmd_handoff(args):
    conn = connect(args.db)
    init_schema(conn)
    details = {"from": args.from_actor, "to": args.to_actor}
    eid = _insert_event(
        conn,
        actor=args.from_actor,
        perspective="handoff",
        kind="handoff",
        task_id=args.task_id,
        status="handoff",
        summary=args.summary,
        details=details,
        dedupe_key=args.dedupe_key,
    )
    conn.commit()
    print(f"OK handoff {eid}")


def build_parser():
    p = argparse.ArgumentParser(description="Orchestrator SQL-WAL message board")
    p.add_argument("--db", default=DEFAULT_DB)
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init")

    tc = sub.add_parser("task-create")
    tc.add_argument("--task-id", required=True)
    tc.add_argument("--title", required=True)
    tc.add_argument("--owner", default="")
    tc.add_argument("--status", default="queued")
    tc.add_argument("--priority", default="normal")
    tc.add_argument("--acceptance", default="")
    tc.add_argument("--task-type", default="general")

    ts = sub.add_parser("task-set")
    ts.add_argument("--task-id", required=True)
    ts.add_argument("--status")
    ts.add_argument("--owner")
    ts.add_argument("--priority")
    ts.add_argument("--acceptance")
    ts.add_argument("--task-type")

    post = sub.add_parser("post")
    post.add_argument("--actor", required=True)
    post.add_argument("--kind", required=True)
    post.add_argument("--summary", required=True)
    post.add_argument("--task-id")
    post.add_argument("--status")
    post.add_argument("--perspective", default="executor")
    post.add_argument("--details-json")
    post.add_argument("--refs-json")
    post.add_argument("--parent-id", type=int)
    post.add_argument("--dedupe-key")
    post.add_argument("--source", default="agent")
    post.add_argument("--intent-hash")
    post.add_argument("--target-hash")
    post.add_argument("--stop-hash")
    post.add_argument("--confidence", type=float)

    pf = sub.add_parser("preflight")
    pf.add_argument("--actor", required=True)
    pf.add_argument("--task-id", required=True)
    pf.add_argument("--intent", required=True)
    pf.add_argument("--target", required=True)
    pf.add_argument("--stop-condition", required=True)
    pf.add_argument("--perspective", default="planner")
    pf.add_argument("--confidence", type=float, default=1.0)

    vf = sub.add_parser("verify")
    vf.add_argument("--actor", required=True)
    vf.add_argument("--preflight-event-id", required=True, type=int)
    vf.add_argument("--intent", required=True)
    vf.add_argument("--target", required=True)
    vf.add_argument("--stop-condition", required=True)
    vf.add_argument("--link", action="store_true")

    ed = sub.add_parser("edge")
    ed.add_argument("--from-event-id", required=True, type=int)
    ed.add_argument("--to-event-id", required=True, type=int)
    ed.add_argument("--relation", required=True)

    tr = sub.add_parser("trace")
    tr.add_argument("--task-id")
    tr.add_argument("--limit", type=int, default=50)

    cf = sub.add_parser("counterfactual")
    cf.add_argument("--task-id", required=True)
    cf.add_argument("--actor", required=True)
    cf.add_argument("--rejected-option", required=True)
    cf.add_argument("--rejection-reason", required=True)
    cf.add_argument("--expected-regret", type=float, default=0.0)

    cfl = sub.add_parser("counterfactual-list")
    cfl.add_argument("--task-id")
    cfl.add_argument("--limit", type=int, default=30)

    st = sub.add_parser("stat")
    st.add_argument("--actor", required=True)
    st.add_argument("--task-type", required=True)
    st.add_argument("--outcome", required=True, choices=["completion", "rework", "failure"])

    rt = sub.add_parser("route")
    rt.add_argument("--task-type", required=True)
    rt.add_argument("--candidates", required=True, help="comma-separated actors")

    cv = sub.add_parser("compile-view")
    cv.add_argument("--task-id", required=True)
    cv.add_argument("--view", required=True, choices=["planner", "executor", "reviewer"])

    ls = sub.add_parser("list")
    ls.add_argument("--limit", type=int, default=30)
    ls.add_argument("--task-id")
    ls.add_argument("--actor")
    ls.add_argument("--kind")
    ls.add_argument("--since-id", type=int)

    tlist = sub.add_parser("tasks")
    tlist.add_argument("--limit", type=int, default=30)

    ho = sub.add_parser("handoff")
    ho.add_argument("--from", dest="from_actor", required=True)
    ho.add_argument("--to", dest="to_actor", required=True)
    ho.add_argument("--task-id", required=True)
    ho.add_argument("--summary", required=True)
    ho.add_argument("--dedupe-key")

    return p


def main():
    args = build_parser().parse_args()
    cmd_map = {
        "init": cmd_init,
        "task-create": cmd_task_create,
        "task-set": cmd_task_set,
        "post": cmd_post,
        "preflight": cmd_preflight,
        "verify": cmd_verify,
        "edge": cmd_edge,
        "trace": cmd_trace,
        "counterfactual": cmd_counterfactual,
        "counterfactual-list": cmd_counterfactual_list,
        "stat": cmd_stat,
        "route": cmd_route,
        "compile-view": cmd_compile_view,
        "list": cmd_list,
        "tasks": cmd_tasks,
        "handoff": cmd_handoff,
    }
    cmd_map[args.cmd](args)


if __name__ == "__main__":
    main()
