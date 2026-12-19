import asyncio
import hmac
import socket
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncGenerator
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx
import jwt
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from src.checker.schemas import (
    AutoReviewResult,
    CheckCompletedWebhook,
)
from src.checker.worker import CheckWorker
from src.core.config import get_settings
from src.core.database import create_database
from src.core.models import CheckJob, Enrollment, User

pytestmark = pytest.mark.integration


@pytest.fixture
def api(test_database_url: str) -> Iterator[tuple[TestClient, dict[str, UUID]]]:
    ids = {role: uuid4() for role in ("admin", "professor", "student")}

    async def prepare() -> None:
        engine, sessions = create_database(test_database_url)
        try:
            async with engine.begin() as connection:
                await connection.execute(text("TRUNCATE TABLE users CASCADE"))
            async with sessions.begin() as session:
                for role, user_id in ids.items():
                    session.add(User(id=user_id, role=role))
        finally:
            await engine.dispose()

    asyncio.run(prepare())

    from src.main import app

    with TestClient(app) as client:
        yield client, ids


def auth(user_id: UUID, role: str) -> dict[str, str]:
    token = jwt.encode(
        {
            "sub": str(user_id),
            "role": role,
            "exp": datetime.now(timezone.utc) + timedelta(hours=1),
        },
        get_settings().jwt_secret.get_secret_value(),
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}"}


def create_course_body(teacher_id: UUID) -> dict[str, str]:
    return {
        "title": "Backend-разработка на Python",
        "description": "Учебный курс по проектированию HTTP API и разработке сервисов на Python.",
        "teacher_id": str(teacher_id),
    }


def create_assignment_body(course_id: UUID) -> dict[str, Any]:
    today = datetime.now(ZoneInfo("Europe/Moscow")).date().isoformat()
    return {
        "title": "Лабораторная работа",
        "description": "Реализовать HTTP API",
        "course_id": str(course_id),
        "date_start": today,
        "date_end": today,
    }


def post_headers(user_id: UUID, role: str) -> dict[str, str]:
    return {**auth(user_id, role), "Idempotency-Key": str(uuid4())}


def deliver_webhook(client: TestClient, body: bytes) -> httpx.Response:
    secret = get_settings().webhook_secret.get_secret_value().encode()
    signature = hmac.new(secret, body, "sha256").hexdigest()
    return client.post(
        "/webhooks/check-completed",
        content=body,
        headers={"X-Webhook-Signature": signature, "Content-Type": "application/json"},
    )


def prepare_submission(
    client: TestClient,
    ids: dict[str, UUID],
    database_url: str,
) -> tuple[UUID, UUID]:
    course = client.post(
        "/api/v1/courses",
        json=create_course_body(ids["professor"]),
        headers=post_headers(ids["admin"], "admin"),
    )
    assert course.status_code == 201
    course_id = UUID(course.json()["id"])

    active = client.patch(
        f"/api/v1/courses/{course_id}",
        json={"status": "ACTIVE"},
        headers=auth(ids["admin"], "admin"),
    )
    assert active.status_code == 200

    assignment = client.post(
        "/api/v1/assignments",
        json=create_assignment_body(course_id),
        headers=post_headers(ids["professor"], "professor"),
    )
    assert assignment.status_code == 201

    async def enroll() -> None:
        engine, sessions = create_database(database_url)
        try:
            async with sessions.begin() as session:
                session.add(Enrollment(student_id=ids["student"], course_id=course_id))
        finally:
            await engine.dispose()

    asyncio.run(enroll())
    return course_id, UUID(assignment.json()["id"])


def test_course_and_assignment_crud(api: tuple[TestClient, dict[str, UUID]]) -> None:
    client, ids = api
    course_response = client.post(
        "/api/v1/courses",
        json=create_course_body(ids["professor"]),
        headers=post_headers(ids["admin"], "admin"),
    )
    assert course_response.status_code == 201
    course_id = course_response.json()["id"]
    assert course_response.headers["location"] == f"/api/v1/courses/{course_id}"
    assert course_response.json()["status"] == "DRAFT"

    assert (
        client.get(
            f"/api/v1/courses/{course_id}", headers=auth(ids["professor"], "professor")
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/v1/courses", headers=auth(ids["professor"], "professor")
        ).json()["pagination"]["total"]
        == 1
    )

    updated_course = client.patch(
        f"/api/v1/courses/{course_id}",
        json={"status": "ACTIVE"},
        headers=auth(ids["professor"], "professor"),
    )
    assert updated_course.status_code == 200
    assert updated_course.json()["status"] == "ACTIVE"

    assignment_response = client.post(
        "/api/v1/assignments",
        json=create_assignment_body(UUID(course_id)),
        headers=post_headers(ids["professor"], "professor"),
    )
    assert assignment_response.status_code == 201
    assignment_id = assignment_response.json()["id"]
    assert assignment_response.headers["location"] == (
        f"/api/v1/assignments/{assignment_id}"
    )
    assert assignment_response.json()["attempts_limit"] == 3

    assert (
        client.get(
            f"/api/v1/assignments/{assignment_id}",
            headers=auth(ids["admin"], "admin"),
        ).status_code
        == 200
    )
    assignment_page = client.get(
        "/api/v1/assignments",
        params={"course_id": course_id},
        headers=auth(ids["admin"], "admin"),
    ).json()
    assert assignment_page["pagination"]["total"] == 1
    assert assignment_page["data"][0]["id"] == assignment_id

    updated_assignment = client.patch(
        f"/api/v1/assignments/{assignment_id}",
        json={"attempts_limit": 5, "materials_urls": []},
        headers=auth(ids["professor"], "professor"),
    )
    assert updated_assignment.status_code == 200
    assert updated_assignment.json()["attempts_limit"] == 5

    assert (
        client.delete(
            f"/api/v1/courses/{course_id}", headers=auth(ids["admin"], "admin")
        ).json()["error"]["code"]
        == "COURSE_HAS_ASSIGNMENTS"
    )
    deleted_assignment = client.delete(
        f"/api/v1/assignments/{assignment_id}",
        headers=auth(ids["professor"], "professor"),
    )
    assert deleted_assignment.status_code == 204
    assert deleted_assignment.content == b""
    assert (
        client.delete(
            f"/api/v1/courses/{course_id}", headers=auth(ids["admin"], "admin")
        ).status_code
        == 204
    )


@asynccontextmanager
async def live_mock_checker(app: FastAPI) -> AsyncGenerator[str]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
        server_task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            for _ in range(100):
                if server.started:
                    break
                await asyncio.sleep(0.01)
            else:
                raise RuntimeError("Mock checker did not start")

            yield f"http://127.0.0.1:{port}/check"
        finally:
            server.should_exit = True
            await server_task


async def wait_for_completed_jobs(database_url: str, expected: int) -> None:
    engine, sessions = create_database(database_url)
    try:
        deadline = asyncio.get_running_loop().time() + 5
        while asyncio.get_running_loop().time() < deadline:
            async with sessions() as session:
                statuses = (await session.scalars(select(CheckJob.status))).all()
            if len(statuses) == expected and all(
                status == "DONE" for status in statuses
            ):
                return
            await asyncio.sleep(0.02)
        pytest.fail(f"Expected {expected} completed checker jobs, got {statuses}")
    finally:
        await engine.dispose()


def test_submission_reaches_completed_via_worker(
    api: tuple[TestClient, dict[str, UUID]],
    test_database_url: str,
) -> None:
    client, ids = api
    _, assignment_id = prepare_submission(client, ids, test_database_url)
    created = client.post(
        "/api/v1/submissions",
        json={
            "assignment_id": str(assignment_id),
            "repository_url": "https://example.com/student/repository",
        },
        headers=post_headers(ids["student"], "student"),
    )
    assert created.status_code == 201
    submission_id = created.json()["id"]
    assert created.json()["status"] == "SUBMITTED"

    async def check() -> None:
        checker_app = FastAPI()

        @checker_app.post("/check", status_code=202)
        async def accept(payload: dict[str, str]) -> None:
            result = CheckCompletedWebhook(
                job_id=UUID(payload["job_id"]),
                submission_id=UUID(payload["submission_id"]),
                status="COMPLETED",
                review=AutoReviewResult(feedback="OK", mark=9, status="PASSED"),
            )
            response = await asyncio.to_thread(
                deliver_webhook, client, result.model_dump_json().encode()
            )
            assert response.status_code == 200

        async with live_mock_checker(checker_app) as checker_url:
            settings = get_settings().model_copy(
                update={
                    "database_url": test_database_url,
                    "checker_url": checker_url,
                }
            )
            worker = CheckWorker(settings)
            try:
                await worker.dispatch()
                await wait_for_completed_jobs(test_database_url, 1)
            finally:
                await worker.close()

    asyncio.run(check())
    result = client.get(
        f"/api/v1/submissions/{submission_id}",
        headers=auth(ids["student"], "student"),
    )
    assert result.status_code == 200
    assert result.json()["status"] == "COMPLETED"

    review = client.get(
        f"/api/v1/submissions/{submission_id}/review",
        headers=auth(ids["student"], "student"),
    )
    assert review.json()["mark"] == 9
