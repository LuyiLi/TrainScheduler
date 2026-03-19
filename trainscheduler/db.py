from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from trainscheduler.models import Job
from trainscheduler.utils import ensure_app_dirs, run_dir_for_job, shell_join, utc_now, write_json


def connect_db() -> sqlite3.Connection:
    ensure_app_dirs()
    conn = sqlite3.connect(Path.home() / ".train-scheduler" / "jobs.db")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status TEXT NOT NULL,
    command_json TEXT NOT NULL,
    command_text TEXT NOT NULL,
    cwd TEXT NOT NULL,
    env_json TEXT NOT NULL,
    submit_time TEXT NOT NULL,
    start_time TEXT,
    end_time TEXT,
    pid INTEGER,
    exit_code INTEGER,
    run_dir TEXT NOT NULL,
    stdout_log TEXT NOT NULL,
    stderr_log TEXT,
    error_message TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    cancel_time TEXT
);
"""


def init_db() -> None:
    with connect_db() as conn:
        conn.executescript(SCHEMA)
        conn.commit()


def create_job(command: list[str], cwd: str, env: dict[str, str]) -> Job:
    command_json = json.dumps(command, ensure_ascii=False)
    command_text = shell_join(command)
    env_json = json.dumps(env, ensure_ascii=False)
    submitted_at = utc_now()

    with connect_db() as conn:
        cursor = conn.execute(
            """
            INSERT INTO jobs (
                status, command_json, command_text, cwd, env_json, submit_time,
                run_dir, stdout_log, stderr_log, error_message, cancel_requested, cancel_time
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL)
            """,
            (
                "PENDING",
                command_json,
                command_text,
                cwd,
                env_json,
                submitted_at,
                "",
                "",
                None,
                None,
            ),
        )
        job_id = int(cursor.lastrowid)
        run_dir = run_dir_for_job(job_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        stdout_log = run_dir / "output.log"
        meta_path = run_dir / "meta.json"
        command_path = run_dir / "command.sh"
        command_path.write_text(command_text + "\n", encoding="utf-8")
        write_json(
            meta_path,
            {
                "id": job_id,
                "status": "PENDING",
                "command": command,
                "command_text": command_text,
                "cwd": cwd,
                "submit_time": submitted_at,
            },
        )
        conn.execute(
            "UPDATE jobs SET run_dir = ?, stdout_log = ? WHERE id = ?",
            (str(run_dir), str(stdout_log), job_id),
        )
        conn.commit()
    job = get_job(job_id)
    if job is None:
        raise RuntimeError("failed to load newly created job")
    return job


def get_job(job_id: int) -> Job | None:
    with connect_db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return Job.from_row(row) if row else None


def list_jobs(limit: int = 50) -> list[Job]:
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [Job.from_row(row) for row in rows]


def list_jobs_for_ps(history_limit: int = 5) -> list[Job]:
    with connect_db() as conn:
        active_rows = conn.execute(
            """
            SELECT *
            FROM jobs
            WHERE status IN ('PENDING', 'RUNNING', 'CANCELING')
            ORDER BY id DESC
            """
        ).fetchall()
        history_rows = conn.execute(
            """
            SELECT *
            FROM jobs
            WHERE status IN ('SUCCEEDED', 'FAILED', 'CANCELED')
            ORDER BY id DESC
            LIMIT ?
            """,
            (history_limit,),
        ).fetchall()

    jobs_by_id: dict[int, Job] = {}
    for row in [*active_rows, *history_rows]:
        job = Job.from_row(row)
        jobs_by_id[job.id] = job
    return sorted(jobs_by_id.values(), key=lambda job: job.id, reverse=True)


def get_active_job() -> Job | None:
    with connect_db() as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE status IN ('RUNNING', 'CANCELING') ORDER BY id ASC LIMIT 1"
        ).fetchone()
    return Job.from_row(row) if row else None


def claim_next_pending_job() -> Job | None:
    with connect_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM jobs WHERE status = 'PENDING' AND cancel_requested = 0 ORDER BY id ASC LIMIT 1"
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        job_id = int(row["id"])
        conn.execute(
            "UPDATE jobs SET status = 'RUNNING', start_time = ? WHERE id = ? AND status = 'PENDING' AND cancel_requested = 0",
            (utc_now(), job_id),
        )
        updated = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        conn.commit()
    return Job.from_row(updated) if updated else None


def update_job_fields(job_id: int, **fields: object) -> None:
    if not fields:
        return
    assignments = ", ".join(f"{key} = ?" for key in fields)
    values = list(fields.values()) + [job_id]
    with connect_db() as conn:
        conn.execute(f"UPDATE jobs SET {assignments} WHERE id = ?", values)
        conn.commit()


def request_cancel(job_id: int) -> Job | None:
    job = get_job(job_id)
    if job is None:
        return None

    now = utc_now()
    if job.status == "PENDING":
        update_job_fields(
            job_id,
            status="CANCELED",
            cancel_requested=1,
            cancel_time=now,
            end_time=now,
            error_message="Canceled before execution",
        )
    elif job.status in {"RUNNING", "CANCELING"}:
        status = "CANCELING" if job.status == "RUNNING" else job.status
        update_job_fields(
            job_id,
            status=status,
            cancel_requested=1,
            cancel_time=job.cancel_time or now,
            error_message="Cancellation requested",
        )
    return get_job(job_id)


def reconcile_incomplete_jobs() -> None:
    from trainscheduler.utils import pid_is_alive

    with connect_db() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE status IN ('RUNNING', 'CANCELING')"
        ).fetchall()
        now = utc_now()
        for row in rows:
            job = Job.from_row(row)
            if pid_is_alive(job.pid):
                continue
            final_status = "CANCELED" if job.cancel_requested else "FAILED"
            message = "Recovered as canceled after daemon restart" if job.cancel_requested else "Worker restarted while job was marked running"
            conn.execute(
                "UPDATE jobs SET status = ?, end_time = ?, error_message = ? WHERE id = ?",
                (final_status, now, message, job.id),
            )
        conn.commit()
