import hashlib

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.application.idempotency import (
    CreatedResponse,
    IdempotencyScope,
    StoredResponse,
)
from src.core import models


class SqlAlchemyIdempotencyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def lock(self, scope: IdempotencyScope) -> None:
        scope_text = f"{scope.user_id}:{scope.method}:{scope.path}:{scope.key}"

        lock_key = int.from_bytes(
            hashlib.sha256(scope_text.encode("utf-8")).digest()[:8],
            byteorder="big",
            signed=True,
        )

        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": lock_key},
        )

    async def get(self, scope: IdempotencyScope) -> StoredResponse | None:
        record = await self.session.scalar(
            select(models.IdempotencyRecord).where(
                models.IdempotencyRecord.user_id == scope.user_id,
                models.IdempotencyRecord.key == scope.key,
                models.IdempotencyRecord.path == scope.path,
                models.IdempotencyRecord.method == scope.method,
            )
        )

        if record is None:
            return None

        return StoredResponse(
            request_hash=record.request_hash,
            response=CreatedResponse(
                status=record.response_status,
                body=record.response_body,
                location=record.location,
            ),
        )

    async def add(self, scope: IdempotencyScope, result: StoredResponse) -> None:
        record = models.IdempotencyRecord(
            user_id=scope.user_id,
            method=scope.method,
            path=scope.path,
            key=scope.key,
            request_hash=result.request_hash,
            response_status=result.response.status,
            response_body=result.response.body,
            location=result.response.location,
        )

        self.session.add(record)
