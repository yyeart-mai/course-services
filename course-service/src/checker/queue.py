from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.check_jobs import claim_next_job as claim_job_use_case
from src.application.check_jobs import finish_failure as finish_failure_use_case
from src.application.check_jobs import finish_success as finish_success_use_case
from src.application.check_jobs import recover_expired_jobs as recover_expired_use_case
from src.checker.client import to_check_completion
from src.checker.schemas import CheckResult
from src.infrastructure.uow import SqlAlchemyUnitOfWork


async def claim_next_job(
    sessions: async_sessionmaker[AsyncSession],
    lease_seconds: float,
) -> tuple[UUID, int, UUID, str] | None:
    claimed = await claim_job_use_case(
        lambda: SqlAlchemyUnitOfWork(sessions),
        lease_seconds,
        now=datetime.now(timezone.utc),
    )
    if claimed is None:
        return None

    return (
        claimed.job_id,
        claimed.attempt,
        claimed.submission_id,
        claimed.repository_url,
    )


async def finish_success(
    sessions: async_sessionmaker[AsyncSession],
    job_id: UUID,
    claim_attempt: int,
    result: CheckResult,
) -> bool:
    return await finish_success_use_case(
        lambda: SqlAlchemyUnitOfWork(sessions),
        job_id,
        claim_attempt,
        to_check_completion(result),
    )


# Preserve the worker adapter's explicit failure inputs.
# pylint: disable-next=too-many-arguments
async def finish_failure(
    sessions: async_sessionmaker[AsyncSession],
    job_id: UUID,
    claim_attempt: int,
    *,
    error_code: str,
    retryable: bool,
    max_attempts: int,
) -> bool:
    return await finish_failure_use_case(
        lambda: SqlAlchemyUnitOfWork(sessions),
        job_id,
        claim_attempt,
        error_code=error_code,
        retryable=retryable,
        max_attempts=max_attempts,
        now=datetime.now(timezone.utc),
    )


async def recover_expired_jobs(
    sessions: async_sessionmaker[AsyncSession],
    max_attempts: int,
) -> int:
    return await recover_expired_use_case(
        lambda: SqlAlchemyUnitOfWork(sessions),
        max_attempts,
        now=datetime.now(timezone.utc),
    )
