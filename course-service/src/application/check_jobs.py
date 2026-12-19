from datetime import datetime, timedelta
from uuid import UUID

from src.application.errors import ApplicationError, is_retryable_http_status
from src.application.ports import UnitOfWork, UnitOfWorkFactory
from src.domain.check_jobs import CheckCompletion, CheckJob, ClaimedJob


async def claim_next_job(
    uow_factory: UnitOfWorkFactory,
    lease_seconds: float,
    *,
    now: datetime,
) -> ClaimedJob | None:
    async with uow_factory() as uow:
        job = await uow.check_jobs.lock_next_pending(now)
        if job is None:
            return None

        submission = await uow.submissions.get(job.submission_id)
        if submission is None:
            raise RuntimeError(f"Submission with id {job.submission_id} not found")

        attempt = job.attempts + 1
        leased_until = now + timedelta(seconds=lease_seconds)

        await uow.check_jobs.mark_running(
            job.id, attempt=attempt, leased_until=leased_until
        )
        await uow.submissions.set_status(submission.id, "PROCESSING")

        await uow.commit()

        return ClaimedJob(job.id, attempt, submission.id, submission.repository_url)


async def recover_expired_jobs(
    uow_factory: UnitOfWorkFactory,
    max_attempts: int,
    *,
    now: datetime,
) -> int:
    async with uow_factory() as uow:
        jobs = await uow.check_jobs.lock_expired(now)

        pending_job_ids: list[UUID] = []
        pending_submission_ids: list[UUID] = []
        failed_job_ids: list[UUID] = []
        failed_submission_ids: list[UUID] = []

        for job in jobs:
            if job.attempts < max_attempts:
                pending_job_ids.append(job.id)
                pending_submission_ids.append(job.submission_id)
            else:
                failed_job_ids.append(job.id)
                failed_submission_ids.append(job.submission_id)

        await uow.check_jobs.record_failure_many(
            pending_job_ids,
            status="PENDING",
            last_error="LEASE_EXPIRED",
            next_run_at=now,
        )
        await uow.submissions.set_status_many(pending_submission_ids, "SUBMITTED")

        await uow.check_jobs.record_failure_many(
            failed_job_ids, status="FAILED", last_error="LEASE_EXPIRED"
        )
        await uow.submissions.set_status_many(failed_submission_ids, "FAILED")

        await uow.commit()

        return len(jobs)


# pylint: disable-next=too-many-arguments
async def finish_failure(
    uow_factory: UnitOfWorkFactory,
    job_id: UUID,
    claim_attempt: int,
    *,
    error_code: str,
    retryable: bool,
    max_attempts: int,
    now: datetime,
) -> bool:
    async with uow_factory() as uow:
        job = await uow.check_jobs.get(job_id, lock=True)
        if job is None or job.status != "RUNNING" or job.attempts != claim_attempt:
            return False

        submission = await uow.submissions.get(job.submission_id, lock=True)
        if submission is None:
            raise RuntimeError(f"Submission with id {job.submission_id} not found")

        if retryable and job.attempts < max_attempts:
            await uow.check_jobs.record_failure(
                job.id,
                status="PENDING",
                last_error=error_code,
                next_run_at=now + timedelta(seconds=2 ** (job.attempts - 1)),
            )
            await uow.submissions.set_status(job.submission_id, "SUBMITTED")

        else:
            await uow.check_jobs.record_failure(
                job.id,
                status="FAILED",
                last_error=error_code,
            )
            await uow.submissions.set_status(job.submission_id, "FAILED")

        await uow.commit()

        return True


async def _save_check_result(
    uow: UnitOfWork,
    job: CheckJob,
    result: CheckCompletion,
) -> None:
    submission = await uow.submissions.get(job.submission_id, lock=True)
    if submission is None:
        raise RuntimeError(f"Submission with id {job.submission_id} not found")

    if result.review is not None:
        review = await uow.reviews.get_by_submission_id(submission.id, lock=True)
        if review is None:
            await uow.reviews.save_auto(submission.id, result.review)
        elif review.type == "auto":
            await uow.reviews.save_auto(
                submission.id, result.review, review_id=review.id
            )

    await uow.submissions.add_artifacts(submission.id, result.artifacts)

    await uow.submissions.set_status(submission.id, "COMPLETED")

    await uow.check_jobs.mark_done(job.id)


async def finish_success(
    uow_factory: UnitOfWorkFactory,
    job_id: UUID,
    claim_attempt: int,
    result: CheckCompletion,
) -> bool:
    async with uow_factory() as uow:
        job = await uow.check_jobs.get(job_id, lock=True)
        if job is None or job.status != "RUNNING" or job.attempts != claim_attempt:
            return False

        if job.submission_id != result.submission_id:
            raise ValueError("Checker returned another submission_id")

        await _save_check_result(uow, job, result)

        await uow.commit()

        return True


def is_retryable_error(error: str | None) -> bool:
    if error in ("TIMEOUT", "NETWORK_ERROR", "LEASE_EXPIRED"):
        return True
    if error is None or not error.startswith("UPSTREAM_"):
        return False
    status = error.removeprefix("UPSTREAM_")
    return (
        status.isascii()
        and status.isdecimal()
        and is_retryable_http_status(int(status))
    )


async def complete_check(
    uow_factory: UnitOfWorkFactory,
    job_id: UUID,
    result: CheckCompletion,
) -> None:
    async with uow_factory() as uow:
        job = await uow.check_jobs.get(job_id, lock=True)
        if job is None:
            raise ApplicationError(
                "CHECK_JOB_NOT_FOUND", f"Check job with id {job_id} not found"
            )

        if job.submission_id != result.submission_id:
            raise ApplicationError("SUBMISSION_ID_CONFLICT", "Submission id conflict")

        if job.status == "DONE":
            return

        if not (
            job.status == "RUNNING"
            or (job.status == "PENDING" and job.attempts > 0)
            or (job.status == "FAILED" and is_retryable_error(job.last_error))
        ):
            raise ApplicationError("CHECK_JOB_STATE_CONFLICT", "Bad transition")

        await _save_check_result(uow, job, result)

        await uow.commit()
