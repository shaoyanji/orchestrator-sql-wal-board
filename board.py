#!/usr/bin/env python3
import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

DEFAULT_DB = os.path.expanduser("/home/claw/.openclaw/workspace/orchestrator/board.db")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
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
            FOREIGN KEY(task_id) REFERENCES tasks(task_id)
        );

        CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts DESC);
        CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, id DESC);
        CREATE INDEX IF NOT EXISTS idx_events_actor ON events(actor, id DESC);
        CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind, id DESC);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_events_dedupe ON events(dedupe_key) WHERE dedupe_key IS NOT NULL;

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
        INSERT OR REPLACE INTO tasks(task_id, created_ts, updated_ts, title, owner, status, priority, acceptance, notes_json)
        VALUES(
            ?,
            COALESCE((SELECT created_ts FROM tasks WHERE task_id = ?), ?),
            ?, ?, ?, ?, ?, ?,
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
            args.task_id,
        ),
    )
    conn.commit()
    print(f"OK task {args.task_id} {args.status}")


def cmd_task_set(args):
    conn = connect(args.db)
    init_schema(conn)
    fields = []
    vals = []
    if args.status:
        fields.append("status = ?")
        vals.append(args.status)
    if args.owner:
        fields.append("owner = ?")
        vals.append(args.owner)
    if not fields:
        print("ERR provide --status and/or --owner", file=sys.stderr)
        sys.exit(2)
    vals.append(args.task_id)
    conn.execute(f"UPDATE tasks SET {', '.join(fields)} WHERE task_id = ?", vals)
    if conn.total_changes == 0:
        print(f"ERR task not found: {args.task_id}", file=sys.stderr)
        sys.exit(1)
    conn.commit()
    print(f"OK task {args.task_id}")


def cmd_post(args):
    conn = connect(args.db)
    init_schema(conn)
    details = json.dumps(parse_json_or_default(args.details_json, {}), separators=(",", ":"))
    refs = json.dumps(parse_json_or_default(args.refs_json, []), separators=(",", ":"))
    try:
        cur = conn.execute(
            """
            INSERT INTO events(ts, actor, perspective, kind, task_id, status, summary, details_json, refs_json, parent_id, dedupe_key, source)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                utc_now(),
                args.actor,
                args.perspective,
                args.kind,
                args.task_id,
                args.status,
                args.summary,
                details,
                refs,
                args.parent_id,
                args.dedupe_key,
                args.source,
            ),
        )
        conn.commit()
        print(f"OK event {cur.lastrowid}")
    except sqlite3.IntegrityError as e:
        print(f"DUP {e}")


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
    out = [row_to_compact(r) for r in rows]
    print(json.dumps(out, indent=2))


def cmd_tasks(args):
    conn = connect(args.db)
    init_schema(conn)
    rows = conn.execute(
        "SELECT task_id,title,owner,status,priority,updated_ts FROM tasks ORDER BY updated_ts DESC LIMIT ?",
        (args.limit,),
    ).fetchall()
    print(json.dumps([dict(r) for r in rows], indent=2))


def cmd_handoff(args):
    conn = connect(args.db)
    init_schema(conn)
    details = json.dumps({"from": args.from_actor, "to": args.to_actor}, separators=(",", ":"))
    cur = conn.execute(
        """
        INSERT INTO events(ts, actor, perspective, kind, task_id, status, summary, details_json, refs_json, parent_id, dedupe_key, source)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            utc_now(),
            args.from_actor,
            "handoff",
            "handoff",
            args.task_id,
            "handoff",
            args.summary,
            details,
            "[]",
            None,
            args.dedupe_key,
            "agent",
        ),
    )
    conn.commit()
    print(f"OK handoff {cur.lastrowid}")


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

    ts = sub.add_parser("task-set")
    ts.add_argument("--task-id", required=True)
    ts.add_argument("--status")
    ts.add_argument("--owner")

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
    parser = build_parser()
    args = parser.parse_args()

    if args.cmd == "init":
        cmd_init(args)
    elif args.cmd == "task-create":
        cmd_task_create(args)
    elif args.cmd == "task-set":
        cmd_task_set(args)
    elif args.cmd == "post":
        cmd_post(args)
    elif args.cmd == "list":
        cmd_list(args)
    elif args.cmd == "tasks":
        cmd_tasks(args)
    elif args.cmd == "handoff":
        cmd_handoff(args)


if __name__ == "__main__":
    main()
