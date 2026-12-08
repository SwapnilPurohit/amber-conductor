"""SQLite (WAL mode) durable persistence layer for Amber Conductor."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from schemas import JobState, PendingAction

DEFAULT_DB_PATH = Path(os.getenv("AMBER_DB_PATH", "amber_state.db"))

_NON_TERMINAL_STATUSES = ("FAILED", "ERROR", "PENDING", "RETRY")


def _utc_now() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


def _to_json(value: Any) -> str:
    """Serialize arbitrary JSON-compatible or Pydantic values cleanly."""
    if hasattr(value, "model_dump"):
        value = value.model_dump()
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def get_connection(db_path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a SQLite connection configured with WAL mode and crash-safe pragmas."""
    path = Path(db_path)
    if path.parent and str(path.parent) != ".":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


@contextmanager
def _transaction(db_path: str | Path = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    """Context manager guaranteeing atomic commit/rollback and connection cleanup."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | Path = DEFAULT_DB_PATH) -> Path:
    """Initialize all Amber Conductor persistence tables in WAL mode."""
    path = Path(db_path)
    with _transaction(path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                goal TEXT NOT NULL,
                status TEXT NOT NULL,
                plan_json TEXT NOT NULL,
                current_step INTEGER NOT NULL DEFAULT 0,
                state_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS action_ledger (
                idempotency_key TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                step_name TEXT NOT NULL,
                agent_name TEXT NOT NULL,
                input_json TEXT NOT NULL,
                output_json TEXT NOT NULL,
                status TEXT NOT NULL,
                latency_ms INTEGER NOT NULL DEFAULT 0,
                cost_usd REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_action_ledger_job
                ON action_ledger (job_id, created_at);

            CREATE TABLE IF NOT EXISTS approvals (
                action_id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                action_type TEXT NOT NULL,
                target TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL,
                decided_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_approvals_job_status
                ON approvals (job_id, status);

            CREATE UNIQUE INDEX IF NOT EXISTS idx_approvals_idempotency
                ON approvals (idempotency_key);

            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                simulated_day INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                processed INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_events_job_day
                ON events (job_id, simulated_day, processed);
            """
        )
    return path


# ---------------------------------------------------------------------------
# Jobs persistence
# ---------------------------------------------------------------------------


def save_job(state: JobState, db_path: str | Path = DEFAULT_DB_PATH) -> None:
    """Upsert a JobState snapshot into the jobs table."""
    init_db(db_path)
    now = _utc_now()
    with _transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO jobs (
                job_id, goal, status, plan_json, current_step, state_json, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                goal = excluded.goal,
                status = excluded.status,
                plan_json = excluded.plan_json,
                current_step = excluded.current_step,
                state_json = excluded.state_json,
                updated_at = excluded.updated_at;
            """,
            (
                state.job_id,
                state.goal,
                state.status,
                _to_json(state.plan),
                state.current_step,
                state.model_dump_json(),
                now,
            ),
        )


def load_job(job_id: str, db_path: str | Path = DEFAULT_DB_PATH) -> JobState | None:
    """Load a JobState snapshot by job_id, or None if not found."""
    init_db(db_path)
    with _transaction(db_path) as conn:
        row = conn.execute(
            "SELECT state_json FROM jobs WHERE job_id = ?;",
            (job_id,),
        ).fetchone()
    if row is None:
        return None
    return JobState.model_validate_json(row["state_json"])


def list_jobs(db_path: str | Path = DEFAULT_DB_PATH) -> list[JobState]:
    """Return all saved jobs ordered by most recently updated first."""
    init_db(db_path)
    with _transaction(db_path) as conn:
        rows = conn.execute(
            "SELECT state_json FROM jobs ORDER BY updated_at DESC;"
        ).fetchall()
    return [JobState.model_validate_json(row["state_json"]) for row in rows]


# ---------------------------------------------------------------------------
# Idempotent Action Ledger
# ---------------------------------------------------------------------------


def has_executed(idempotency_key: str, db_path: str | Path = DEFAULT_DB_PATH) -> bool:
    """Return True if idempotency_key already has a completed execution record."""
    init_db(db_path)
    placeholders = ",".join("?" for _ in _NON_TERMINAL_STATUSES)
    with _transaction(db_path) as conn:
        row = conn.execute(
            f"""
            SELECT 1 FROM action_ledger
            WHERE idempotency_key = ?
              AND UPPER(status) NOT IN ({placeholders});
            """,
            (idempotency_key, *_NON_TERMINAL_STATUSES),
        ).fetchone()
    return row is not None


def get_action(
    idempotency_key: str, db_path: str | Path = DEFAULT_DB_PATH
) -> dict[str, Any] | None:
    """Retrieve a recorded action ledger entry by idempotency_key."""
    init_db(db_path)
    with _transaction(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM action_ledger WHERE idempotency_key = ?;",
            (idempotency_key,),
        ).fetchone()
    if row is None:
        return None
    return _row_to_action_dict(row)


def list_actions(
    job_id: str, db_path: str | Path = DEFAULT_DB_PATH
) -> list[dict[str, Any]]:
    """Return all recorded action ledger entries for a job in execution order."""
    init_db(db_path)
    with _transaction(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM action_ledger WHERE job_id = ? ORDER BY created_at ASC;",
            (job_id,),
        ).fetchall()
    return [_row_to_action_dict(r) for r in rows]


def record_action(
    idempotency_key: str,
    job_id: str,
    step_name: str,
    agent_name: str,
    input_data: Any = None,
    output_data: Any = None,
    status: str = "COMPLETED",
    latency_ms: int = 0,
    cost_usd: float = 0.0,
    *,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> bool:
    """Atomically record an action execution in the ledger.

    Returns True if newly recorded or upgraded from a non-terminal status
    (e.g. FAILED/ERROR after crash/timeout recovery), or False if a completed
    record with the same idempotency_key already existed (preventing duplicates).
    """
    init_db(db_path)
    now = _utc_now()
    input_json = input_data if isinstance(input_data, str) else _to_json(input_data)
    output_json = output_data if isinstance(output_data, str) else _to_json(output_data)
    placeholders = ",".join("?" for _ in _NON_TERMINAL_STATUSES)

    with _transaction(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        existing = conn.execute(
            "SELECT status FROM action_ledger WHERE idempotency_key = ?;",
            (idempotency_key,),
        ).fetchone()
        if existing is not None and existing["status"].upper() not in _NON_TERMINAL_STATUSES:
            return False

        conn.execute(
            f"""
            INSERT INTO action_ledger (
                idempotency_key, job_id, step_name, agent_name,
                input_json, output_json, status, latency_ms, cost_usd, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(idempotency_key) DO UPDATE SET
                job_id = excluded.job_id,
                step_name = excluded.step_name,
                agent_name = excluded.agent_name,
                input_json = excluded.input_json,
                output_json = excluded.output_json,
                status = excluded.status,
                latency_ms = excluded.latency_ms,
                cost_usd = excluded.cost_usd,
                created_at = excluded.created_at
            WHERE UPPER(action_ledger.status) IN ({placeholders});
            """,
            (
                idempotency_key,
                job_id,
                step_name,
                agent_name,
                input_json,
                output_json,
                status,
                int(latency_ms),
                float(cost_usd),
                now,
                *_NON_TERMINAL_STATUSES,
            ),
        )
    return True


def _row_to_action_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "idempotency_key": row["idempotency_key"],
        "job_id": row["job_id"],
        "step_name": row["step_name"],
        "agent_name": row["agent_name"],
        "input": json.loads(row["input_json"]),
        "output": json.loads(row["output_json"]),
        "status": row["status"],
        "latency_ms": row["latency_ms"],
        "cost_usd": row["cost_usd"],
        "created_at": row["created_at"],
    }


# ---------------------------------------------------------------------------
# Human-in-the-Loop Approvals
# ---------------------------------------------------------------------------


def request_approval(
    job_id: str,
    action_id: str | None = None,
    idempotency_key: str | None = None,
    action_type: str | None = None,
    target: str | None = None,
    payload: dict[str, Any] | None = None,
    reason: str | None = None,
    *,
    action: PendingAction | None = None,
    status: str = "PENDING",
    db_path: str | Path = DEFAULT_DB_PATH,
) -> PendingAction:
    """Persist a pending approval request idempotently (no reset if already decided)."""
    init_db(db_path)
    if action is not None:
        resolved_action = action
    else:
        if not all([action_id, idempotency_key, action_type, target, reason is not None]):
            raise ValueError(
                "Must pass either `action=PendingAction(...)` or all approval fields."
            )
        resolved_action = PendingAction(
            action_id=action_id,  # type: ignore[arg-type]
            idempotency_key=idempotency_key,  # type: ignore[arg-type]
            action_type=action_type,  # type: ignore[arg-type]
            target=target,  # type: ignore[arg-type]
            payload=payload or {},
            reason=reason,  # type: ignore[arg-type]
            status=status,
        )

    with _transaction(db_path) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO approvals (
                action_id, job_id, idempotency_key, action_type,
                target, payload_json, reason, status, decided_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL);
            """,
            (
                resolved_action.action_id,
                job_id,
                resolved_action.idempotency_key,
                resolved_action.action_type,
                resolved_action.target,
                _to_json(resolved_action.payload),
                resolved_action.reason,
                resolved_action.status,
            ),
        )
        row = conn.execute(
            """
            SELECT * FROM approvals
            WHERE action_id = ? OR idempotency_key = ?;
            """,
            (resolved_action.action_id, resolved_action.idempotency_key),
        ).fetchone()

    assert row is not None
    return _row_to_pending_action(row)


def resolve_approval(
    action_id: str,
    approved: bool,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> PendingAction | None:
    """Mark a pending approval as APPROVED or REJECTED and return the updated record."""
    init_db(db_path)
    new_status = "APPROVED" if approved else "REJECTED"
    decided_at = _utc_now()
    with _transaction(db_path) as conn:
        conn.execute(
            """
            UPDATE approvals
            SET status = ?, decided_at = ?
            WHERE action_id = ?;
            """,
            (new_status, decided_at, action_id),
        )
        row = conn.execute(
            "SELECT * FROM approvals WHERE action_id = ?;",
            (action_id,),
        ).fetchone()
    if row is None:
        return None
    return _row_to_pending_action(row)


def get_pending_approvals(
    job_id: str, db_path: str | Path = DEFAULT_DB_PATH
) -> list[PendingAction]:
    """Return all PENDING approvals for a given job_id."""
    init_db(db_path)
    with _transaction(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM approvals
            WHERE job_id = ? AND status = 'PENDING'
            ORDER BY rowid ASC;
            """,
            (job_id,),
        ).fetchall()
    return [_row_to_pending_action(row) for row in rows]


def list_approvals(
    job_id: str, db_path: str | Path = DEFAULT_DB_PATH
) -> list[dict[str, Any]]:
    """Return all approvals (pending and decided) for a job with timestamps."""
    init_db(db_path)
    with _transaction(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM approvals WHERE job_id = ? ORDER BY rowid ASC;",
            (job_id,),
        ).fetchall()
    return [
        {
            "action_id": row["action_id"],
            "job_id": row["job_id"],
            "idempotency_key": row["idempotency_key"],
            "action_type": row["action_type"],
            "target": row["target"],
            "payload": json.loads(row["payload_json"]),
            "reason": row["reason"],
            "status": row["status"],
            "decided_at": row["decided_at"],
        }
        for row in rows
    ]


def _row_to_pending_action(row: sqlite3.Row) -> PendingAction:
    return PendingAction(
        action_id=row["action_id"],
        idempotency_key=row["idempotency_key"],
        action_type=row["action_type"],
        target=row["target"],
        payload=json.loads(row["payload_json"]),
        reason=row["reason"],
        status=row["status"],
    )


# ---------------------------------------------------------------------------
# Multi-Day Event Replay Stream
# ---------------------------------------------------------------------------


def record_event(
    event_id: str,
    job_id: str,
    simulated_day: int,
    event_type: str,
    payload: dict[str, Any] | None = None,
    processed: bool = False,
    *,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> bool:
    """Persist a simulated multi-day event idempotently (returns True if inserted)."""
    init_db(db_path)
    now = _utc_now()
    with _transaction(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO events (
                event_id, job_id, simulated_day, event_type,
                payload_json, processed, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (
                event_id,
                job_id,
                int(simulated_day),
                event_type,
                _to_json(payload or {}),
                1 if processed else 0,
                now,
            ),
        )
    return cursor.rowcount > 0


def get_unprocessed_events(
    job_id: str,
    up_to_day: int | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """Return unprocessed events for job_id ordered by simulated_day."""
    init_db(db_path)
    with _transaction(db_path) as conn:
        if up_to_day is None:
            rows = conn.execute(
                """
                SELECT * FROM events
                WHERE job_id = ? AND processed = 0
                ORDER BY simulated_day ASC, rowid ASC;
                """,
                (job_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM events
                WHERE job_id = ? AND processed = 0 AND simulated_day <= ?
                ORDER BY simulated_day ASC, rowid ASC;
                """,
                (job_id, int(up_to_day)),
            ).fetchall()
    return [_row_to_event_dict(row) for row in rows]


def get_events(
    job_id: str, db_path: str | Path = DEFAULT_DB_PATH
) -> list[dict[str, Any]]:
    """Return all events for job_id ordered by simulated_day."""
    init_db(db_path)
    with _transaction(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM events
            WHERE job_id = ?
            ORDER BY simulated_day ASC, rowid ASC;
            """,
            (job_id,),
        ).fetchall()
    return [_row_to_event_dict(row) for row in rows]


def mark_event_processed(
    event_id: str, db_path: str | Path = DEFAULT_DB_PATH
) -> None:
    """Mark an event as processed so replay will not re-apply it."""
    init_db(db_path)
    with _transaction(db_path) as conn:
        conn.execute(
            "UPDATE events SET processed = 1 WHERE event_id = ?;",
            (event_id,),
        )


def _row_to_event_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "event_id": row["event_id"],
        "job_id": row["job_id"],
        "simulated_day": row["simulated_day"],
        "event_type": row["event_type"],
        "payload": json.loads(row["payload_json"]),
        "processed": bool(row["processed"]),
        "created_at": row["created_at"],
    }
