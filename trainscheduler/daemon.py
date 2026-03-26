from __future__ import annotations

import argparse
import atexit
import signal
import sys
import time
import traceback
from datetime import datetime

from trainscheduler import db
from trainscheduler.runner import run_job
from trainscheduler.utils import (
    CANCEL_GRACE_SECONDS,
    DAEMON_PID_PATH,
    ensure_app_dirs,
    pid_is_alive,
    terminate_process_group,
    utc_now,
)


_stop = False


def _handle_stop(signum, frame):  # type: ignore[no-untyped-def]
    global _stop
    _stop = True


def _write_pid() -> None:
    ensure_app_dirs()
    DAEMON_PID_PATH.write_text(str(os_getpid()) + "\n", encoding="utf-8")


def _cleanup_pid() -> None:
    try:
        if DAEMON_PID_PATH.exists() and DAEMON_PID_PATH.read_text(encoding="utf-8").strip() == str(os_getpid()):
            DAEMON_PID_PATH.unlink()
    except FileNotFoundError:
        pass


def os_getpid() -> int:
    import os

    return os.getpid()


def daemon_loop(once: bool = False) -> int:
    ensure_app_dirs()
    if DAEMON_PID_PATH.exists():
        try:
            existing_pid = int(DAEMON_PID_PATH.read_text(encoding="utf-8").strip())
        except ValueError:
            existing_pid = 0
        if pid_is_alive(existing_pid) and existing_pid != os_getpid():
            print(f"Daemon already running with pid {existing_pid}", file=sys.stderr)
            return 0
        try:
            DAEMON_PID_PATH.unlink()
        except FileNotFoundError:
            pass

    _write_pid()
    atexit.register(_cleanup_pid)
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    db.init_db()
    db.reconcile_incomplete_jobs()

    while not _stop:
        active_job = db.get_active_job()
        if active_job is not None:
            if active_job.cancel_requested and active_job.pid and pid_is_alive(active_job.pid):
                terminate_process_group(active_job.pid, force=False)
                if active_job.cancel_time:
                    try:
                        cancel_at = datetime.fromisoformat(active_job.cancel_time).timestamp()
                    except ValueError:
                        cancel_at = None
                else:
                    cancel_at = None
                if cancel_at is not None and time.time() - cancel_at >= CANCEL_GRACE_SECONDS:
                    terminate_process_group(active_job.pid, force=True)
            elif not active_job.pid or not pid_is_alive(active_job.pid):
                now = utc_now()
                final_status = "CANCELED" if active_job.cancel_requested else "FAILED"
                message = (
                    "Canceled by user"
                    if active_job.cancel_requested
                    else "Daemon recovered a finished process without exit status"
                )
                db.update_job_fields(
                    active_job.id,
                    status=final_status,
                    end_time=now,
                    error_message=message,
                )
            time.sleep(1)
            continue

        job = db.claim_next_pending_job()
        if job is None:
            if once:
                break
            time.sleep(1)
            continue
        try:
            run_job(job)
        except Exception:  # pragma: no cover - defensive guard for daemon robustness
            traceback.print_exc()
            current = db.get_job(job.id)
            if current is not None and current.status in {"RUNNING", "CANCELING"}:
                now = utc_now()
                final_status = "CANCELED" if current.cancel_requested else "FAILED"
                message = (
                    "Canceled after daemon caught an unexpected runner error"
                    if current.cancel_requested
                    else "Daemon caught an unexpected runner error"
                )
                db.update_job_fields(
                    current.id,
                    status=final_status,
                    end_time=now,
                    error_message=message,
                )
        if once:
            break
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TrainScheduler daemon")
    parser.add_argument("--once", action="store_true", help="Process at most one job and exit")
    args = parser.parse_args(argv)
    return daemon_loop(once=args.once)


if __name__ == "__main__":
    raise SystemExit(main())
