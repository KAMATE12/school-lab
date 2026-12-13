"""RU: Запускаем доверенный анализатор в отдельном процессе.
EN: Run a trusted analyzer in a separate, disposable process.
"""
import asyncio
import hashlib
import sys
from dataclasses import asdict

from school_lab.errors import SubmissionError
from school_lab.models import AnalysisReport, Evidence, Finding
from school_lab.report_validation import validate_report
from school_lab.serialization import canonical_json
from school_lab.validation import decode_json


def analyzer_config_hash(analyzer_id, context):
    # RU: Повторяем текущий контракт конфигурации встроенных анализаторов.
    # EN: Match the current configuration contract of the built-in analyzers.
    configs = {
        "length": {"fields": ["text", "code"], "ignore_whitespace_only": True},
        "template": {"allowed_template": context.assignment.allowed_template,
                     "matching": "exact_contiguous_lines", "fields": ["text", "code"]},
        "ai_declaration": {"review_if_unverified": True, "source": "student_declaration"},
    }
    if analyzer_id not in configs:
        raise SubmissionError("unknown_analyzer", "analyzer_id", "Unknown analyzer")
    return hashlib.sha256(canonical_json(configs[analyzer_id]).encode("utf-8")).hexdigest()


def decode_report(raw, submission, context, analyzer_id):
    # RU: Восстанавливаем dataclass и проверяем отчёт на границе процесса.
    # EN: Rebuild dataclasses and validate the report at the process boundary.
    try:
        data = dict(raw)
        data["findings"] = tuple(
            Finding(**{**f, "evidence": tuple(Evidence(**e) for e in f["evidence"])})
            for f in data["findings"]
        )
        report = AnalysisReport(**data)
    except (TypeError, ValueError, KeyError) as error:
        raise SubmissionError("invalid_report", "report", "Invalid report structure") from error
    validate_report(report, submission, context, analyzer_id)
    if report.config_hash != analyzer_config_hash(analyzer_id, context):
        raise SubmissionError("invalid_report", "config_hash", "Configuration mismatch")
    return report


class ProcessAnalysis:
    """Single-use async operation for AsyncJobRunner.

    RU: Контрольные режимы нужны только для испытаний; исходный код не исполняется.
    EN: Fault modes are only for tests; submitted source code is never executed.
    """
    def __init__(self, submission, context, analyzer_id, *, test_mode="normal", delay=0):
        if test_mode not in ("normal", "error", "hang", "delay"):
            raise ValueError("Unknown test mode")
        if type(delay) not in (int, float) or not 0 <= delay <= 60:
            raise ValueError("delay must be between 0 and 60 seconds")
        analyzer_config_hash(analyzer_id, context)
        self.submission = submission
        self.context = context
        self.analyzer_id = analyzer_id
        self.test_mode = test_mode
        self.delay = delay
        self.started = asyncio.Event()
        self.process = None
        self._used = False

    async def _stop(self):
        if self.process is None:
            return
        if self.process.returncode is None:
            try:
                self.process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(self.process.wait(), 1)
            except TimeoutError:
                try:
                    self.process.kill()
                except ProcessLookupError:
                    pass
                await self.process.wait()
        else:
            await self.process.wait()

    async def __call__(self):
        if self._used:
            raise RuntimeError("Create a new operation for each attempt")
        self._used = True
        request = canonical_json({
            "submission": asdict(self.submission),
            "context": asdict(self.context),
            "analyzer_id": self.analyzer_id,
            "test_mode": self.test_mode,
            "delay": self.delay,
        }).encode("utf-8") + b"\n"
        # RU: Используем тот же Python и не запускаем shell.
        # EN: Use the same Python interpreter without invoking a shell.
        creation = asyncio.create_task(asyncio.create_subprocess_exec(
            sys.executable, "-m", "school_lab.analysis_child",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        ))
        try:
            try:
                self.process = await asyncio.shield(creation)
            except asyncio.CancelledError:
                # RU: Не теряем процесс, если отмена пришла во время запуска.
                # EN: Retain ownership if cancellation arrives during process creation.
                self.process = await creation
                raise
            self.process.stdin.write(request)
            await self.process.stdin.drain()
            self.process.stdin.close()
            marker = await self.process.stdout.readline()
            if marker != b"READY\n":
                raise SubmissionError("worker_error", "analysis", "Worker did not initialize")
            self.started.set()
            output, _stderr = await self.process.communicate()
            if self.process.returncode != 0:
                raise SubmissionError("worker_error", "analysis", "Worker process failed")
            response = decode_json(output.decode("utf-8"))
            if not isinstance(response, dict):
                raise SubmissionError("invalid_report", "report", "Invalid worker response")
            if "error" in response:
                code = response["error"]
                if not isinstance(code, str):
                    code = "worker_error"
                raise SubmissionError(code, "analysis", "Analyzer failed in worker process")
            return decode_report(response.get("report"), self.submission,
                                 self.context, self.analyzer_id)
        finally:
            # RU: Освобождаем слот только после завершения дочернего процесса.
            # EN: Release the slot only after the child process has exited.
            cleanup = asyncio.create_task(self._stop())
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                await asyncio.shield(cleanup)
                raise
