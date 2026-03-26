from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from trainscheduler import db
from trainscheduler.models import TERMINAL_STATUSES
from trainscheduler.utils import DAEMON_LOG_PATH, DAEMON_PID_PATH, PROJECT_ROOT, ensure_app_dirs, pid_is_alive, terminate_process_group

RESERVED_COMMANDS = {"ps", "show", "logs", "cancel", "daemon", "help", "-h", "--help", "run"}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ts", description="A lightweight local training scheduler")
    subparsers = parser.add_subparsers(dest="subcommand")

    ps_parser = subparsers.add_parser("ps", help="List jobs")
    ps_parser.add_argument("--all", action="store_true", help="Show full job history")

    show_parser = subparsers.add_parser("show", help="Show job details")
    show_parser.add_argument("job_id", type=int)

    logs_parser = subparsers.add_parser("logs", help="Show job logs")
    logs_parser.add_argument("job_id", type=int)
    logs_parser.add_argument("-f", "--follow", action="store_true")

    cancel_parser = subparsers.add_parser("cancel", help="Cancel a job")
    cancel_parser.add_argument("job_id", type=int)

    daemon_parser = subparsers.add_parser("daemon", help="Daemon management")
    daemon_subparsers = daemon_parser.add_subparsers(dest="daemon_cmd", required=True)
    daemon_subparsers.add_parser("start", help="Start the daemon in background")
    daemon_subparsers.add_parser("status", help="Show daemon status")
    daemon_subparsers.add_parser("stop", help="Stop the daemon")
    daemon_subparsers.add_parser("run", help="Run daemon in foreground")

    run_parser = subparsers.add_parser("run", help="Force-submit a raw command")
    run_parser.add_argument("command", nargs=argparse.REMAINDER)

    return parser


def _validate_submitted_command(command: list[str], env: dict[str, str]) -> str | None:
    if not command:
        return "No command provided."

    executable = command[0].strip()
    if not executable:
        return "No executable provided. Please pass a full command, for example: ts python train.py"

    if executable.startswith("-"):
        return (
            f"The command starts with '{executable}', which looks like an option instead of an executable. "
            "It looks like you may not have passed the full command. Example: ts python train.py --epochs 10"
        )

    if executable in {"&&", "||", "|", ";"}:
        return (
            "The submitted command starts with shell syntax instead of an executable. "
            "If you need shell features, wrap the full command with bash -lc '...'."
        )

    if "/" in executable:
        candidate = Path(executable).expanduser()
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        if not candidate.exists():
            return f"Executable not found: {executable}"
        if candidate.is_dir():
            return f"Executable path is a directory, not a command: {executable}"
        if not os.access(candidate, os.X_OK):
            return (
                f"Executable is not runnable: {executable}. "
                "If this is a script, invoke it via an interpreter such as: ts bash script.sh or ts python script.py"
            )
        return None

    resolved = shutil.which(executable, path=env.get("PATH"))
    if resolved is None:
        return (
            f"Executable '{executable}' was not found in PATH. "
            "If this relies on shell syntax or shell builtins, use bash -lc '...'."
        )
    return None


def ensure_daemon_running() -> None:
    ensure_app_dirs()
    if DAEMON_PID_PATH.exists():
        try:
            pid = int(DAEMON_PID_PATH.read_text(encoding="utf-8").strip())
        except ValueError:
            pid = 0
        if pid_is_alive(pid):
            return
        try:
            DAEMON_PID_PATH.unlink()
        except FileNotFoundError:
            pass

    env = os.environ.copy()
    pythonpath = env.get("PYTHONPATH", "")
    project_root = str(PROJECT_ROOT)
    env["PYTHONPATH"] = project_root if not pythonpath else project_root + os.pathsep + pythonpath
    with DAEMON_LOG_PATH.open("ab") as log_file:
        subprocess.Popen(
            [sys.executable, "-m", "trainscheduler.daemon"],
            cwd=str(PROJECT_ROOT),
            env=env,
            stdout=log_file,
            stderr=log_file,
            start_new_session=True,
        )

    for _ in range(20):
        time.sleep(0.2)
        if DAEMON_PID_PATH.exists():
            try:
                pid = int(DAEMON_PID_PATH.read_text(encoding="utf-8").strip())
            except ValueError:
                pid = 0
            if pid_is_alive(pid):
                return
    raise RuntimeError(f"Failed to start daemon. See log: {DAEMON_LOG_PATH}")


def submit_command(command: list[str]) -> int:
    env = dict(os.environ)
    validation_error = _validate_submitted_command(command, env)
    if validation_error is not None:
        print(validation_error, file=sys.stderr)
        return 1

    db.init_db()
    job = db.create_job(command=command, cwd=str(Path.cwd().resolve()), env=env)
    ensure_daemon_running()
    print(f"Job submitted: {job.id}")
    print(f"Status: {job.status}")
    print(f"CWD: {job.cwd}")
    print(f"Log dir: {job.run_dir}")
    return 0


def cmd_ps(show_all: bool = False) -> int:
    db.init_db()
    jobs = db.list_jobs(limit=1000) if show_all else db.list_jobs_for_ps(history_limit=5)
    if not jobs:
        print("No jobs found.")
        return 0
    print(f"{'ID':<6}{'STATUS':<12}{'PID':<8}{'SUBMITTED':<26}COMMAND")
    for job in jobs:
        pid = str(job.pid) if job.pid else "-"
        print(f"{job.id:<6}{job.status:<12}{pid:<8}{job.submit_time:<26}{job.command_text}")
    if not show_all:
        print("\nShowing all active jobs and the 5 most recent finished jobs. Use 'ts ps --all' to show full history.")
    return 0


def cmd_show(job_id: int) -> int:
    db.init_db()
    job = db.get_job(job_id)
    if job is None:
        print(f"Job {job_id} not found.", file=sys.stderr)
        return 1
    print(f"id: {job.id}")
    print(f"status: {job.status}")
    print(f"command: {job.command_text}")
    print(f"cwd: {job.cwd}")
    print(f"submit_time: {job.submit_time}")
    print(f"start_time: {job.start_time or '-'}")
    print(f"end_time: {job.end_time or '-'}")
    print(f"pid: {job.pid or '-'}")
    print(f"exit_code: {job.exit_code if job.exit_code is not None else '-'}")
    print(f"cancel_requested: {bool(job.cancel_requested)}")
    print(f"run_dir: {job.run_dir}")
    print(f"log_file: {job.stdout_log}")
    if job.error_message:
        print(f"message: {job.error_message}")
    return 0


def _stream_file(path: Path, follow: bool) -> int:
    if not path.exists():
        print(f"No log output yet: {path}")
        return 0
    with path.open("r", encoding="utf-8", errors="replace") as file_obj:
        if follow:
            while True:
                chunk = file_obj.read()
                if chunk:
                    print(chunk, end="")
                    sys.stdout.flush()
                else:
                    time.sleep(0.5)
        else:
            sys.stdout.write(file_obj.read())
    return 0


def cmd_logs(job_id: int, follow: bool) -> int:
    db.init_db()
    job = db.get_job(job_id)
    if job is None:
        print(f"Job {job_id} not found.", file=sys.stderr)
        return 1
    if not job.stdout_log:
        print("This job has no log file yet.")
        return 0
    return _stream_file(Path(job.stdout_log), follow=follow)


def cmd_cancel(job_id: int) -> int:
    db.init_db()
    job = db.get_job(job_id)
    if job is None:
        print(f"Job {job_id} not found.", file=sys.stderr)
        return 1
    if job.status in TERMINAL_STATUSES:
        print(f"Job {job.id} is already {job.status}.")
        return 0

    updated = db.request_cancel(job.id)
    if updated is None:
        print(f"Job {job.id} disappeared.", file=sys.stderr)
        return 1

    if updated.pid and pid_is_alive(updated.pid):
        terminate_process_group(updated.pid, force=False)
    print(f"Cancellation requested for job {job.id}. Current status: {updated.status}")
    return 0


def cmd_daemon(args: argparse.Namespace) -> int:
    if args.daemon_cmd == "start":
        db.init_db()
        ensure_daemon_running()
        pid = int(DAEMON_PID_PATH.read_text(encoding="utf-8").strip())
        print(f"Daemon is running with pid {pid}")
        return 0
    if args.daemon_cmd == "status":
        if DAEMON_PID_PATH.exists():
            try:
                pid = int(DAEMON_PID_PATH.read_text(encoding="utf-8").strip())
            except ValueError:
                pid = 0
            if pid_is_alive(pid):
                print(f"Daemon is running with pid {pid}")
                return 0
        print("Daemon is not running")
        return 1
    if args.daemon_cmd == "stop":
        if not DAEMON_PID_PATH.exists():
            print("Daemon is not running")
            return 0
        pid = int(DAEMON_PID_PATH.read_text(encoding="utf-8").strip())
        if pid_is_alive(pid):
            os.kill(pid, signal.SIGTERM)
            print(f"Sent SIGTERM to daemon pid {pid}")
            return 0
        print("Daemon pid file exists but process is not alive")
        return 1
    if args.daemon_cmd == "run":
        from trainscheduler.daemon import daemon_loop

        return daemon_loop(once=False)
    return 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        parser = _build_parser()
        parser.print_help()
        return 0

    if argv[0] == "--":
        return submit_command(argv[1:])

    if argv[0] not in RESERVED_COMMANDS:
        return submit_command(argv)

    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.subcommand == "ps":
        return cmd_ps(show_all=args.all)
    if args.subcommand == "show":
        return cmd_show(args.job_id)
    if args.subcommand == "logs":
        return cmd_logs(args.job_id, args.follow)
    if args.subcommand == "cancel":
        return cmd_cancel(args.job_id)
    if args.subcommand == "daemon":
        return cmd_daemon(args)
    if args.subcommand == "run":
        command = list(args.command)
        if command and command[0] == "--":
            command = command[1:]
        return submit_command(command)

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
