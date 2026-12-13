from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4


# RU: Определяем состояния задания.
# EN: Define the job states.
class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"


# RU: Перечисляем допустимые переходы между состояниями.
# EN: List the allowed transitions between states.
_ALLOWED_TRANSITIONS = {
    JobStatus.QUEUED: frozenset({
        JobStatus.RUNNING,
        JobStatus.CANCELLED,
    }),
    JobStatus.RUNNING: frozenset({
        JobStatus.SUCCEEDED,
        JobStatus.FAILED,
        JobStatus.CANCELLED,
        JobStatus.TIMED_OUT,
    }),
    JobStatus.SUCCEEDED: frozenset(),
    JobStatus.FAILED: frozenset(),
    JobStatus.CANCELLED: frozenset(),
    JobStatus.TIMED_OUT: frozenset(),
}


# RU: Возвращаем текущее время с часовым поясом UTC.
# EN: Return the current time with the UTC time zone.
def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# RU: Храним неизменяемый снимок состояния задания.
# EN: Store an immutable snapshot of a job's state.
@dataclass(frozen=True)
class AnalysisJob:
    job_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    config_hash: str
    status: JobStatus
    attempt_no: int
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


# RU: Создаём задание, которое ещё не выполняется.
# EN: Create a job that is not running yet.
def create_job(
    submission_id: str,
    submission_hash: str,
    analyzer_id: str,
    config_hash: str,
    *,
    attempt_no: int = 1,
) -> AnalysisJob:
    # RU: Проверяем обязательные идентификаторы и отпечатки.
    # EN: Check required identifiers and fingerprints.
    values = {
        "submission_id": submission_id,
        "submission_hash": submission_hash,
        "analyzer_id": analyzer_id,
        "config_hash": config_hash,
    }

    for field, value in values.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"{field}: требуется непустая строка / "
                "a non-empty string is required"
            )

    # RU: bool не допускается как номер попытки.
    # EN: A boolean is not accepted as an attempt number.
    if type(attempt_no) is not int or attempt_no < 1:
        raise ValueError(
            "Номер попытки должен быть положительным целым числом / "
            "The attempt number must be a positive integer"
        )

    now = utc_now()

    return AnalysisJob(
        job_id=str(uuid4()),
        submission_id=submission_id,
        submission_hash=submission_hash,
        analyzer_id=analyzer_id,
        config_hash=config_hash,
        status=JobStatus.QUEUED,
        attempt_no=attempt_no,
        created_at=now,
        updated_at=now,
    )


# RU: Проверяем переход и возвращаем новый снимок задания.
# EN: Validate a transition and return a new job snapshot.
def transition_job(
    job: AnalysisJob,
    target: JobStatus,
) -> AnalysisJob:
    if not isinstance(target, JobStatus):
        raise TypeError(
            "Ожидается JobStatus / A JobStatus is required"
        )

    if target not in _ALLOWED_TRANSITIONS[job.status]:
        raise ValueError(
            "Недопустимый переход / Invalid transition: "
            f"{job.status.value} -> {target.value}"
        )

    now = utc_now()

    # RU: При запуске записываем время начала.
    # EN: Record the start time when execution begins.
    if target is JobStatus.RUNNING:
        return replace(
            job,
            status=target,
            updated_at=now,
            started_at=now,
        )

    # RU: Остальные разрешённые переходы завершают попытку.
    # EN: The other allowed transitions finish the attempt.
    return replace(
        job,
        status=target,
        updated_at=now,
        finished_at=now,
    )