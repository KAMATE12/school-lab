"""RU: Повторы и безопасная диагностика. EN: Retries and safe diagnostics."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Callable, TypeVar

from school_lab.errors import SubmissionError

T = TypeVar("T")
TRANSIENT_CODES = frozenset({"dependency_unavailable", "database_busy", "temporary_io", "timeout"})
LOG_FIELDS = frozenset({"correlation_id", "job_id", "attempt_no", "status",
                        "duration_ms", "error_code", "analyzer_version"})


def is_transient(error: SubmissionError) -> bool:
    """RU: Классифицируем только явно известные временные ошибки.
    EN: Classify only explicitly known temporary failures as transient.
    """
    return error.code in TRANSIENT_CODES


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay: float = 0.05
    max_delay: float = 1.0
    jitter_ratio: float = 0.2

    def __post_init__(self):
        if type(self.max_attempts) is not int or self.max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")
        if self.base_delay < 0 or self.max_delay < self.base_delay:
            raise ValueError("delay bounds are invalid")
        if not 0 <= self.jitter_ratio <= 1:
            raise ValueError("jitter_ratio must be between 0 and 1")

    def delay_for(self, failed_attempt: int, random_value: float) -> float:
        if type(failed_attempt) is not int or failed_attempt < 1:
            raise ValueError("failed_attempt must be a positive integer")
        if not 0 <= random_value <= 1:
            raise ValueError("random_value must be between 0 and 1")
        base = min(self.max_delay, self.base_delay * (2 ** (failed_attempt - 1)))
        jittered = base * (1 + self.jitter_ratio * (2 * random_value - 1))
        return min(self.max_delay, max(0.0, jittered))


def run_with_retry(
    operation: Callable[[int], T],
    policy: RetryPolicy,
    *,
    sleep: Callable[[float], None] = time.sleep,
    random_value: Callable[[], float],
) -> tuple[T, int]:
    """Return the value and attempts used; never retries permanent errors."""
    for attempt in range(1, policy.max_attempts + 1):
        try:
            return operation(attempt), attempt
        except SubmissionError as error:
            if not is_transient(error) or attempt == policy.max_attempts:
                raise
            sleep(policy.delay_for(attempt, random_value()))
    raise AssertionError("unreachable")


def safe_log_record(**fields) -> str:
    """Serialize only approved diagnostic fields; payloads/secrets are excluded."""
    extra = set(fields) - LOG_FIELDS
    if extra:
        raise ValueError(f"unsupported log fields: {sorted(extra)}")
    required = {"correlation_id", "job_id", "attempt_no", "status",
                "duration_ms", "error_code", "analyzer_version"}
    missing = required - set(fields)
    if missing:
        raise ValueError(f"missing log fields: {sorted(missing)}")
    if "code" in fields or "token" in fields or "secret" in fields:
        raise ValueError("sensitive fields are not allowed")
    return json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
