import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import jwt
import pytest
from dotenv import dotenv_values

pytestmark = pytest.mark.system


def issue_token(role: str, expires_at: datetime) -> str:
    secret = os.getenv("JWT_SECRET") or dotenv_values("../.env").get("JWT_SECRET")
    assert secret, "Set JWT_SECRET to the API signing secret"
    return jwt.encode(
        {
            "sub": str(uuid4()),
            "role": role,
            "exp": expires_at,
        },
        secret,
        algorithm="HS256",
    )


def test_course_access_over_http():
    token = issue_token("student", datetime.now(timezone.utc) + timedelta(minutes=1))
    with httpx.Client(base_url="http://127.0.0.1:8000") as client:
        path = "/api/v1/courses"
        assert client.get(path).status_code == 401
        client.headers["Authorization"] = f"Bearer {token}"
        assert client.get(path).status_code == 200
        response = client.post(
            path,
            headers={"Idempotency-Key": str(uuid4())},
            json={
                "title": "Forbidden",
                "description": "Test course",
                "teacher_id": str(uuid4()),
            },
        )
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "ACCESS_DENIED"


def test_service_health_over_http():
    response = httpx.get("http://127.0.0.1:8000/service/")

    assert response.status_code == 200
    assert response.json()["healthy"] is True


def test_expired_token_over_http():
    token = issue_token("student", datetime.now(timezone.utc) - timedelta(minutes=1))
    response = httpx.get(
        "http://127.0.0.1:8000/api/v1/courses",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "TOKEN_EXPIRED"


def test_missing_course_over_http():
    token = issue_token("admin", datetime.now(timezone.utc) + timedelta(minutes=1))
    response = httpx.get(
        f"http://127.0.0.1:8000/api/v1/courses/{uuid4()}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "COURSE_NOT_FOUND"
