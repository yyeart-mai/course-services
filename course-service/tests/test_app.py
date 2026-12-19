import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import jwt
import pytest
from dotenv import dotenv_values


@pytest.mark.system
def test_course_access_over_http():
    secret = os.getenv("JWT_SECRET") or dotenv_values("../.env").get("JWT_SECRET")
    assert secret, "Set JWT_SECRET to the API signing secret"
    token = jwt.encode(
        {
            "sub": str(uuid4()),
            "role": "student",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=1),
        },
        secret,
        algorithm="HS256",
    )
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
