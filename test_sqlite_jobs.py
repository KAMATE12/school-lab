import tempfile
import unittest
from pathlib import Path

from school_lab.analysis_process import analyzer_config_hash
from school_lab.analysis_service import analyze_submission
from school_lab.errors import SubmissionError
from school_lab.jobs import JobStatus, create_job
from school_lab.models import AIDeclaration, AnalysisContext, Assignment, Submission
from school_lab.serialization import submission_hash
from school_lab.sqlite_jobs import SQLiteJobRepository


def sample_submission():
    return Submission(
        schema_version=1, submission_id="sqlite-sub-001", student_id="student-001",
        assignment_id="assignment-01", submitted_at="2026-12-13T12:00:00+00:00",
        text="A small explanation.", code="print(2 + 3)", template_id=None,
        ai_declaration=AIDeclaration(False, None, None, True),
    )


class SQLiteJobsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "jobs.sqlite3"
        self.submission = sample_submission()
        self.context = AnalysisContext(Assignment("assignment-01", "", ("Explain",)))
        self.config_hash = analyzer_config_hash("length", self.context)

    def tearDown(self):
        self.temp.cleanup()

    def new_job(self, repo, key="key-1"):
        job = create_job(self.submission.submission_id, submission_hash(self.submission),
                         "length", self.config_hash,
                         attempt_no=repo.next_attempt_no(self.submission.submission_id,
                                                        "length", self.config_hash))
        return repo.enqueue(self.submission, job, key)

    def test_submission_and_history_survive_reopen(self):
        with SQLiteJobRepository(self.path) as repo:
            self.assertTrue(repo.add_submission(self.submission))
            job, duplicate = self.new_job(repo)
            self.assertFalse(duplicate)
            repo.mark_running(job.job_id)
            report = analyze_submission(self.submission, self.context, "length")
            repo.save_success(job.job_id, report)
        with SQLiteJobRepository(self.path) as reopened:
            self.assertEqual(reopened.get_submission(self.submission.submission_id), self.submission)
            self.assertEqual(reopened.get_job(job.job_id).status, JobStatus.SUCCEEDED)
            self.assertEqual(reopened.get_report(job.job_id), report)

    def test_idempotency_returns_same_job_and_conflict_rejects_changed_request(self):
        with SQLiteJobRepository(self.path) as repo:
            job, duplicate = self.new_job(repo, "same-key")
            self.assertFalse(duplicate)
            repeated, duplicate = self.new_job(repo, "same-key")
            self.assertTrue(duplicate)
            self.assertEqual(repeated.job_id, job.job_id)
            changed = Submission(**{**self.submission.__dict__, "code": "print(9)"})
            changed_job = create_job(changed.submission_id, submission_hash(changed),
                                     "length", self.config_hash)
            with self.assertRaises(SubmissionError) as caught:
                repo.enqueue(changed, changed_job, "same-key")
            self.assertEqual(caught.exception.code, "conflict")
            self.assertEqual(repo.get_submission(self.submission.submission_id), self.submission)

    def test_success_and_report_roll_back_together(self):
        with SQLiteJobRepository(self.path) as repo:
            job, _ = self.new_job(repo)
            repo.mark_running(job.job_id)
            report = analyze_submission(self.submission, self.context, "length")
            repo._db.execute("CREATE TRIGGER reject_report BEFORE INSERT ON reports "
                             "BEGIN SELECT RAISE(ABORT, 'forced test failure'); END")
            with self.assertRaises(Exception):
                repo.save_success(job.job_id, report)
            self.assertEqual(repo.get_job(job.job_id).status, JobStatus.RUNNING)
            self.assertIsNone(repo.get_report(job.job_id))

    def test_restart_marks_interrupted_attempt_failed_and_retry_increments(self):
        with SQLiteJobRepository(self.path) as repo:
            job, _ = self.new_job(repo)
            repo.mark_running(job.job_id)
        with SQLiteJobRepository(self.path) as reopened:
            self.assertEqual(reopened.recover_interrupted(), 1)
            self.assertEqual(reopened.get_job(job.job_id).status, JobStatus.FAILED)
            self.assertEqual(reopened.error_code(job.job_id), "interrupted_on_restart")
            retry, duplicate = self.new_job(reopened, "retry-key")
            self.assertFalse(duplicate)
            self.assertEqual(retry.attempt_no, 2)

    def test_duplicate_submission_is_noop_and_changed_version_conflicts(self):
        with SQLiteJobRepository(self.path) as repo:
            self.assertTrue(repo.add_submission(self.submission))
            self.assertFalse(repo.add_submission(self.submission))
            changed = Submission(**{**self.submission.__dict__, "code": "print('changed')"})
            with self.assertRaises(SubmissionError):
                repo.add_submission(changed)


if __name__ == "__main__":
    unittest.main()
