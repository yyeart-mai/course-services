from collections.abc import Callable
from datetime import datetime

from src.application.check_jobs import finish_failure, finish_success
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
) -> None:
    try:
        result = await checker.check(claimed.submission_id, claimed.repository_url)

        try:
            await finish_success(uow_factory, claimed.job_id, claimed.attempt, result)
        except ValueError as e:
            raise CheckerFailure("INVALID_CHECKER_RESPONSE", retryable=False) from e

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
