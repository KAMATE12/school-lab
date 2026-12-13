"""RU: Проверяем сторонний плагин через общий контракт.
EN: Check a third-party plugin against the shared contract.
"""
import hashlib
import unittest
from datetime import datetime, timezone
from uuid import uuid4

from school_lab.analysis_service import ANALYZER_FACTORIES, analyze_submission, register_analyzer
from school_lab.models import AIDeclaration, AnalysisContext, AnalysisReport, Assignment, Finding, Submission
from school_lab.serialization import canonical_json, submission_hash


class ExamplePlugin:
    analyzer_id = "example_plugin"
    analyzer_version = "1.0.0"

    def analyze(self, submission, context):
        config_hash = hashlib.sha256(canonical_json({"rule": "example"}).encode()).hexdigest()
        return AnalysisReport(
            report_id=str(uuid4()), submission_id=submission.submission_id,
            submission_hash=submission_hash(submission), analyzer_id=self.analyzer_id,
            analyzer_version=self.analyzer_version, config_hash=config_hash,
            findings=(Finding("rubric_feedback", None, (), "Example plugin ran."),),
            created_at=datetime.now(timezone.utc).isoformat(), review_required=True,
        )


class FailingPlugin:
    analyzer_id = "failing_plugin"
    analyzer_version = "1.0.0"

    def analyze(self, submission, context):
        raise RuntimeError("deliberate plugin failure")


class PluginContractTests(unittest.TestCase):
    def tearDown(self):
        ANALYZER_FACTORIES.pop("example_plugin", None)
        ANALYZER_FACTORIES.pop("failing_plugin", None)

    def test_registered_plugin_uses_standard_analysis_contract(self):
        register_analyzer("example_plugin", ExamplePlugin)
        submission = Submission(
            1, "plugin-sub", "student-1", "assignment-1", "2026-12-14T10:00:00+00:00",
            "Text", "pass", None, AIDeclaration(False, None, None, True),
        )
        context = AnalysisContext(Assignment("assignment-1", "", ("Provide code",)))
        result = analyze_submission(submission, context, "example_plugin")
        self.assertEqual(result.analyzer_id, "example_plugin")
        self.assertEqual(result.analyzer_version, "1.0.0")

    def test_invalid_plugin_is_rejected_before_registration(self):
        with self.assertRaises(TypeError):
            register_analyzer("broken_plugin", lambda: object())
        self.assertNotIn("broken_plugin", ANALYZER_FACTORIES)

    def test_failing_plugin_does_not_corrupt_later_submissions(self):
        register_analyzer("failing_plugin", FailingPlugin)
        submission = Submission(
            1, "plugin-isolation", "student-1", "assignment-1",
            "2026-12-14T10:00:00+00:00", "Text", "pass", None,
            AIDeclaration(False, None, None, True),
        )
        context = AnalysisContext(Assignment("assignment-1", "", ("Provide code",)))
        with self.assertRaises(Exception) as caught:
            analyze_submission(submission, context, "failing_plugin")
        self.assertEqual(caught.exception.code, "analyzer_error")
        # RU: После отказа плагина штатный анализатор обрабатывает следующую работу.
        # EN: After the plugin fails, the standard analyzer handles the next submission.
        result = analyze_submission(submission, context, "length")
        self.assertEqual(result.submission_id, submission.submission_id)
        self.assertEqual(result.analyzer_id, "length")


if __name__ == "__main__":
    unittest.main()
