from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import MagicMock, create_autospec
from uuid import uuid4

import pytest

from src.application.check_jobs import (
    claim_next_job,
    complete_check,
    finish_failure,
    recover_expired_jobs,
)
from src.application.ports import (
    CheckJobOutbox,
    ReviewRepository,
    SubmissionRepository,
    UnitOfWork,
)
from src.domain.check_jobs import CheckCompletion, CheckJob, ClaimedJob
from src.domain.reviews import Review, ReviewValues
from src.domain.submissions import Submission

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


@pytest.fixture
def now():
    return datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def submission(now):
    return Submission(
        id=uuid4(),
        assignment_id=uuid4(),
        student_id=uuid4(),
        repository_url="https://example.com/repository",
        status="PROCESSING",
        submitted_at=now,
        created_at=now,
        updated_at=now,
    )


@pytest.fixture
def job(submission):
    return CheckJob(uuid4(), submission.id, attempts=1, status="RUNNING")


@pytest.fixture
def uow(submission, job):
    uow = MagicMock(spec=UnitOfWork)
    uow.__aenter__.return_value = uow
    uow.check_jobs = create_autospec(CheckJobOutbox, instance=True)
    uow.submissions = create_autospec(SubmissionRepository, instance=True)
    uow.reviews = create_autospec(ReviewRepository, instance=True)
    uow.check_jobs.get.return_value = job
    uow.submissions.get.return_value = submission
    uow.reviews.get_by_submission_id.return_value = None
    return uow


async def test_claim_pending_job_increases_attempt_and_sets_lease(uow, job, now):
    job.status = "PENDING"
    uow.check_jobs.lock_next_pending.return_value = job

    claimed = await claim_next_job(lambda: uow, 30, now=now)

    assert claimed == ClaimedJob(
        job.id, 2, job.submission_id, "https://example.com/repository"
    )
    uow.check_jobs.mark_running.assert_awaited_once_with(
        job.id, attempt=2, leased_until=now + timedelta(seconds=30)
    )
    uow.submissions.set_status.assert_awaited_once_with(job.submission_id, "PROCESSING")
    uow.commit.assert_awaited_once()


async def test_retryable_failure_schedules_retry_with_backoff(uow, job, now):
    job.attempts = 2

    applied = await finish_failure(
        lambda: uow,
        job.id,
        2,
        error_code="TIMEOUT",
        retryable=True,
        max_attempts=3,
        now=now,
    )

    assert applied is True
    uow.check_jobs.record_failure.assert_awaited_once_with(
        job.id,
        status="PENDING",
        last_error="TIMEOUT",
        next_run_at=now + timedelta(seconds=2),
    )
    uow.submissions.set_status.assert_awaited_once_with(job.submission_id, "SUBMITTED")
    uow.commit.assert_awaited_once()


async def test_retry_limit_marks_job_and_submission_failed(uow, job, now):
    job.attempts = 3

    assert await finish_failure(
        lambda: uow,
        job.id,
        3,
        error_code="TIMEOUT",
        retryable=True,
        max_attempts=3,
        now=now,
    )

    uow.check_jobs.record_failure.assert_awaited_once_with(
        job.id, status="FAILED", last_error="TIMEOUT"
    )
    uow.submissions.set_status.assert_awaited_once_with(job.submission_id, "FAILED")
    uow.commit.assert_awaited_once()


async def test_permanent_failure_is_not_retried(uow, job, now):
    assert await finish_failure(
        lambda: uow,
        job.id,
        1,
        error_code="UPSTREAM_400",
        retryable=False,
        max_attempts=3,
        now=now,
    )

    uow.check_jobs.record_failure.assert_awaited_once_with(
        job.id, status="FAILED", last_error="UPSTREAM_400"
    )
    uow.submissions.set_status.assert_awaited_once_with(job.submission_id, "FAILED")
    uow.commit.assert_awaited_once()


async def test_stale_attempt_cannot_change_job_state(uow, job, now):
    job.attempts = 2

    applied = await finish_failure(
        lambda: uow,
        job.id,
        1,
        error_code="TIMEOUT",
        retryable=True,
        max_attempts=3,
        now=now,
    )

    assert applied is False
    uow.check_jobs.record_failure.assert_not_awaited()
    uow.submissions.set_status.assert_not_awaited()
    uow.commit.assert_not_awaited()


async def test_recover_expired_jobs_respects_attempt_limit(uow, job, now):
    exhausted = CheckJob(uuid4(), uuid4(), attempts=3, status="RUNNING")
    uow.check_jobs.lock_expired.return_value = [job, exhausted]

    assert await recover_expired_jobs(lambda: uow, 3, now=now) == 2

    uow.check_jobs.record_failure_many.assert_any_await(
        [job.id], status="PENDING", last_error="LEASE_EXPIRED", next_run_at=now
    )
    uow.check_jobs.record_failure_many.assert_any_await(
        [exhausted.id], status="FAILED", last_error="LEASE_EXPIRED"
    )
    uow.submissions.set_status_many.assert_any_await([job.submission_id], "SUBMITTED")
    uow.submissions.set_status_many.assert_any_await(
        [exhausted.submission_id], "FAILED"
    )
    uow.commit.assert_awaited_once()


async def test_duplicate_completion_does_not_save_result_twice(uow, job):
    job.status = "DONE"
    result = CheckCompletion(job.submission_id, "COMPLETED", None, [])

    await complete_check(lambda: uow, job.id, result)

    uow.submissions.get.assert_not_awaited()
    uow.check_jobs.mark_done.assert_not_awaited()
    uow.commit.assert_not_awaited()


async def test_automatic_completion_preserves_existing_manual_review(uow, job, now):
    uow.reviews.get_by_submission_id.return_value = Review(
        uuid4(),
        job.submission_id,
        "manual",
        "Teacher feedback",
        "PASSED",
        Decimal("8"),
        now,
        now,
    )
    result = CheckCompletion(
        job.submission_id,
        "COMPLETED",
        ReviewValues("Automatic feedback", Decimal("9"), "PASSED"),
        [],
    )

    await complete_check(lambda: uow, job.id, result)

    uow.reviews.save_auto.assert_not_awaited()
    uow.submissions.set_status.assert_awaited_once_with(job.submission_id, "COMPLETED")
    uow.check_jobs.mark_done.assert_awaited_once_with(job.id)
    uow.commit.assert_awaited_once()
