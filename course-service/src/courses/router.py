import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from src.application import courses as courses_use_case
from src.application.idempotency import CreatedResponse
from src.application.ports import UnitOfWorkFactory
from src.core.roles import Role
from src.courses.schemas import (
    CourseCreate,
    CoursePage,
    CoursePatch,
    CourseRead,
    CourseStatus,
)
from src.domain.courses import Course, CourseChanges, CourseQuery, CourseValues
from src.web.dependencies import (
    Cache,
    Principal,
    get_uow_factory,
    require_roles,
)
from src.web.errors import ApiError, documented_created, documented_errors
from src.web.idempotency import IDEMPOTENCY_HEADER, get_idempotency_key
from src.web.pagination import Pagination, SortOrder

courses_router = APIRouter(
    prefix="/api/v1/courses",
    tags=["Courses"],
)


@courses_router.get(
    "",
    response_model=CoursePage,
    responses=documented_errors(401, 422),
    operation_id="list_courses",
)
# pylint: disable-next=too-many-arguments
async def list_courses(
    principal: Annotated[
        Principal, Depends(require_roles(Role.ADMIN, Role.PROFESSOR, Role.STUDENT))
    ],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
    *,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    sort: SortOrder = "created_at:desc",
    status: CourseStatus | None = None,
    teacher_id: UUID | None = None,
) -> CoursePage:
    query = CourseQuery(offset, limit, sort, status, teacher_id)

    results = await courses_use_case.list_courses(uow_factory, principal, query)

    courses = [CourseRead.model_validate(coursse) for coursse in results.data]
    pagination = Pagination(offset=offset, limit=limit, total=results.total)

    return CoursePage(data=courses, pagination=pagination)


def encode_created_course(course: Course) -> CreatedResponse:
    return CreatedResponse(
        201,
        CourseRead.model_validate(course).model_dump(mode="json"),
        f"/api/v1/courses/{course.id}",
    )


@courses_router.post(
    "",
    response_model=CourseRead,
    status_code=201,
    responses=documented_created(401, 403, 404, 409, 422),
    openapi_extra=IDEMPOTENCY_HEADER,
    operation_id="create_course",
)
async def create_course(
    body: CourseCreate,
    principal: Annotated[Principal, Depends(require_roles(Role.ADMIN))],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
    key: Annotated[UUID, Depends(get_idempotency_key)],
) -> JSONResponse:
    values = CourseValues(body.title, body.description, body.teacher_id, body.status)

    result = await courses_use_case.create_course(
        uow_factory, principal, values, key, encode_created_course
    )

    return JSONResponse(
        status_code=result.status,
        content=result.body,
        headers={"Location": result.location},
    )


@courses_router.get(
    "/{id}",
    response_model=CourseRead,
    responses=documented_errors(401, 403, 404, 422),
    operation_id="get_course",
)
async def get_course(
    cache: Cache,
    course_id: Annotated[UUID, Path(alias="id")],
    principal: Annotated[
        Principal, Depends(require_roles(Role.ADMIN, Role.PROFESSOR, Role.STUDENT))
    ],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
) -> CourseRead:
    course = await courses_use_case.get_course(uow_factory, course_id, principal, cache)

    return CourseRead.model_validate(course)


PATCH_REQUEST_BODY = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": CoursePatch.model_json_schema()}},
    }
}


@courses_router.patch(
    "/{id}",
    response_model=CourseRead,
    responses=documented_errors(401, 403, 404, 422),
    operation_id="update_course",
    openapi_extra=PATCH_REQUEST_BODY,
)
async def update_course(
    cache: Cache,
    course_id: Annotated[UUID, Path(alias="id")],
    request: Request,
    principal: Annotated[Principal, Depends(require_roles(Role.ADMIN, Role.PROFESSOR))],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
) -> CourseRead:
    try:
        raw = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ApiError(422, "VALIDATION_ERROR", "Invalid JSON") from e

    courses_use_case.check_course_patch_permissions(
        principal,
        raw.keys() if isinstance(raw, dict) else (),
    )

    try:
        body = CoursePatch.model_validate(raw)
    except ValidationError as e:
        raise ApiError(422, "VALIDATION_ERROR", "Validation error") from e

    changes = CourseChanges(body.title, body.description, body.teacher_id, body.status)

    updated_course = await courses_use_case.update_course(
        uow_factory, course_id, principal, changes
    )

    if cache:
        await cache.invalidate_course(course_id)

    return CourseRead.model_validate(updated_course)


@courses_router.delete(
    "/{id}",
    status_code=204,
    responses=documented_errors(401, 403, 404, 409, 422),
    operation_id="delete_course",
)
async def delete_course(
    cache: Cache,
    course_id: Annotated[UUID, Path(alias="id")],
    principal: Annotated[Principal, Depends(require_roles(Role.ADMIN, Role.PROFESSOR))],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
) -> Response:
    await courses_use_case.delete_course(uow_factory, course_id, principal)

    if cache:
        await cache.invalidate_course(course_id, deleted=True)

    return Response(status_code=204)
