"""RU: Постоянное хранилище заданий анализа. EN: Durable analysis-job storage."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from school_lab.errors import SubmissionError
from school_lab.jobs import AnalysisJob, JobStatus, transition_job, utc_now
from school_lab.models import AIDeclaration, AnalysisReport, Evidence, Finding, Submission, TeacherDecision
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
            CREATE TABLE IF NOT EXISTS job_attempts (
                job_id TEXT NOT NULL REFERENCES jobs(job_id),
                attempt_no INTEGER NOT NULL CHECK (attempt_no >= 1),
                correlation_id TEXT NOT NULL,
                analyzer_version TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                duration_ms REAL,
                error_code TEXT,
                PRIMARY KEY (job_id, attempt_no)
            );
            CREATE TABLE IF NOT EXISTS teacher_decisions (
                decision_id TEXT PRIMARY KEY,
                report_id TEXT NOT NULL REFERENCES reports(report_id),
                teacher_id TEXT NOT NULL,
                outcome TEXT NOT NULL CHECK (outcome IN ('no_issue', 'needs_clarification', 'policy_violation')),
                rationale TEXT NOT NULL,
                created_at TEXT NOT NULL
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

    def save_success(self, job_id: str, report: AnalysisReport,
                     attempt_no: int | None = None,
                     duration_ms: float | None = None) -> AnalysisJob:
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
            # RU: Сохраняем успешную попытку вместе с каноническим отчётом.
            # EN: Commit the successful attempt with the canonical report.
            if attempt_no is not None:
                cursor = self._db.execute(
                    "UPDATE job_attempts SET status='succeeded', finished_at=?, duration_ms=?, error_code=NULL "
                    "WHERE job_id=? AND attempt_no=? AND status='running'",
                    (utc_now().isoformat(), duration_ms, job_id, attempt_no),
                )
                if cursor.rowcount != 1:
                    raise ValueError("attempt is missing or already finished")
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

    def get_student_report(self, job_id: str, student_id: str):
        """Return a report only when the supplied student id owns its submission."""
        job = self.get_job(job_id)
        if job is None:
            raise SubmissionError("not_found", "job_id", "Job not found")
        submission = self.get_submission(job.submission_id)
        if submission is None or submission.student_id != student_id:
            raise SubmissionError("forbidden", "student_id", "This report belongs to another student")
        report = self.get_report(job_id)
        if report is None:
            raise SubmissionError("not_found", "report", "Report not found for this job")
        return report, self.decisions_for_report(report.report_id)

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
                self._db.execute(
                    "UPDATE job_attempts SET status='failed', finished_at=?, error_code='interrupted_on_restart' "
                    "WHERE job_id=? AND status='running'",
                    (now.isoformat(), job.job_id),
                )
                count += 1
        return count

    def error_code(self, job_id: str) -> str | None:
        row = self._db.execute("SELECT error_code FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        return row["error_code"] if row else None

    def start_attempt(self, job_id: str, attempt_no: int, correlation_id: str,
                      analyzer_version: str) -> None:
        if type(attempt_no) is not int or attempt_no < 1 or not correlation_id or not analyzer_version:
            raise ValueError("invalid attempt metadata")
        with self._db:
            self._db.execute(
                "INSERT INTO job_attempts (job_id, attempt_no, correlation_id, analyzer_version, status, started_at) "
                "VALUES (?, ?, ?, ?, 'running', ?)",
                (job_id, attempt_no, correlation_id, analyzer_version, utc_now().isoformat()),
            )

    def finish_attempt(self, job_id: str, attempt_no: int, status: str,
                       duration_ms: float, error_code: str | None = None) -> None:
        if status not in {"succeeded", "failed", "timed_out", "cancelled"}:
            raise ValueError("invalid attempt status")
        if duration_ms < 0:
            raise ValueError("duration_ms must not be negative")
        with self._db:
            cursor = self._db.execute(
                "UPDATE job_attempts SET status=?, finished_at=?, duration_ms=?, error_code=? "
                "WHERE job_id=? AND attempt_no=? AND status='running'",
                (status, utc_now().isoformat(), duration_ms, error_code, job_id, attempt_no),
            )
            if cursor.rowcount != 1:
                raise ValueError("attempt is missing or already finished")

    def attempts_for_job(self, job_id: str) -> tuple[dict[str, object], ...]:
        rows = self._db.execute(
            "SELECT * FROM job_attempts WHERE job_id=? ORDER BY attempt_no", (job_id,)
        ).fetchall()
        return tuple(dict(row) for row in rows)

    def record_teacher_decision(self, report_id: str, teacher_id: str, outcome: str,
                                rationale: str) -> TeacherDecision:
        allowed = {"no_issue", "needs_clarification", "policy_violation"}
        if not isinstance(teacher_id, str) or not teacher_id.strip():
            raise ValueError("teacher_id must be non-empty")
        if outcome not in allowed:
            raise ValueError("unsupported decision outcome")
        if not isinstance(rationale, str):
            raise ValueError("rationale must be a string")
        if outcome == "policy_violation" and not rationale.strip():
            raise ValueError("policy_violation requires a non-empty rationale")
        decision = TeacherDecision(
            decision_id=str(uuid4()), report_id=report_id, teacher_id=teacher_id,
            outcome=outcome, rationale=rationale, created_at=utc_now().isoformat(),
        )
        with self._db:
            self._db.execute(
                "INSERT INTO teacher_decisions VALUES (?, ?, ?, ?, ?, ?)",
                (decision.decision_id, decision.report_id, decision.teacher_id,
                 decision.outcome, decision.rationale, decision.created_at),
            )
        return decision

    def decisions_for_report(self, report_id: str) -> tuple[TeacherDecision, ...]:
        rows = self._db.execute(
            "SELECT * FROM teacher_decisions WHERE report_id=? ORDER BY created_at, decision_id",
            (report_id,),
        ).fetchall()
        return tuple(TeacherDecision(**dict(row)) for row in rows)

    def diagnostic_summary(self) -> dict[str, object]:
        rows = self._db.execute("SELECT status, COUNT(*) AS total FROM jobs GROUP BY status").fetchall()
        counts = {status.value: 0 for status in JobStatus}
        counts.update({row["status"]: row["total"] for row in rows})
        duration = self._db.execute(
            "SELECT COALESCE(SUM(duration_ms), 0) AS total FROM job_attempts"
        ).fetchone()["total"]
        retry_count = self._db.execute(
            "SELECT COALESCE(SUM(n - 1), 0) AS total FROM "
            "(SELECT COUNT(*) AS n FROM job_attempts GROUP BY job_id)"
        ).fetchone()["total"]
        return {"jobs_by_status": counts, "attempt_duration_ms": round(duration, 3),
                "retry_count": retry_count}

    def _write_job(self, job: AnalysisJob, error_code: str | None = None) -> None:
        self._db.execute(
            "UPDATE jobs SET status=?, updated_at=?, started_at=?, finished_at=?, error_code=? WHERE job_id=?",
            (job.status.value, job.updated_at.isoformat(),
             job.started_at.isoformat() if job.started_at else None,
             job.finished_at.isoformat() if job.finished_at else None,
             error_code, job.job_id),
        )
