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
from src.core.models import CheckJob, Enrollment, Submission, User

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


@pytest.fixture
def created_course(api: tuple[TestClient, dict[str, UUID]]) -> httpx.Response:
    client, ids = api
    response = client.post(
        "/api/v1/courses",
        json=create_course_body(ids["professor"]),
        headers=post_headers(ids["admin"], "admin"),
    )
    assert response.status_code == 201
    return response


@pytest.fixture
def created_assignment(
    api: tuple[TestClient, dict[str, UUID]], created_course: httpx.Response
) -> httpx.Response:
    client, ids = api
    response = client.post(
        "/api/v1/assignments",
        json=create_assignment_body(UUID(created_course.json()["id"])),
        headers=post_headers(ids["professor"], "professor"),
    )
    assert response.status_code == 201
    return response


def test_create_course(created_course: httpx.Response) -> None:
    course_id = created_course.json()["id"]
    assert created_course.headers["location"] == f"/api/v1/courses/{course_id}"
    assert created_course.json()["status"] == "DRAFT"


def test_get_course(
    api: tuple[TestClient, dict[str, UUID]], created_course: httpx.Response
) -> None:
    client, ids = api
    course_id = created_course.json()["id"]
    response = client.get(
        f"/api/v1/courses/{course_id}", headers=auth(ids["professor"], "professor")
    )
    assert response.status_code == 200
    assert response.json()["id"] == course_id


def test_list_courses(
    api: tuple[TestClient, dict[str, UUID]], created_course: httpx.Response
) -> None:
    client, ids = api
    response = client.get(
        "/api/v1/courses", headers=auth(ids["professor"], "professor")
    )
    assert response.status_code == 200
    assert response.json()["pagination"]["total"] == 1
    assert response.json()["data"][0]["id"] == created_course.json()["id"]


def test_update_course(
    api: tuple[TestClient, dict[str, UUID]], created_course: httpx.Response
) -> None:
    client, ids = api
    course_id = created_course.json()["id"]
    response = client.patch(
        f"/api/v1/courses/{course_id}",
        json={"status": "ACTIVE"},
        headers=auth(ids["professor"], "professor"),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "ACTIVE"


def test_delete_course(
    api: tuple[TestClient, dict[str, UUID]], created_course: httpx.Response
) -> None:
    client, ids = api
    course_id = created_course.json()["id"]
    response = client.delete(
        f"/api/v1/courses/{course_id}", headers=auth(ids["admin"], "admin")
    )
    assert response.status_code == 204


def test_cannot_delete_course_with_assignments(
    api: tuple[TestClient, dict[str, UUID]], created_assignment: httpx.Response
) -> None:
    client, ids = api
    course_id = created_assignment.json()["course_id"]
    response = client.delete(
        f"/api/v1/courses/{course_id}", headers=auth(ids["admin"], "admin")
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "COURSE_HAS_ASSIGNMENTS"


def test_create_assignment(created_assignment: httpx.Response) -> None:
    assignment_id = created_assignment.json()["id"]
    assert created_assignment.headers["location"] == (
        f"/api/v1/assignments/{assignment_id}"
    )
    assert created_assignment.json()["attempts_limit"] == 3


def test_get_assignment(
    api: tuple[TestClient, dict[str, UUID]], created_assignment: httpx.Response
) -> None:
    client, ids = api
    assignment_id = created_assignment.json()["id"]
    response = client.get(
        f"/api/v1/assignments/{assignment_id}", headers=auth(ids["admin"], "admin")
    )
    assert response.status_code == 200
    assert response.json()["id"] == assignment_id


def test_list_assignments(
    api: tuple[TestClient, dict[str, UUID]], created_assignment: httpx.Response
) -> None:
    client, ids = api
    assignment = created_assignment.json()
    response = client.get(
        "/api/v1/assignments",
        params={"course_id": assignment["course_id"]},
        headers=auth(ids["admin"], "admin"),
    )
    assert response.status_code == 200
    assert response.json()["pagination"]["total"] == 1
    assert response.json()["data"][0]["id"] == assignment["id"]


def test_update_assignment(
    api: tuple[TestClient, dict[str, UUID]], created_assignment: httpx.Response
) -> None:
    client, ids = api
    assignment_id = created_assignment.json()["id"]
    response = client.patch(
        f"/api/v1/assignments/{assignment_id}",
        json={"attempts_limit": 5, "materials_urls": []},
        headers=auth(ids["professor"], "professor"),
    )
    assert response.status_code == 200
    assert response.json()["attempts_limit"] == 5


def test_delete_assignment(
    api: tuple[TestClient, dict[str, UUID]], created_assignment: httpx.Response
) -> None:
    client, ids = api
    assignment_id = created_assignment.json()["id"]
    response = client.delete(
        f"/api/v1/assignments/{assignment_id}",
        headers=auth(ids["professor"], "professor"),
    )
    assert response.status_code == 204
    assert response.content == b""

    course_response = client.delete(
        f"/api/v1/courses/{created_assignment.json()['course_id']}",
        headers=auth(ids["admin"], "admin"),
    )
    assert course_response.status_code == 204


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


@pytest.fixture
def created_submission(
    api: tuple[TestClient, dict[str, UUID]], test_database_url: str
) -> httpx.Response:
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
    return created


def test_create_submission(created_submission: httpx.Response) -> None:
    assert created_submission.json()["status"] == "SUBMITTED"


def test_submission_idempotency_does_not_create_another_job(
    api: tuple[TestClient, dict[str, UUID]], test_database_url: str
) -> None:
    client, ids = api
    _, assignment_id = prepare_submission(client, ids, test_database_url)
    headers = post_headers(ids["student"], "student")
    payload = {
        "assignment_id": str(assignment_id),
        "repository_url": "https://example.com/student/repository",
    }

    created = client.post("/api/v1/submissions", json=payload, headers=headers)
    assert created.status_code == 201

    replay = client.post("/api/v1/submissions", json=payload, headers=headers)
    assert replay.status_code == 201
    assert replay.json() == created.json()
    assert replay.headers["location"] == created.headers["location"]

    conflict = client.post(
        "/api/v1/submissions",
        json={**payload, "repository_url": "https://example.com/another/repository"},
        headers=headers,
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_CONFLICT"

    async def verify_records() -> None:
        engine, sessions = create_database(test_database_url)
        try:
            async with sessions() as session:
                submission_ids = (await session.scalars(select(Submission.id))).all()
                jobs = (await session.scalars(select(CheckJob))).all()
                assert submission_ids == [UUID(created.json()["id"])]
                assert len(jobs) == 1
                assert jobs[0].submission_id == submission_ids[0]
        finally:
            await engine.dispose()

    asyncio.run(verify_records())


def test_worker_reschedules_submission_after_checker_unavailable(
    api: tuple[TestClient, dict[str, UUID]],
    test_database_url: str,
    created_submission: httpx.Response,
) -> None:
    client, ids = api
    submission_id = UUID(created_submission.json()["id"])

    async def check() -> None:
        checker_app = FastAPI()

        @checker_app.post("/check", status_code=503)
        async def unavailable() -> None:
            return None

        async with live_mock_checker(checker_app) as checker_url:
            settings = get_settings().model_copy(
                update={
                    "database_url": test_database_url,
                    "checker_url": checker_url,
                    "checker_max_concurrency": 1,
                    "checker_max_attempts": 3,
                }
            )
            worker = CheckWorker(settings)
            try:
                await worker.dispatch()
                async with worker.sessions() as session:
                    job = await session.scalar(
                        select(CheckJob).where(CheckJob.submission_id == submission_id)
                    )
                    assert job is not None
                    assert job.status == "PENDING"
                    assert job.attempts == 1
                    assert job.last_error == "UPSTREAM_503"
                    assert job.leased_until is None
            finally:
                await worker.close()

    asyncio.run(check())

    response = client.get(
        f"/api/v1/submissions/{submission_id}",
        headers=auth(ids["student"], "student"),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "SUBMITTED"


@pytest.fixture
def completed_submission(
    api: tuple[TestClient, dict[str, UUID]],
    test_database_url: str,
    created_submission: httpx.Response,
) -> str:
    client, _ = api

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
    return str(created_submission.json()["id"])


def test_submission_reaches_completed_via_worker(
    api: tuple[TestClient, dict[str, UUID]], completed_submission: str
) -> None:
    client, ids = api
    result = client.get(
        f"/api/v1/submissions/{completed_submission}",
        headers=auth(ids["student"], "student"),
    )
    assert result.status_code == 200
    assert result.json()["status"] == "COMPLETED"


def test_get_auto_review(
    api: tuple[TestClient, dict[str, UUID]], completed_submission: str
) -> None:
    client, ids = api
    review = client.get(
        f"/api/v1/submissions/{completed_submission}/review",
        headers=auth(ids["student"], "student"),
    )
    assert review.status_code == 200
    assert review.json()["mark"] == 9
