from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TS_MODULE_CMD = [sys.executable, "-m", "trainscheduler"]


class TrainSchedulerIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="ts_test_"))
        self.home_dir = self.temp_dir / "home"
        self.home_dir.mkdir(parents=True, exist_ok=True)
        self.project_dir = self.temp_dir / "project"
        self.project_dir.mkdir(parents=True, exist_ok=True)
        self.env = os.environ.copy()
        self.env["HOME"] = str(self.home_dir)
        existing_pythonpath = self.env.get("PYTHONPATH", "")
        self.env["PYTHONPATH"] = str(ROOT) if not existing_pythonpath else f"{ROOT}{os.pathsep}{existing_pythonpath}"

    def tearDown(self) -> None:
        try:
            self.run_ts(["daemon", "stop"], check=False, cwd=self.project_dir)
        finally:
            time.sleep(0.5)
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def run_ts(self, args: list[str], *, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            TS_MODULE_CMD + args,
            cwd=str(cwd or self.project_dir),
            env=self.env,
            text=True,
            capture_output=True,
            check=check,
        )

    def run_python(self, code: str, *, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, '-c', code],
            cwd=str(cwd or self.project_dir),
            env=self.env,
            text=True,
            capture_output=True,
            check=check,
        )

    def scheduler_db_path(self) -> Path:
        return self.home_dir / ".train-scheduler" / "jobs.db"

    def runs_dir(self) -> Path:
        return self.home_dir / ".train-scheduler" / "runs"

    def fetch_job_row(self, job_id: int) -> sqlite3.Row:
        db_path = self.scheduler_db_path()
        deadline = time.time() + 10
        while time.time() < deadline:
            if db_path.exists():
                conn = sqlite3.connect(db_path)
                conn.row_factory = sqlite3.Row
                try:
                    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
                    if row is not None:
                        return row
                finally:
                    conn.close()
            time.sleep(0.2)
        self.fail(f"job {job_id} not found in database {db_path}")

    def wait_for_status(self, job_id: int, expected: set[str], timeout: float = 20.0) -> sqlite3.Row:
        deadline = time.time() + timeout
        last_status = None
        while time.time() < deadline:
            row = self.fetch_job_row(job_id)
            last_status = row["status"]
            if last_status in expected:
                return row
            time.sleep(0.2)
        self.fail(f"job {job_id} did not reach status {expected}, last status={last_status}")

    def write_script(self, relative_path: str, content: str) -> Path:
        path = self.project_dir / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(content), encoding="utf-8")
        return path

    def test_submit_runs_in_original_working_directory(self) -> None:
        workdir = self.project_dir / "nested" / "exp1"
        workdir.mkdir(parents=True, exist_ok=True)
        self.write_script(
            "nested/exp1/print_cwd.py",
            """
            from pathlib import Path
            import os
            print(os.getcwd(), flush=True)
            Path('cwd.txt').write_text(os.getcwd() + '\\n', encoding='utf-8')
            """,
        )

        result = self.run_ts(["python3", "print_cwd.py"], cwd=workdir)
        self.assertIn("Job submitted: 1", result.stdout)

        row = self.wait_for_status(1, {"SUCCEEDED"})
        self.assertEqual(row["cwd"], str(workdir.resolve()))

        cwd_file = workdir / "cwd.txt"
        self.assertTrue(cwd_file.exists(), "training script should create cwd.txt in original working directory")
        self.assertEqual(cwd_file.read_text(encoding="utf-8").strip(), str(workdir.resolve()))

        log_path = Path(row["stdout_log"])
        self.assertTrue(log_path.exists())
        self.assertIn(str(workdir.resolve()), log_path.read_text(encoding="utf-8"))

    def test_cancel_pending_job_before_execution(self) -> None:
        self.write_script(
            "sleep_long.py",
            """
            import time
            print('long job started', flush=True)
            time.sleep(8)
            print('long job finished', flush=True)
            """,
        )
        self.write_script(
            "quick.py",
            """
            from pathlib import Path
            print('quick job executed', flush=True)
            Path('quick_executed.txt').write_text('ran\\n', encoding='utf-8')
            """,
        )

        self.run_ts(["python3", "sleep_long.py"]) 
        self.run_ts(["python3", "quick.py"]) 
        self.wait_for_status(1, {"RUNNING", "SUCCEEDED"})

        cancel_result = self.run_ts(["cancel", "2"])
        self.assertIn("Cancellation requested for job 2", cancel_result.stdout)

        row2 = self.wait_for_status(2, {"CANCELED"})
        self.assertIsNone(row2["start_time"])
        self.assertFalse((self.project_dir / "quick_executed.txt").exists(), "pending canceled job should never run")

        self.run_ts(["cancel", "1"], check=False)
        self.wait_for_status(1, {"CANCELED", "FAILED", "SUCCEEDED"})

    def test_cancel_running_job(self) -> None:
        self.write_script(
            "long_running.py",
            """
            import time
            print('training starts', flush=True)
            time.sleep(30)
            print('training ends', flush=True)
            """,
        )

        self.run_ts(["python3", "long_running.py"])
        self.wait_for_status(1, {"RUNNING"})

        cancel_result = self.run_ts(["cancel", "1"])
        self.assertIn("Cancellation requested for job 1", cancel_result.stdout)

        row = self.wait_for_status(1, {"CANCELED"}, timeout=20)
        self.assertIsNotNone(row["start_time"])
        self.assertIsNotNone(row["end_time"])
        self.assertEqual(row["cancel_requested"], 1)
        self.assertIn(row["error_message"], {"Canceled by user", "Recovered as canceled after daemon restart"})

    def test_ps_shows_only_recent_five_finished_jobs_by_default(self) -> None:
        self.write_script(
            "quick.py",
            """
            import sys
            print(f'quick job {sys.argv[1]}', flush=True)
            """,
        )

        for idx in range(1, 8):
            self.run_ts(["python3", "quick.py", str(idx)])

        self.wait_for_status(7, {"SUCCEEDED"}, timeout=20)

        ps_result = self.run_ts(["ps"])
        self.assertIn("5 most recent finished jobs", ps_result.stdout)
        self.assertNotIn("python3 quick.py 1", ps_result.stdout)
        self.assertNotIn("python3 quick.py 2", ps_result.stdout)
        for idx in range(3, 8):
            self.assertIn(f"python3 quick.py {idx}", ps_result.stdout)

        all_result = self.run_ts(["ps", "--all"])
        for idx in range(1, 8):
            self.assertIn(f"python3 quick.py {idx}", all_result.stdout)


    def test_invalid_command_is_rejected_before_submission(self) -> None:
        invalid_result = self.run_ts(["run", "--", "-S"], check=False)
        self.assertNotEqual(invalid_result.returncode, 0)
        self.assertIn("looks like an option instead of an executable", invalid_result.stderr)
        self.assertFalse(self.scheduler_db_path().exists(), "invalid command should be rejected before any job is created")

    def test_daemon_survives_invalid_job_already_present_in_db(self) -> None:
        self.run_python(
            "from trainscheduler import db; db.init_db(); db.create_job(['-S'], cwd='{}', env={{'PATH': ''}})".format(self.project_dir)
        )

        daemon_result = self.run_ts(["daemon", "start"])
        self.assertIn("Daemon is running", daemon_result.stdout)

        row1 = self.wait_for_status(1, {"FAILED"}, timeout=20)
        self.assertIn("Failed to start process", row1["error_message"])

        status_result = self.run_ts(["daemon", "status"])
        self.assertEqual(status_result.returncode, 0)
        self.assertIn("Daemon is running", status_result.stdout)

        self.write_script(
            "quick_after_failure.py",
            """
            print('still works', flush=True)
            """,
        )
        self.run_ts(["python3", "quick_after_failure.py"])
        row2 = self.wait_for_status(2, {"SUCCEEDED"}, timeout=20)
        self.assertEqual(row2["status"], "SUCCEEDED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
