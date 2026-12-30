from typing import Annotated

from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy.exc import OperationalError
from taskiq import (
    Context,
    SimpleRetryMiddleware,
    TaskiqDepends,
    TaskiqEvents,
    TaskiqScheduler,
    TaskiqState,
)
from taskiq.schedule_sources import LabelScheduleSource
from taskiq_redis import ListQueueBroker

from src.application.catalog import warm_catalog
from src.checker import queue
from src.checker.worker import CheckWorker
from src.core.config import get_settings
from src.infrastructure.redis_store import RedisCatalog, create_redis
from src.infrastructure.uow import SqlAlchemyUnitOfWork

TaskContext = Annotated[Context, TaskiqDepends()]
settings = get_settings()
broker = ListQueueBroker(settings.broker_url, socket_timeout=None).with_middlewares(
    SimpleRetryMiddleware(
        types_of_exceptions=(
            RedisConnectionError,
            RedisTimeoutError,
            OperationalError,
            OSError,
        )
    )
)
scheduler = TaskiqScheduler(broker, sources=[LabelScheduleSource(broker)])


@broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def startup(state: TaskiqState) -> None:
    state.checker = CheckWorker(settings)
    state.redis = create_redis(settings)


@broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)
async def shutdown(state: TaskiqState) -> None:
    await state.redis.aclose()
    await state.checker.close()


@broker.task(schedule=[{"interval": settings.worker_poll_interval_seconds}])
async def process_pending_checks(context: TaskContext) -> None:
    await context.state.checker.dispatch()


@broker.task(schedule=[{"interval": 5}])
async def recover_expired_jobs(context: TaskContext) -> None:
    await queue.recover_expired_jobs(
        context.state.checker.sessions, settings.checker_max_attempts
    )


@broker.task(schedule=[{"interval": 300}], retry_on_error=True, max_retries=3)
async def warm_cache(context: TaskContext) -> None:
    if not settings.cache_enabled:
        return

    await warm_catalog(
        lambda: SqlAlchemyUnitOfWork(context.state.checker.sessions),
        RedisCatalog(context.state.redis, raise_on_write_error=True),
    )
