import asyncio
import hmac
import sqlite3
import time
from contextlib import asynccontextmanager, closing, suppress
from pathlib import Path
from typing import Annotated, AsyncGenerator, Literal
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response

from src.application.errors import is_retryable_http_status
from src.checker.schemas import AutoReviewResult, CheckCompletedWebhook, CheckRequest
from src.core.config import Settings, get_settings


def init_db(db_path: Path) -> None:
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS webhook_deliveries (
                job_id TEXT PRIMARY KEY NOT NULL,
                submission_id TEXT NOT NULL,
                repository_url TEXT NOT NULL,
                body TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING'
                    CHECK (status IN ('PENDING', 'DELIVERED', 'FAILED')),
                last_error TEXT,
                deliver_after REAL NOT NULL DEFAULT 0
            );
        """)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    settings = get_settings()
    await asyncio.to_thread(init_db, settings.mock_checker_db_path)

    task = asyncio.create_task(deliver_webhooks(settings))

    try:
        yield

    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="Checker mock", lifespan=lifespan)


@app.post("/check")
def check(
    payload: CheckRequest,
    key: Annotated[UUID, Header(alias="Idempotency-Key")],
    settings: Annotated[Settings, Depends(get_settings)],
    delay_seconds: Annotated[float, Query(ge=0)] = 0,
    fail: bool = False,
) -> Response:
    if fail:
        raise HTTPException(status_code=503, detail="Mock checker failure")

    if key != payload.job_id:
        raise HTTPException(status_code=409, detail="Idempotency key mismatch")

    with closing(sqlite3.connect(settings.mock_checker_db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")

        existing = conn.execute(
            """
            SELECT submission_id, repository_url, status
            FROM webhook_deliveries
            WHERE job_id = ?
            """,
            (str(payload.job_id),),
        ).fetchone()

        if existing is not None:
            submission_id, repository_url, status = existing
            if submission_id != str(payload.submission_id) or repository_url != str(
                payload.repository_url
            ):
                raise HTTPException(status_code=409, detail="Idempotency conflict")

            if status in ("DELIVERED", "FAILED"):
                conn.execute(
                    """
                    UPDATE webhook_deliveries
                    SET status = ?, last_error = NULL WHERE job_id = ?
                """,
                    ("PENDING", str(payload.job_id)),
                )

            return Response(status_code=202)

        result = CheckCompletedWebhook(
            job_id=payload.job_id,
            submission_id=payload.submission_id,
            status="COMPLETED",
            review=AutoReviewResult(
                feedback="Автопроверка завершена",
                mark=9.5,
                status="PASSED",
            ),
            artifacts=[],
        )

        conn.execute(
            """
            INSERT INTO webhook_deliveries
                (job_id, submission_id, repository_url, body, deliver_after)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                str(payload.job_id),
                str(payload.submission_id),
                str(payload.repository_url),
                result.model_dump_json(),
                time.time() + delay_seconds,
            ),
        )

        return Response(status_code=202)


def get_pending_deliveries(db_path: Path) -> list[tuple[str, str]]:
    with closing(sqlite3.connect(db_path)) as conn:
        rows = conn.execute(
            """
            SELECT job_id, body
            FROM webhook_deliveries
            WHERE status = 'PENDING' AND deliver_after <= ?
            """,
            (time.time(),),
        ).fetchall()
        return [(str(job_id), str(body)) for job_id, body in rows]


def update_delivery(
    db_path: Path,
    job_id: str,
    status: Literal["PENDING", "DELIVERED", "FAILED"],
    error: str | None = None,
) -> None:
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            """
            UPDATE webhook_deliveries
            SET status = ?, last_error = ?
            WHERE job_id = ?
            """,
            (status, error, job_id),
        )


async def deliver_webhooks(settings: Settings) -> None:
    db_path = settings.mock_checker_db_path
    secret = settings.webhook_secret.get_secret_value().encode()

    async with httpx.AsyncClient(timeout=settings.checker_timeout_seconds) as client:
        while True:
            deliveries = await asyncio.to_thread(get_pending_deliveries, db_path)

            for job_id, body in deliveries:
                raw = body.encode()
                signature = hmac.new(secret, raw, "sha256").hexdigest()

                try:
                    response = await client.post(
                        str(settings.webhook_url),
                        content=raw,
                        headers={
                            "X-Webhook-Signature": signature,
                            "Content-Type": "application/json",
                        },
                    )

                except httpx.RequestError:
                    continue

                if response.status_code == 200:
                    await asyncio.to_thread(
                        update_delivery, db_path, job_id, "DELIVERED"
                    )
                elif is_retryable_http_status(response.status_code):
                    continue
                else:
                    await asyncio.to_thread(
                        update_delivery,
                        db_path,
                        job_id,
                        "FAILED",
                        f"HTTP_{response.status_code}",
                    )

            await asyncio.sleep(settings.webhook_retry_interval_seconds)
