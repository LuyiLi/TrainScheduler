from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from trainscheduler import db
from trainscheduler.models import STATUS_CANCELED, STATUS_CANCELING, STATUS_FAILED, STATUS_SUCCEEDED, Job
from trainscheduler.utils import CANCEL_GRACE_SECONDS, load_env_json, terminate_process_group, utc_now, write_json


def _update_meta(job: Job, extra: dict[str, object]) -> None:
    meta_path = Path(job.run_dir) / "meta.json"
    base = {
        "id": job.id,
        "status": job.status,
        "command_text": job.command_text,
        "cwd": job.cwd,
        "submit_time": job.submit_time,
        "start_time": job.start_time,
        "end_time": job.end_time,
        "pid": job.pid,
        "exit_code": job.exit_code,
    }
    base.update(extra)
    write_json(meta_path, base)


def _finish_job_after_start_failure(job: Job, exc: BaseException) -> None:
    now = utc_now()
    refreshed = db.get_job(job.id) or job
    error_message = f"Failed to start process: {exc}"
    final_status = STATUS_CANCELED if refreshed.cancel_requested else STATUS_FAILED
    if refreshed.cancel_requested:
        error_message = f"Canceled before process started: {exc}"
    db.update_job_fields(
        job.id,
        status=final_status,
        end_time=now,
        pid=None,
        exit_code=None,
        error_message=error_message,
    )
    finished = db.get_job(job.id)
    if finished:
        _update_meta(
            finished,
            {
                "status": finished.status,
                "end_time": finished.end_time,
                "exit_code": finished.exit_code,
                "error_message": finished.error_message,
            },
        )


def run_job(job: Job) -> None:
    command = json.loads(job.command_json)
    env = load_env_json(job.env_json)
    log_path = Path(job.stdout_log)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    with log_path.open("ab") as log_file:
        try:
            process = subprocess.Popen(
                command,
                cwd=job.cwd,
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except Exception as exc:
            log_file.write(f"[train-scheduler] failed to start command: {exc}\n".encode("utf-8", errors="replace"))
            log_file.flush()
            _finish_job_after_start_failure(job, exc)
            return

        db.update_job_fields(job.id, pid=process.pid)
        current = db.get_job(job.id)
        if current is None:
            raise RuntimeError(f"job {job.id} disappeared")
        _update_meta(current, {"pid": process.pid})

        cancel_signal_sent_at: float | None = None
        kill_sent = False
        final_rc: int | None = None

        while True:
            refreshed = db.get_job(job.id)
            if refreshed is None:
                break

            if refreshed.cancel_requested:
                if refreshed.status != STATUS_CANCELING:
                    db.update_job_fields(job.id, status=STATUS_CANCELING, cancel_time=refreshed.cancel_time or utc_now())
                if cancel_signal_sent_at is None:
                    terminate_process_group(process.pid, force=False)
                    cancel_signal_sent_at = time.time()
                elif not kill_sent and time.time() - cancel_signal_sent_at >= CANCEL_GRACE_SECONDS:
                    terminate_process_group(process.pid, force=True)
                    kill_sent = True

            final_rc = process.poll()
            if final_rc is not None:
                break
            time.sleep(1)

        if final_rc is None:
            final_rc = process.wait()

    refreshed = db.get_job(job.id)
    if refreshed is None:
        return

    now = utc_now()
    if refreshed.cancel_requested:
        db.update_job_fields(
            job.id,
            status=STATUS_CANCELED,
            end_time=now,
            exit_code=final_rc,
            error_message="Canceled by user",
        )
    elif final_rc == 0:
        db.update_job_fields(
            job.id,
            status=STATUS_SUCCEEDED,
            end_time=now,
            exit_code=final_rc,
            error_message=None,
        )
    else:
        db.update_job_fields(
            job.id,
            status=STATUS_FAILED,
            end_time=now,
            exit_code=final_rc,
            error_message=f"Process exited with code {final_rc}",
        )
    finished = db.get_job(job.id)
    if finished:
        _update_meta(
            finished,
            {
                "status": finished.status,
                "end_time": finished.end_time,
                "exit_code": finished.exit_code,
                "error_message": finished.error_message,
            },
        )
