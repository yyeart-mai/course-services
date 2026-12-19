from unittest.mock import create_autospec
from uuid import uuid4

import pytest

from src.application.errors import ApplicationError
from src.application.idempotency import (
    CreatedResponse,
    IdempotencyScope,
    StoredResponse,
    find_replay,
    request_hash,
)
from src.application.ports import IdempotencyRepository

pytestmark = pytest.mark.unit


@pytest.fixture
def repository():
    repository = create_autospec(IdempotencyRepository, instance=True)
    repository.get.return_value = None
    return repository


@pytest.fixture
def scope():
    return IdempotencyScope(uuid4(), "POST", "/api/v1/courses", uuid4())


def test_hash_ignores_json_key_order():
    first = {"title": "Python", "metadata": {"a": 1, "b": 2}}
    second = {"metadata": {"b": 2, "a": 1}, "title": "Python"}

    assert request_hash(first) == request_hash(second)


def test_hash_changes_when_payload_changes():
    assert request_hash({"title": "Python"}) != request_hash({"title": "Go"})


def test_hash_preserves_array_order():
    assert request_hash({"values": [1, 2]}) != request_hash({"values": [2, 1]})


@pytest.mark.asyncio
async def test_unused_key_has_no_replay(repository, scope):
    assert await find_replay(repository, scope, request_hash({})) is None
    repository.lock.assert_awaited_once_with(scope)
    repository.get.assert_awaited_once_with(scope)


@pytest.mark.asyncio
async def test_identical_request_returns_stored_response(repository, scope):
    body_hash = request_hash({"title": "Python"})
    response = CreatedResponse(201, {"id": "course"}, "/api/v1/courses/course")
    repository.get.return_value = StoredResponse(body_hash, response)

    assert await find_replay(repository, scope, body_hash) == response
    repository.lock.assert_awaited_once_with(scope)


@pytest.mark.asyncio
async def test_reusing_key_with_different_payload_is_conflict(repository, scope):
    response = CreatedResponse(201, {"id": "course"}, "/api/v1/courses/course")
    repository.get.return_value = StoredResponse(
        request_hash({"title": "Python"}), response
    )

    with pytest.raises(ApplicationError) as error:
        await find_replay(repository, scope, request_hash({"title": "Go"}))

    assert error.value.code == "IDEMPOTENCY_KEY_CONFLICT"
