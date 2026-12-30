from time import time
from uuid import UUID

from pydantic import TypeAdapter, ValidationError
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from src.core.config import Settings
from src.domain.assignments import AssignmentPage
from src.domain.courses import Course

COURSE = TypeAdapter(Course)
PAGE = TypeAdapter(AssignmentPage)
TTL = 300


def create_redis(settings: Settings) -> Redis:
    return Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=0.5,
        socket_timeout=0.5,
        retry=Retry(NoBackoff(), 0),
    )


async def retry_after(redis: Redis, user_id: UUID, limit: int) -> int:
    minute, second = divmod(int(time()), 60)
    key = f"rate:{user_id}:{minute}"

    try:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, 60)
            count, _ = await pipe.execute()
    except RedisError:
        return 0

    return 60 - second if count > limit else 0


def course_key(course_id: UUID) -> str:
    return f"course:{course_id}"


def assignments_key(course_id: UUID) -> str:
    return f"assignments:{course_id}"


class RedisCatalog:
    def __init__(self, redis: Redis, *, raise_on_write_error: bool = False) -> None:
        self.redis = redis
        self.raise_on_write_error = raise_on_write_error

    async def has_page(self, course_id: UUID) -> bool:
        return bool(await self.redis.exists(assignments_key(course_id)))

    async def _read[T](self, key: str, adapter: TypeAdapter[T]) -> T | None:
        try:
            raw = await self.redis.get(key)
            return adapter.validate_json(raw) if raw is not None else None
        except RedisError, ValidationError:
            return None

    async def get_course(self, course_id: UUID) -> Course | None:
        return await self._read(course_key(course_id), COURSE)

    async def get_page(self, course_id: UUID) -> AssignmentPage | None:
        return await self._read(assignments_key(course_id), PAGE)

    async def _store(self, key: str, data: bytes) -> None:
        try:
            await self.redis.set(key, data, ex=TTL, nx=True)
        except RedisError:
            if self.raise_on_write_error:
                raise

    async def set_course(self, course: Course) -> None:
        await self._store(course_key(course.id), COURSE.dump_json(course))

    async def set_page(self, course_id: UUID, page: AssignmentPage) -> None:
        await self._store(assignments_key(course_id), PAGE.dump_json(page))

    async def invalidate_course(
        self, course_id: UUID, *, deleted: bool = False
    ) -> None:
        keys = [course_key(course_id)]
        if deleted:
            keys.append(assignments_key(course_id))
        await self._invalidate(*keys)

    async def invalidate_page(self, course_id: UUID) -> None:
        await self._invalidate(assignments_key(course_id))

    async def _invalidate(self, *keys: str) -> None:
        try:
            await self.redis.delete(*keys)
        except RedisError:
            pass
