from collections.abc import Callable
from datetime import datetime

from src.application.check_jobs import finish_failure
from src.application.errors import CheckerFailure
from src.application.ports import Checker, UnitOfWorkFactory
from src.domain.check_jobs import ClaimedJob


async def process_claimed_job(
    uow_factory: UnitOfWorkFactory,
    checker: Checker,
    claimed: ClaimedJob,
    *,
    max_attempts: int,
    now: Callable[[], datetime],
) -> CheckerFailure | None:
    try:
        await checker.check(
            claimed.job_id, claimed.submission_id, claimed.repository_url
        )
        return None

    except CheckerFailure as e:
        await finish_failure(
            uow_factory,
            claimed.job_id,
            claimed.attempt,
            error_code=e.code,
            retryable=e.retryable,
            max_attempts=max_attempts,
            now=now(),
        )
        return e
