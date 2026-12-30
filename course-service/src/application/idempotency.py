import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

from src.application.errors import ApplicationError


@dataclass(frozen=True)
class CreatedResponse:

    status: int
    body: dict[str, Any]
    location: str


def request_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class IdempotencyScope:
    user_id: UUID
    method: str
    path: str
    key: UUID


@dataclass
class StoredResponse:
    request_hash: str
    response: CreatedResponse


if TYPE_CHECKING:
    from src.application.ports import IdempotencyRepository


async def find_replay(
    repository: "IdempotencyRepository",
    scope: IdempotencyScope,
    body_hash: str,
) -> CreatedResponse | None:
    await repository.lock(scope)

    record = await repository.get(scope)
    if record is not None:
        if body_hash == record.request_hash:
            return record.response
        raise ApplicationError(
            "IDEMPOTENCY_KEY_CONFLICT", "Key was used with another request body"
        )

    return None
