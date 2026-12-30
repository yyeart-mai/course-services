import asyncio
from datetime import datetime, timezone
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.checker import process_claimed_job as process_claimed_use_case
from src.application.errors import CheckerFailure
from src.checker.circuit_breaker import CircuitBreaker
from src.checker.client import HttpChecker
from src.checker.queue import claim_next_job
from src.core.config import Settings
from src.core.database import create_database
from src.domain.check_jobs import ClaimedJob
from src.infrastructure.uow import SqlAlchemyUnitOfWork


async def process_job(
    claimed: tuple[UUID, int, UUID, str],
    sessions: async_sessionmaker[AsyncSession],
    client: httpx.AsyncClient,
    settings: Settings,
) -> CheckerFailure | None:
    checker = HttpChecker(
        client, str(settings.checker_url), settings.checker_timeout_seconds
    )

    return await process_claimed_use_case(
        lambda: SqlAlchemyUnitOfWork(sessions),
        checker,
        ClaimedJob(*claimed),
        max_attempts=settings.checker_max_attempts,
        now=lambda: datetime.now(timezone.utc),
    )


class CheckWorker:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.engine, self.sessions = create_database(settings.database_url)
        self.client = httpx.AsyncClient(timeout=settings.checker_timeout_seconds)
        self.slots = asyncio.Semaphore(settings.checker_max_concurrency)
        self.cb = CircuitBreaker(
            settings.checker_cb_failure_threshold, settings.checker_cb_recovery_seconds
        )

    async def close(self) -> None:
        await self.client.aclose()
        await self.engine.dispose()

    async def dispatch(self) -> None:
        async with asyncio.TaskGroup() as tasks:
            for _ in range(self.settings.checker_max_concurrency):
                if self.slots.locked():
                    break

                await self.slots.acquire()

                generation = self.cb.try_acquire()
                if generation is None:
                    self.slots.release()
                    break

                try:
                    claimed = await claim_next_job(
                        self.sessions, self.settings.worker_lease_seconds
                    )

                except BaseException:
                    self.cb.release(generation)
                    self.slots.release()
                    raise

                if claimed is None:
                    self.cb.release(generation)
                    self.slots.release()
                    break

                tasks.create_task(self._send(claimed, generation))

    async def _send(
        self, claimed: tuple[UUID, int, UUID, str], generation: int
    ) -> None:
        try:
            error = await process_job(
                claimed, self.sessions, self.client, self.settings
            )
            if error is not None and error.retryable:
                self.cb.record_failure(generation)
            else:
                self.cb.record_success(generation)

        finally:
            self.cb.release(generation)
            self.slots.release()
