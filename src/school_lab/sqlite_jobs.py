"""RU: Постоянное хранилище заданий анализа. EN: Durable analysis-job storage."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

from school_lab.errors import SubmissionError
from school_lab.jobs import AnalysisJob, JobStatus, transition_job, utc_now
from school_lab.models import AIDeclaration, AnalysisReport, Evidence, Finding, Submission
from school_lab.serialization import canonical_json, submission_hash


def _submission_from_json(payload: str) -> Submission:
    data = json.loads(payload)
    declaration = AIDeclaration(**data.pop("ai_declaration"))
    return Submission(**data, ai_declaration=declaration)


def _job_from_row(row: sqlite3.Row) -> AnalysisJob:
    return AnalysisJob(
        job_id=row["job_id"], submission_id=row["submission_id"],
        submission_hash=row["submission_hash"], analyzer_id=row["analyzer_id"],
        config_hash=row["config_hash"], status=JobStatus(row["status"]),
        attempt_no=row["attempt_no"], created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
        started_at=datetime.fromisoformat(row["started_at"]) if row["started_at"] else None,
        finished_at=datetime.fromisoformat(row["finished_at"]) if row["finished_at"] else None,
    )


def _report_json(report: AnalysisReport) -> str:
    return canonical_json(asdict(report))


def _report_from_json(payload: str) -> AnalysisReport:
    data = json.loads(payload)
    data["findings"] = tuple(
        Finding(
            kind=finding["kind"], score=finding["score"],
            evidence=tuple(Evidence(**item) for item in finding["evidence"]),
            explanation=finding["explanation"],
        )
        for finding in data["findings"]
    )
    return AnalysisReport(**data)


class SQLiteJobRepository:
    """RU: Сохраняет работы, задания и отчёты в одной базе SQLite.
    EN: Persist submissions, jobs, and reports in one SQLite database.
    """

    def __init__(self, path: str | Path):
        self.path = str(path)
        self._db = sqlite3.connect(self.path, timeout=10)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS submissions (
                submission_id TEXT PRIMARY KEY,
                submission_hash TEXT NOT NULL,
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                submission_id TEXT NOT NULL REFERENCES submissions(submission_id),
                submission_hash TEXT NOT NULL,
                analyzer_id TEXT NOT NULL,
                config_hash TEXT NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                attempt_no INTEGER NOT NULL CHECK (attempt_no >= 1),
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                error_code TEXT
            );
            CREATE TABLE IF NOT EXISTS reports (
                report_id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL UNIQUE REFERENCES jobs(job_id),
                payload_json TEXT NOT NULL
            );
            """
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> "SQLiteJobRepository":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def add_submission(self, submission: Submission) -> bool:
        """Return False for the exact same stored submission; reject changed versions."""
        digest = submission_hash(submission)
        payload = canonical_json(asdict(submission))
        with self._db:
            row = self._db.execute(
                "SELECT submission_hash FROM submissions WHERE submission_id=?",
                (submission.submission_id,),
            ).fetchone()
            if row:
                if row["submission_hash"] == digest:
                    return False
                raise SubmissionError("conflict", "submission_id", "ID already stores different data")
            self._db.execute(
                "INSERT INTO submissions VALUES (?, ?, ?)",
                (submission.submission_id, digest, payload),
            )
        return True

    def get_submission(self, submission_id: str) -> Submission | None:
        row = self._db.execute(
            "SELECT payload_json FROM submissions WHERE submission_id=?", (submission_id,)
        ).fetchone()
        return _submission_from_json(row["payload_json"]) if row else None

    def next_attempt_no(self, submission_id: str, analyzer_id: str, config_hash: str) -> int:
        row = self._db.execute(
            "SELECT MAX(attempt_no) AS latest FROM jobs "
            "WHERE submission_id=? AND analyzer_id=? AND config_hash=?",
            (submission_id, analyzer_id, config_hash),
        ).fetchone()
        return (row["latest"] or 0) + 1

    def enqueue(self, submission: Submission, job: AnalysisJob, idempotency_key: str) -> tuple[AnalysisJob, bool]:
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValueError("idempotency_key must be a non-empty string")
        digest = submission_hash(submission)
        if job.submission_id != submission.submission_id or job.submission_hash != digest:
            raise ValueError("job does not identify the supplied submission")
        with self._db:
            self.add_submission(submission)
            existing = self._db.execute(
                "SELECT * FROM jobs WHERE idempotency_key=?", (idempotency_key,)
            ).fetchone()
            if existing:
                same_request = (
                    existing["submission_hash"] == digest
                    and existing["analyzer_id"] == job.analyzer_id
                    and existing["config_hash"] == job.config_hash
                )
                if not same_request:
                    raise SubmissionError("conflict", "idempotency_key", "Key was used for a different request")
                return _job_from_row(existing), True
            expected_attempt = self.next_attempt_no(submission.submission_id, job.analyzer_id, job.config_hash)
            if job.attempt_no != expected_attempt:
                raise ValueError(f"attempt_no must be {expected_attempt}")
            self._db.execute(
                "INSERT INTO jobs (job_id, submission_id, submission_hash, analyzer_id, config_hash, "
                "idempotency_key, attempt_no, status, created_at, updated_at, started_at, finished_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (job.job_id, job.submission_id, job.submission_hash, job.analyzer_id, job.config_hash,
                 idempotency_key, job.attempt_no, job.status.value, job.created_at.isoformat(),
                 job.updated_at.isoformat(), None, None),
            )
        return job, False

    def get_job(self, job_id: str) -> AnalysisJob | None:
        row = self._db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        return _job_from_row(row) if row else None

    def mark_running(self, job_id: str) -> AnalysisJob:
        with self._db:
            job = self.get_job(job_id)
            if job is None:
                raise KeyError(job_id)
            updated = transition_job(job, JobStatus.RUNNING)
            self._write_job(updated)
        return updated

    def save_success(self, job_id: str, report: AnalysisReport) -> AnalysisJob:
        """RU: Записываем отчёт и succeeded одной транзакцией.
        EN: Store the report and succeeded status in one transaction.
        """
        with self._db:
            job = self.get_job(job_id)
            if job is None:
                raise KeyError(job_id)
            if job.status is not JobStatus.RUNNING:
                raise ValueError("only a running job can succeed")
            if (report.submission_id != job.submission_id
                    or report.submission_hash != job.submission_hash
                    or report.analyzer_id != job.analyzer_id
                    or report.config_hash != job.config_hash):
                raise ValueError("report does not match job")
            self._db.execute(
                "INSERT INTO reports (report_id, job_id, payload_json) VALUES (?, ?, ?)",
                (report.report_id, job_id, _report_json(report)),
            )
            updated = transition_job(job, JobStatus.SUCCEEDED)
            self._write_job(updated)
        return updated

    def save_failure(self, job_id: str, error_code: str) -> AnalysisJob:
        if not error_code:
            raise ValueError("error_code must be non-empty")
        with self._db:
            job = self.get_job(job_id)
            if job is None:
                raise KeyError(job_id)
            updated = transition_job(job, JobStatus.FAILED)
            self._write_job(updated, error_code)
        return updated

    def get_report(self, job_id: str) -> AnalysisReport | None:
        row = self._db.execute(
            "SELECT payload_json FROM reports WHERE job_id=?", (job_id,)
        ).fetchone()
        return _report_from_json(row["payload_json"]) if row else None

    def reports_for_submission(self, submission_id: str) -> tuple[AnalysisReport, ...]:
        rows = self._db.execute(
            "SELECT r.payload_json FROM reports r JOIN jobs j ON j.job_id=r.job_id "
            "WHERE j.submission_id=? ORDER BY j.created_at, j.attempt_no",
            (submission_id,),
        ).fetchall()
        return tuple(_report_from_json(row["payload_json"]) for row in rows)

    def recover_interrupted(self) -> int:
        """Mark unfinished jobs as failed without deleting their history."""
        rows = self._db.execute(
            "SELECT * FROM jobs WHERE status IN (?, ?)",
            (JobStatus.QUEUED.value, JobStatus.RUNNING.value),
        ).fetchall()
        count = 0
        with self._db:
            for row in rows:
                job = _job_from_row(row)
                now = utc_now()
                updated = replace(job, status=JobStatus.FAILED, updated_at=now,
                                  finished_at=now)
                self._write_job(updated, "interrupted_on_restart")
                count += 1
        return count

    def error_code(self, job_id: str) -> str | None:
        row = self._db.execute("SELECT error_code FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        return row["error_code"] if row else None

    def _write_job(self, job: AnalysisJob, error_code: str | None = None) -> None:
        self._db.execute(
            "UPDATE jobs SET status=?, updated_at=?, started_at=?, finished_at=?, error_code=? WHERE job_id=?",
            (job.status.value, job.updated_at.isoformat(),
             job.started_at.isoformat() if job.started_at else None,
             job.finished_at.isoformat() if job.finished_at else None,
             error_code, job.job_id),
        )
