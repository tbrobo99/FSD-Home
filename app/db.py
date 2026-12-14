"""SQLite persistence: scheduled tasks, conversation history, audit log.

Design rule: scheduled tasks must be durable. A restart, a power cut, or an
expired token must never silently lose a pending job.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import build

ROOT = Path(__file__).resolve().parent.parent
# A hosted copy keeps its data on a mounted volume, not inside the source tree.
DATA_DIR = Path(os.environ.get("DATA_DIR") or (ROOT / "data"))
DB_PATH = DATA_DIR / "app.db"

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id           TEXT PRIMARY KEY,
    device_id    TEXT,
    device_name  TEXT,
    actions      TEXT NOT NULL,
    rule         TEXT NOT NULL,
    next_run_at  TEXT,
    enabled      INTEGER DEFAULT 1,
    created_at   TEXT,
    last_run_at  TEXT,
    last_result  TEXT,
    repeat_label TEXT,
    source_text  TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    role       TEXT,
    content    TEXT,
    payload    TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    level      TEXT,
    event      TEXT,
    detail     TEXT,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_next ON jobs(enabled, next_run_at);

-- FR-6: append-only audit trail. The two triggers make UPDATE and DELETE
-- fail at the database level, so no application code can rewrite history.
CREATE TABLE IF NOT EXISTS audit_log (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    ts               TEXT NOT NULL,
    event_type       TEXT NOT NULL,
    risk_kind        TEXT,
    risk_score       REAL,
    action_kind      TEXT,
    tier             TEXT,
    approval_id      TEXT,
    approval_status  TEXT,
    execution_status TEXT,
    decision_source  TEXT,
    channel          TEXT,
    device_id        TEXT,
    detail           TEXT
);
CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);

-- FR-8: monthly energy budget. One row per billing period; accrual is a
-- time-weighted integral of whole-house watts, so a restart cannot lose it.
CREATE TABLE IF NOT EXISTS energy_state (
    period_key       TEXT PRIMARY KEY,
    used_kwh         REAL NOT NULL DEFAULT 0,
    budget_kwh       REAL NOT NULL,
    strict_mode      INTEGER NOT NULL DEFAULT 1,
    last_accrual_ts  TEXT,
    updated_at       TEXT
);

-- FR-8: decision provenance. audit_log records that a decision happened;
-- this table records *what the model actually saw and said*, so a claim of
-- "LLM decided" can be checked against the real prompt and output.
CREATE TABLE IF NOT EXISTS energy_decisions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              TEXT NOT NULL,
    device_id       TEXT,
    decision        TEXT NOT NULL,
    source          TEXT NOT NULL,
    reason          TEXT,
    prompt          TEXT,
    model_input     TEXT,
    model_output    TEXT,
    estimated_kwh   REAL,
    remaining_kwh   REAL,
    channel         TEXT
);
CREATE INDEX IF NOT EXISTS idx_energy_decisions_ts ON energy_decisions(ts);

-- FR-8: a decision record is evidence. Like audit_log, it must survive an
-- application bug or a mistaken cleanup — no UPDATE, no DELETE, ever.
-- Household energy settings that outlive a billing month (the max kW cap).
CREATE TABLE IF NOT EXISTS energy_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT,
    updated_at TEXT
);

-- Extreme saving: energy used per day, for the daily share of the budget.
CREATE TABLE IF NOT EXISTS energy_daily (
    day        TEXT PRIMARY KEY,
    used_kwh   REAL NOT NULL DEFAULT 0
);

CREATE TRIGGER IF NOT EXISTS energy_decisions_no_update BEFORE UPDATE ON energy_decisions
BEGIN SELECT RAISE(ABORT, 'energy_decisions is append-only'); END;
CREATE TRIGGER IF NOT EXISTS energy_decisions_no_delete BEFORE DELETE ON energy_decisions
BEGIN SELECT RAISE(ABORT, 'energy_decisions is append-only'); END;
"""


@contextmanager
def conn():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA journal_mode=WAL")
        yield c
        c.commit()
    finally:
        c.close()


def _migrate(c: sqlite3.Connection) -> None:
    """Bring an older on-disk DB up to the current FR-8 schema.

    Before the monthly-budget rework, `energy_state` used a `period` column
    and an `id` primary key, with no `last_accrual_ts`. `CREATE TABLE IF NOT
    EXISTS` cannot change a table that is already there, so the first budget
    read on such a database failed with "no such column: period_key". Copy
    the rows into the current shape instead of dropping the user's history.
    Safe to call repeatedly: a current table is left untouched.
    """
    cols = {r[1] for r in c.execute("PRAGMA table_info(energy_state)")}
    if not cols or ("period_key" in cols and "last_accrual_ts" in cols):
        return
    if "period" not in cols:
        # Unrecognised shape: do not guess at a conversion. Let the real
        # error surface rather than silently discarding someone's data.
        return
    last = "last_accrual_ts" if "last_accrual_ts" in cols else "NULL"
    c.execute("ALTER TABLE energy_state RENAME TO energy_state_old")
    c.execute("""CREATE TABLE energy_state (
        period_key       TEXT PRIMARY KEY,
        used_kwh         REAL NOT NULL DEFAULT 0,
        budget_kwh       REAL NOT NULL,
        strict_mode      INTEGER NOT NULL DEFAULT 1,
        last_accrual_ts  TEXT,
        updated_at       TEXT
    )""")
    c.execute(f"""INSERT OR REPLACE INTO energy_state
        (period_key, used_kwh, budget_kwh, strict_mode, last_accrual_ts, updated_at)
        SELECT period, COALESCE(used_kwh, 0), COALESCE(budget_kwh, 100),
               COALESCE(strict_mode, 1), {last}, updated_at
        FROM energy_state_old""")
    c.execute("DROP TABLE energy_state_old")


def init() -> None:
    with _lock, conn() as c:
        c.executescript(SCHEMA)
        _migrate(c)


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------- jobs ----------------

def add_job(device_id: str, device_name: str, actions: list[dict],
            rule: dict, next_run_at: str, repeat_label: str = "",
            source_text: str = "") -> str:
    job_id = uuid.uuid4().hex[:10]
    with _lock, conn() as c:
        c.execute(
            "INSERT INTO jobs (id, device_id, device_name, actions, rule, next_run_at,"
            " enabled, created_at, repeat_label, source_text)"
            " VALUES (?,?,?,?,?,?,1,?,?,?)",
            (job_id, device_id, device_name, json.dumps(actions, ensure_ascii=False),
             json.dumps(rule, ensure_ascii=False), next_run_at, now_iso(),
             repeat_label, source_text),
        )
    return job_id


def list_jobs(only_enabled: bool = False) -> list[dict]:
    sql = "SELECT * FROM jobs"
    if only_enabled:
        sql += " WHERE enabled=1"
    sql += " ORDER BY enabled DESC, next_run_at ASC"
    with _lock, conn() as c:
        rows = c.execute(sql).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["actions"] = json.loads(d["actions"])
        d["rule"] = json.loads(d["rule"])
        out.append(d)
    return out


def get_job(job_id: str) -> dict | None:
    with _lock, conn() as c:
        r = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["actions"] = json.loads(d["actions"])
    d["rule"] = json.loads(d["rule"])
    return d


def due_jobs(now_iso_str: str) -> list[dict]:
    with _lock, conn() as c:
        rows = c.execute(
            "SELECT * FROM jobs WHERE enabled=1 AND next_run_at IS NOT NULL"
            " AND next_run_at <= ? ORDER BY next_run_at ASC",
            (now_iso_str,),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["actions"] = json.loads(d["actions"])
        d["rule"] = json.loads(d["rule"])
        out.append(d)
    return out


def update_job_after_run(job_id: str, next_run_at: str | None,
                         result: str, disable: bool = False) -> None:
    with _lock, conn() as c:
        c.execute(
            "UPDATE jobs SET last_run_at=?, last_result=?, next_run_at=?, enabled=?"
            " WHERE id=?",
            (now_iso(), result, next_run_at, 0 if disable else 1, job_id),
        )


def defer_job(job_id: str, next_run_at: str, result: str, rule: dict) -> None:
    """Move a due job to a later time and keep it enabled (max kW re-check)."""
    with _lock, conn() as c:
        c.execute(
            "UPDATE jobs SET last_run_at=?, last_result=?, next_run_at=?, rule=?, enabled=1"
            " WHERE id=?",
            (now_iso(), result, next_run_at, json.dumps(rule, ensure_ascii=False), job_id),
        )


def move_job(job_id: str, old: str, new: str) -> bool:
    """Change a waiting job's time, only if it is still booked for `old`."""
    with _lock, conn() as c:
        cur = c.execute("UPDATE jobs SET next_run_at=? WHERE id=? AND next_run_at=? AND enabled=1",
                        (new, job_id, old))
        return cur.rowcount > 0


def delete_job(job_id: str) -> bool:
    with _lock, conn() as c:
        cur = c.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        return cur.rowcount > 0


def clear_jobs() -> int:
    with _lock, conn() as c:
        cur = c.execute("DELETE FROM jobs")
        return cur.rowcount


# ---------------- messages ----------------

def add_message(role: str, content: str, payload: dict | None = None) -> None:
    payload = dict(payload or {})
    # Which build wrote this row. A reply is a snapshot of the code that ran,
    # and the message outlives it: three times today an old row was read as the
    # answer to a new question, because nothing in the interface could say it
    # had been written by a build that no longer runs. The stamp travels with
    # the payload rather than the content, so it is data about the message.
    payload["build"] = build.STAMP
    with _lock, conn() as c:
        c.execute(
            "INSERT INTO messages (role, content, payload, created_at) VALUES (?,?,?,?)",
            (role, content, json.dumps(payload, ensure_ascii=False), now_iso()),
        )


def recent_messages(limit: int = 60) -> list[dict]:
    with _lock, conn() as c:
        rows = c.execute(
            "SELECT * FROM messages ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    out = []
    for r in reversed(rows):
        d = dict(r)
        d["payload"] = json.loads(d["payload"] or "{}")
        out.append(d)
    return out


def clear_messages() -> None:
    with _lock, conn() as c:
        c.execute("DELETE FROM messages")


# ---------------- logs ----------------

def log(event: str, detail: str = "", level: str = "info") -> None:
    with _lock, conn() as c:
        c.execute(
            "INSERT INTO logs (level, event, detail, created_at) VALUES (?,?,?,?)",
            (level, event, detail, now_iso()),
        )


def recent_logs(limit: int = 50) -> list[dict]:
    with _lock, conn() as c:
        rows = c.execute(
            "SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------- audit trail (FR-6) ----------------

_AUDIT_FIELDS = ("risk_kind", "risk_score", "action_kind", "tier",
                 "approval_id", "approval_status", "execution_status",
                 "decision_source", "channel", "device_id", "detail")


def audit_write(event_type: str, **fields) -> int:
    """Append one row. Deliberately raises on failure: a caller that must be
    write-before-act needs to know the intent was not recorded."""
    cols = ", ".join(_AUDIT_FIELDS)
    marks = ", ".join("?" for _ in _AUDIT_FIELDS)
    sql = (f"INSERT INTO audit_log (ts, event_type, {cols}) "
           f"VALUES (?, ?, {marks})")
    # Timezone-aware ISO 8601, as the specification asks for.
    ts = datetime.now().astimezone().isoformat(timespec="milliseconds")
    values = [ts, event_type] + [fields.get(k) for k in _AUDIT_FIELDS]
    with _lock, conn() as c:
        cur = c.execute(sql, values)
        return int(cur.lastrowid)


def recent_audit(limit: int = 100, event_type: str | None = None) -> list[dict]:
    sql = "SELECT * FROM audit_log"
    args: list = []
    if event_type:
        sql += " WHERE event_type=?"
        args.append(event_type)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    with _lock, conn() as c:
        rows = c.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def audit_since(since_iso: str) -> list[dict]:
    """Audit rows at or after a timestamp, oldest first (for the savings report)."""
    with _lock, conn() as c:
        rows = c.execute("SELECT * FROM audit_log WHERE ts >= ? ORDER BY id ASC", (since_iso,)).fetchall()
    return [dict(r) for r in rows]
