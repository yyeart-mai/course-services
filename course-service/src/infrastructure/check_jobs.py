from collections.abc import Sequence
from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.core import models
from src.domain.check_jobs import CheckJob


def to_domain(orm: models.CheckJob) -> CheckJob:
    return CheckJob(orm.id, orm.submission_id, orm.attempts, orm.status, orm.last_error)


class SqlAlchemyCheckJobOutbox:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def enqueue(self, submission_id: UUID) -> None:
        check_job = models.CheckJob(
            submission_id=submission_id,
            status="PENDING",
        )

        self.session.add(check_job)

        await self.session.flush()
        await self.session.refresh(check_job)

    async def lock_next_pending(self, now: datetime) -> CheckJob | None:
        job = await self.session.scalar(
            select(models.CheckJob)
            .where(
                models.CheckJob.status == "PENDING",
                models.CheckJob.next_run_at <= now,
            )
            .order_by(
                models.CheckJob.next_run_at,
                models.CheckJob.id,
            )
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            return None

        return to_domain(job)

    async def mark_running(
        self, job_id: UUID, *, attempt: int, leased_until: datetime
    ) -> None:
        job = await self.session.get(models.CheckJob, job_id)
        if job is None:
            raise RuntimeError(f"Check job with id {job_id} not found")

        job.status = "RUNNING"
        job.attempts = attempt
        job.leased_until = leased_until

        await self.session.flush()
        await self.session.refresh(job)

    async def lock_expired(self, now: datetime) -> list[CheckJob]:
        jobs = await self.session.scalars(
            select(models.CheckJob)
            .where(
                models.CheckJob.status == "RUNNING",
                models.CheckJob.leased_until <= now,
            )
            .with_for_update(skip_locked=True)
        )

        return [to_domain(job) for job in jobs]

    async def record_failure(
        self,
        job_id: UUID,
        *,
        status: Literal["PENDING", "FAILED"],
        last_error: str,
        next_run_at: datetime | None = None,
    ) -> None:
        job = await self.session.get(models.CheckJob, job_id)
        if job is None:
            raise RuntimeError(f"Check job with id {job_id} not found")

        job.status = status
        job.last_error = last_error
        job.leased_until = None
        if next_run_at is not None:
            job.next_run_at = next_run_at

        await self.session.flush()
        await self.session.refresh(job)

    async def get(self, job_id: UUID, *, lock: bool = False) -> CheckJob | None:
        job = await self.session.get(models.CheckJob, job_id, with_for_update=lock)
        if job is None:
            return None

        return to_domain(job)

    async def mark_done(self, job_id: UUID) -> None:
        job = await self.session.get(models.CheckJob, job_id)
        if job is None:
            raise RuntimeError(f"Check job with id {job_id} not found")

        job.status = "DONE"
        job.leased_until = None
        job.last_error = None

        await self.session.flush()
        await self.session.refresh(job)

    async def record_failure_many(
        self,
        job_ids: Sequence[UUID],
        *,
        status: Literal["PENDING", "FAILED"],
        last_error: str,
        next_run_at: datetime | None = None,
    ) -> None:
        if not job_ids:
            return

        statement = (
            update(models.CheckJob)
            .where(models.CheckJob.id.in_(job_ids))
            .values(
                status=status,
                last_error=last_error,
                leased_until=None,
            )
        )

        if next_run_at is not None:
            statement = statement.values(next_run_at=next_run_at)

        statement = statement.returning(models.CheckJob.id)

        updated_ids = set(await self.session.scalars(statement))
        missing_ids = set(job_ids) - updated_ids

        if missing_ids:
            raise RuntimeError(f"Check jobs not found: {missing_ids}")
