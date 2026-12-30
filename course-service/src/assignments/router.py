from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Response
from fastapi.responses import JSONResponse

from src.application import assignments as assignments_use_case
from src.application.idempotency import CreatedResponse, request_hash
from src.application.ports import UnitOfWorkFactory
from src.assignments.schemas import (
    AssignmentCreate,
    AssignmentPage,
    AssignmentPatch,
    AssignmentRead,
)
from src.core.roles import Role
from src.domain.assignments import (
    Assignment,
    AssignmentChanges,
    AssignmentQuery,
    AssignmentValues,
)
from src.web.dependencies import (
    Cache,
    Principal,
    get_uow_factory,
    require_roles,
)
from src.web.errors import documented_created, documented_errors
from src.web.idempotency import IDEMPOTENCY_HEADER, get_idempotency_key
from src.web.pagination import Pagination, SortOrder

assignments_router = APIRouter(prefix="/api/v1/assignments", tags=["Assignments"])


@assignments_router.get(
    "",
    response_model=AssignmentPage,
    responses=documented_errors(401, 422),
    operation_id="list_assignments",
)
# pylint: disable-next=too-many-arguments
async def list_assignments(
    cache: Cache,
    principal: Annotated[
        Principal, Depends(require_roles(Role.ADMIN, Role.PROFESSOR, Role.STUDENT))
    ],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
    *,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    sort: SortOrder = "created_at:desc",
    course_id: UUID | None = None,
) -> AssignmentPage:
    query = AssignmentQuery(offset, limit, sort, course_id)

    result = await assignments_use_case.list_assignments(
        uow_factory, principal, query, cache
    )

    return AssignmentPage(
        data=[AssignmentRead.model_validate(assignment) for assignment in result.data],
        pagination=Pagination(offset=offset, limit=limit, total=result.total),
    )


def encode_created_assignment(assignment: Assignment) -> CreatedResponse:
    return CreatedResponse(
        201,
        AssignmentRead.model_validate(assignment).model_dump(mode="json"),
        f"/api/v1/assignments/{assignment.id}",
    )


@assignments_router.post(
    "",
    response_model=AssignmentRead,
    status_code=201,
    responses=documented_created(401, 403, 404, 409, 422),
    openapi_extra=IDEMPOTENCY_HEADER,
    operation_id="create_assignment",
)
async def create_assignment(
    cache: Cache,
    body: AssignmentCreate,
    principal: Annotated[Principal, Depends(require_roles(Role.ADMIN, Role.PROFESSOR))],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
    key: Annotated[UUID, Depends(get_idempotency_key)],
) -> JSONResponse:
    urls = [str(url) for url in body.materials_urls]
    values = AssignmentValues(
        body.course_id,
        body.title,
        body.description,
        body.date_start,
        body.date_end,
        body.attempts_limit,
        urls,
    )

    body_hash = request_hash(body.model_dump(mode="json"))

    result = await assignments_use_case.create_assignment(
        uow_factory,
        principal,
        values,
        key=key,
        body_hash=body_hash,
        encode=encode_created_assignment,
    )

    if cache:
        await cache.invalidate_page(body.course_id)

    return JSONResponse(
        status_code=result.status,
        content=result.body,
        headers={"Location": result.location},
    )


@assignments_router.get(
    "/{id}",
    response_model=AssignmentRead,
    responses=documented_errors(401, 403, 404, 422),
    operation_id="get_assignment",
)
async def get_assignment(
    assignment_id: Annotated[UUID, Path(alias="id")],
    principal: Annotated[
        Principal, Depends(require_roles(Role.ADMIN, Role.PROFESSOR, Role.STUDENT))
    ],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
) -> AssignmentRead:
    assignment = await assignments_use_case.get_assignment(
        uow_factory, assignment_id, principal
    )

    return AssignmentRead.model_validate(assignment)


@assignments_router.patch(
    "/{id}",
    response_model=AssignmentRead,
    responses=documented_errors(401, 403, 404, 422),
    operation_id="update_assignment",
)
async def update_assignment(
    cache: Cache,
    assignment_id: Annotated[UUID, Path(alias="id")],
    body: AssignmentPatch,
    principal: Annotated[Principal, Depends(require_roles(Role.ADMIN, Role.PROFESSOR))],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
) -> AssignmentRead:
    urls = (
        None
        if body.materials_urls is None
        else [str(url) for url in body.materials_urls]
    )
    changes = AssignmentChanges(
        body.title,
        body.description,
        body.date_start,
        body.date_end,
        body.attempts_limit,
        urls,
    )

    updated_assignment = await assignments_use_case.update_assignment(
        uow_factory,
        assignment_id,
        principal,
        changes,
    )

    if cache:
        await cache.invalidate_page(updated_assignment.course_id)

    return AssignmentRead.model_validate(updated_assignment)


@assignments_router.delete(
    "/{id}",
    status_code=204,
    responses=documented_errors(401, 403, 404, 409, 422),
    operation_id="delete_assignment",
)
async def delete_assignment(
    cache: Cache,
    assignment_id: Annotated[UUID, Path(alias="id")],
    principal: Annotated[Principal, Depends(require_roles(Role.ADMIN, Role.PROFESSOR))],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
) -> Response:
    course_id = await assignments_use_case.delete_assignment(
        uow_factory, assignment_id, principal
    )

    if cache:
        await cache.invalidate_page(course_id)

    return Response(status_code=204)
