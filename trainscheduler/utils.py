from __future__ import annotations

import json
import os
import shlex
import signal
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

APP_DIR = Path.home() / ".train-scheduler"
RUNS_DIR = APP_DIR / "runs"
DB_PATH = APP_DIR / "jobs.db"
DAEMON_PID_PATH = APP_DIR / "daemon.pid"
DAEMON_LOG_PATH = APP_DIR / "daemon.log"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CANCEL_GRACE_SECONDS = 5
POLL_INTERVAL_SECONDS = 1


def ensure_app_dirs() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    RUNS_DIR.mkdir(parents=True, exist_ok=True)


def utc_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def shell_join(parts: Iterable[str]) -> str:
    return shlex.join(list(parts))


def run_dir_for_job(job_id: int) -> Path:
    return RUNS_DIR / f"job_{job_id:06d}"


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def pid_is_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    else:
        return True


def terminate_process_group(pid: int, force: bool = False) -> None:
    sig = signal.SIGKILL if force else signal.SIGTERM
    try:
        os.killpg(os.getpgid(pid), sig)
    except ProcessLookupError:
        return


def load_env_json(env_json: str) -> dict[str, str]:
    data = json.loads(env_json)
    return {str(k): str(v) for k, v in data.items()}
