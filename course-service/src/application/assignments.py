from collections.abc import Callable
from uuid import UUID

from src.application.courses import require_course_access
from src.application.errors import ApplicationError
from src.application.idempotency import (
    CreatedResponse,
    IdempotencyScope,
    StoredResponse,
    find_replay,
)
from src.application.ports import CatalogCache, UnitOfWork, UnitOfWorkFactory
from src.core.roles import Role
from src.domain.assignments import (
    Assignment,
    AssignmentChanges,
    AssignmentPage,
    AssignmentQuery,
    AssignmentValues,
)
from src.domain.courses import Principal


async def require_assignment_access(
    uow: UnitOfWork, assignment_id: UUID, principal: Principal, *, lock: bool = False
) -> Assignment:
    assignment = await uow.assignments.get(assignment_id, lock=lock)
    if assignment is None:
        raise ApplicationError("ASSIGNMENT_NOT_FOUND", "Assignment not found")

    await require_course_access(uow.courses, assignment.course_id, principal)

    return assignment


async def get_assignment(
    uow_factory: UnitOfWorkFactory,
    assignment_id: UUID,
    principal: Principal,
) -> Assignment:
    async with uow_factory() as uow:
        return await require_assignment_access(uow, assignment_id, principal)


async def list_assignments(
    uow_factory: UnitOfWorkFactory,
    principal: Principal,
    query: AssignmentQuery,
    cache: CatalogCache | None = None,
) -> AssignmentPage:
    course_id = query.course_id
    if not cache or not course_id or query != AssignmentQuery(course_id=course_id):
        async with uow_factory() as uow:
            return await uow.assignments.list(principal, query)

    cached = await cache.get_page(course_id)
    async with uow_factory() as uow:
        if cached is not None:
            if not await uow.courses.visibility(course_id, principal):
                return AssignmentPage([], 0)
            return cached

        page = await uow.assignments.list(principal, query)
        if not page.total and not await uow.courses.visibility(course_id, principal):
            return page

    await cache.set_page(course_id, page)
    return page


# pylint: disable-next=too-many-arguments
async def create_assignment(
    uow_factory: UnitOfWorkFactory,
    principal: Principal,
    values: AssignmentValues,
    *,
    key: UUID,
    body_hash: str,
    encode: Callable[[Assignment], CreatedResponse],
) -> CreatedResponse:
    if principal.role not in (Role.ADMIN, Role.PROFESSOR):
        raise ApplicationError("ACCESS_DENIED", "No access to this operation")

    if values.date_start > values.date_end:
        raise ApplicationError("VALIDATION_ERROR", "Invalid request parameters")

    async with uow_factory() as uow:
        await require_course_access(uow.courses, values.course_id, principal, lock=True)

        scope = IdempotencyScope(principal.id, "POST", "/api/v1/assignments", key)
        cached_response = await find_replay(uow.idempotency, scope, body_hash)
        if cached_response is not None:
            return cached_response

        assignment = await uow.assignments.add(values)

        result = encode(assignment)

        await uow.idempotency.add(scope, StoredResponse(body_hash, result))

        await uow.commit()

        return result


async def update_assignment(
    uow_factory: UnitOfWorkFactory,
    assignment_id: UUID,
    principal: Principal,
    changes: AssignmentChanges,
) -> Assignment:
    if principal.role not in (Role.ADMIN, Role.PROFESSOR):
        raise ApplicationError("ACCESS_DENIED", "No access to this operation")

    async with uow_factory() as uow:
        assignment = await require_assignment_access(
            uow, assignment_id, principal, lock=True
        )

        date_start = (
            changes.date_start
            if changes.date_start is not None
            else assignment.date_start
        )
        date_end = (
            changes.date_end if changes.date_end is not None else assignment.date_end
        )

        if date_start > date_end:
            raise ApplicationError("VALIDATION_ERROR", "date_start exceeds date_end")

        updated_assignment = await uow.assignments.update(assignment_id, changes)

        await uow.commit()

        return updated_assignment


async def delete_assignment(
    uow_factory: UnitOfWorkFactory,
    assignment_id: UUID,
    principal: Principal,
) -> UUID:
    if principal.role not in (Role.ADMIN, Role.PROFESSOR):
        raise ApplicationError("ACCESS_DENIED", "No access to this operation")

    async with uow_factory() as uow:
        assignment = await require_assignment_access(
            uow, assignment_id, principal, lock=True
        )

        has_submissions = await uow.assignments.has_submissions(assignment_id)
        if has_submissions:
            raise ApplicationError(
                "ASSIGNMENT_HAS_SUBMISSIONS", "Assignment has submissions"
            )

        await uow.assignments.delete(assignment_id)

        await uow.commit()
        return assignment.course_id
