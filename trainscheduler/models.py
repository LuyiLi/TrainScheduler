from __future__ import annotations

from dataclasses import dataclass
from typing import Any

STATUS_PENDING = "PENDING"
STATUS_RUNNING = "RUNNING"
STATUS_CANCELING = "CANCELING"
STATUS_SUCCEEDED = "SUCCEEDED"
STATUS_FAILED = "FAILED"
STATUS_CANCELED = "CANCELED"

TERMINAL_STATUSES = {STATUS_SUCCEEDED, STATUS_FAILED, STATUS_CANCELED}
ACTIVE_STATUSES = {STATUS_RUNNING, STATUS_CANCELING}


@dataclass(slots=True)
class Job:
    id: int
    status: str
    command_json: str
    command_text: str
    cwd: str
    env_json: str
    submit_time: str
    start_time: str | None
    end_time: str | None
    pid: int | None
    exit_code: int | None
    run_dir: str
    stdout_log: str
    stderr_log: str | None
    error_message: str | None
    cancel_requested: int
    cancel_time: str | None

    @classmethod
    def from_row(cls, row: Any) -> "Job":
        return cls(**dict(row))
