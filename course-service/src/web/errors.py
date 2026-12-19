from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from src.application.errors import ApplicationError


class ErrorDetail(BaseModel):
    code: str
    message: str
    status: int
    path: str
    request_id: str


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


def documented_errors(*statuses: int) -> dict[int | str, dict[str, Any]]:
    errors: dict[int | str, dict[str, Any]] = {
        status: {"model": ErrorEnvelope} for status in statuses
    }
    if 401 in errors:
        errors[429] = {
            "model": ErrorEnvelope,
            "headers": {"Retry-After": {"schema": {"type": "integer"}}},
        }
        errors[401]["headers"] = {"WWW-Authenticate": {"schema": {"type": "string"}}}
    return errors


def documented_created(*error_statuses: int) -> dict[int | str, dict[str, Any]]:
    responses = documented_errors(*error_statuses)
    responses[201] = {
        "headers": {
            "Location": {
                "description": "Path to the created resource",
                "schema": {"type": "string"},
            }
        }
    }
    return responses


class ApiError(Exception):
    def __init__(
        self, status: int, code: str, message: str, *, retry_after: int | None = None
    ):
        self.retry_after = retry_after
        self.status = status
        self.code = code
        self.message = message


def error_response(
    request: Request, status: int, code: str, message: str
) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else {}
    return JSONResponse(
        status_code=status,
        headers=headers,
        content={
            "error": {
                "code": code,
                "message": message,
                "status": status,
                "path": request.url.path,
                "request_id": request.state.request_id,
            }
        },
    )


async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    response = error_response(request, exc.status, exc.code, exc.message)
    if exc.retry_after is not None:
        response.headers["Retry-After"] = str(exc.retry_after)
    return response


async def validation_error_handler(
    request: Request, _exc: RequestValidationError
) -> JSONResponse:
    return error_response(
        request, 422, "VALIDATION_ERROR", "Invalid request parameters"
    )


async def application_error_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ApplicationError):
        raise exc

    match exc.code:
        case (
            "COURSE_NOT_FOUND"
            | "TEACHER_NOT_FOUND"
            | "ASSIGNMENT_NOT_FOUND"
            | "SUBMISSION_NOT_FOUND"
            | "REVIEW_NOT_FOUND"
            | "CHECK_JOB_NOT_FOUND"
        ):
            status = 404

        case "ACCESS_DENIED":
            status = 403

        case (
            "COURSE_HAS_ASSIGNMENTS"
            | "IDEMPOTENCY_KEY_CONFLICT"
            | "ASSIGNMENT_HAS_SUBMISSIONS"
            | "COURSE_NOT_ACTIVE"
            | "SUBMISSION_NOT_STARTED"
            | "SUBMISSION_DEADLINE_PASSED"
            | "SUBMISSION_LIMIT_REACHED"
            | "REVIEW_ALREADY_EXISTS"
            | "SUBMISSION_ID_CONFLICT"
            | "CHECK_JOB_STATE_CONFLICT"
        ):
            status = 409

        case "TEACHER_ROLE_REQUIRED" | "VALIDATION_ERROR":
            status = 422

        case _:
            status = 500

    return error_response(request, status, exc.code, exc.message)
