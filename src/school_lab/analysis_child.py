"""Internal JSON worker. Never execute student source code."""
import sys
import time
from dataclasses import asdict

from school_lab.analysis_service import analyze_submission
from school_lab.assignments import parse_assignments
from school_lab.errors import SubmissionError
from school_lab.models import AnalysisContext
from school_lab.serialization import canonical_json
from school_lab.validation import decode_json, parse_submission


def main():
    try:
        raw = decode_json(sys.stdin.buffer.readline().decode("utf-8"))
        submission = parse_submission(raw["submission"])
        assignment_raw = raw["context"]["assignment"]
        assignment = parse_assignments([assignment_raw])[assignment_raw["assignment_id"]]
        context = AnalysisContext(assignment, tuple(
            parse_submission(s) for s in raw["context"]["submissions"]))
        # RU: Сигнал сообщает тесту, что дочерний процесс действительно готов.
        # EN: Tell the test that the child really reached the execution boundary.
        sys.stdout.buffer.write(b"READY\n")
        sys.stdout.buffer.flush()
        mode = raw.get("test_mode", "normal")
        if mode == "hang":
            # RU: Имитируем блокирующий sync-адаптер, не поддерживающий отмену.
            # EN: Simulate a blocking sync adapter that cannot cooperate with cancellation.
            while True:
                time.sleep(3600)
        if mode == "error":
            raise SubmissionError("adapter_error", "analysis", "Controlled failure")
        if mode == "delay":
            time.sleep(raw["delay"])
        report = analyze_submission(submission, context, raw["analyzer_id"])
        response = {"report": asdict(report)}
    except SubmissionError as error:
        response = {"error": error.code}
    except Exception:
        # RU: Не пересылаем исходный код или подробности внутренних исключений.
        # EN: Do not transmit source code or internal exception details.
        response = {"error": "worker_error"}
    sys.stdout.buffer.write((canonical_json(response) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
