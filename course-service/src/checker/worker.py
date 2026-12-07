import asyncio
from datetime import datetime, timezone
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.checker import process_claimed_job as process_claimed_use_case
from src.checker.client import HttpChecker
from src.checker.queue import (
    claim_next_job,
    recover_expired_jobs,
)
from src.core.config import Settings, get_settings
from src.core.database import create_database
from src.domain.check_jobs import ClaimedJob
from src.infrastructure.uow import SqlAlchemyUnitOfWork


async def process_job(
    claimed: tuple[UUID, int, UUID, str],
    sessions: async_sessionmaker[AsyncSession],
    client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    checker = HttpChecker(
        client, str(settings.checker_url), settings.checker_timeout_seconds
    )

    await process_claimed_use_case(
        lambda: SqlAlchemyUnitOfWork(sessions),
        checker,
        ClaimedJob(*claimed),
        max_attempts=settings.checker_max_attempts,
        now=lambda: datetime.now(timezone.utc),
    )


async def _process_and_release(
    claimed: tuple[UUID, int, UUID, str],
    sessions: async_sessionmaker[AsyncSession],
    client: httpx.AsyncClient,
    settings: Settings,
    slots: asyncio.Semaphore,
) -> None:
    try:
        await process_job(claimed, sessions, client, settings)

    finally:
        slots.release()


async def run_worker() -> None:
    settings = get_settings()
    engine, sessions = create_database(settings.database_url)
    slots = asyncio.Semaphore(settings.checker_max_concurrency)

    try:
        async with httpx.AsyncClient(
            timeout=settings.checker_timeout_seconds
        ) as client:
            async with asyncio.TaskGroup() as tasks:
                while True:
                    await recover_expired_jobs(sessions, settings.checker_max_attempts)

                    await slots.acquire()
                    try:
                        claimed = await claim_next_job(
                            sessions,
                            settings.worker_lease_seconds,
                        )
                    except BaseException:
                        slots.release()
                        raise

                    if claimed is None:
                        slots.release()
                        await asyncio.sleep(settings.worker_poll_interval_seconds)
                        continue

                    tasks.create_task(
                        _process_and_release(
                            claimed,
                            sessions,
                            client,
                            settings,
                            slots,
                        )
                    )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(run_worker())

    except KeyboardInterrupt:
        ...
