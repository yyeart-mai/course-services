from collections.abc import Callable, Collection
from dataclasses import asdict
from uuid import UUID

from src.application.errors import ApplicationError
from src.application.idempotency import (
    CreatedResponse,
    IdempotencyScope,
    StoredResponse,
    find_replay,
    request_hash,
)
from src.application.ports import CatalogCache, CourseRepository, UnitOfWorkFactory
from src.core.roles import Role
from src.domain.courses import (
    Course,
    CourseChanges,
    CoursePage,
    CourseQuery,
    CourseValues,
    Principal,
)


async def get_course(
    uow_factory: UnitOfWorkFactory,
    course_id: UUID,
    principal: Principal,
    cache: CatalogCache | None = None,
) -> Course:
    if cache and (cached := await cache.get_course(course_id)):
        if principal.role == Role.ADMIN:
            return cached

        async with uow_factory() as uow:
            visible = await uow.courses.visibility(course_id, principal)
        if visible is None:
            raise ApplicationError("COURSE_NOT_FOUND", "Course not found")
        if not visible:
            raise ApplicationError("ACCESS_DENIED", "No access to this course")

        return cached

    async with uow_factory() as uow:
        course = await require_course_access(uow.courses, course_id, principal)

    if cache:
        await cache.set_course(course)

    return course


async def require_course_access(
    repository: CourseRepository,
    course_id: UUID,
    principal: Principal,
    *,
    lock: bool = False,
) -> Course:
    course = await repository.get(course_id, lock=lock)
    if course is None:
        raise ApplicationError("COURSE_NOT_FOUND", "Course not found")

    match principal.role:
        case Role.ADMIN:
            return course

        case Role.PROFESSOR:
            if principal.id == course.teacher_id:
                return course

        case Role.STUDENT:
            if course.status != "DRAFT":
                enrolled = await repository.is_enrolled(principal.id, course.id)
                if enrolled:
                    return course

    raise ApplicationError("ACCESS_DENIED", "No access to this course")


async def delete_course(
    uow_factory: UnitOfWorkFactory, course_id: UUID, principal: Principal
) -> None:
    if principal.role not in [Role.ADMIN, Role.PROFESSOR]:
        raise ApplicationError("ACCESS_DENIED", "No access to this operation")

    async with uow_factory() as uow:
        await require_course_access(uow.courses, course_id, principal, lock=True)

        has_assignments = await uow.courses.has_assignments(course_id)
        if has_assignments:
            raise ApplicationError("COURSE_HAS_ASSIGNMENTS", "Course has assignments")

        await uow.courses.delete(course_id)

        await uow.commit()


async def list_courses(
    uow_factory: UnitOfWorkFactory, principal: Principal, query: CourseQuery
) -> CoursePage:
    async with uow_factory() as uow:
        return await uow.courses.list(principal, query)


def check_course_patch_permissions(
    principal: Principal,
    fields: Collection[str],
) -> None:
    if principal.role not in (Role.ADMIN, Role.PROFESSOR):
        raise ApplicationError("ACCESS_DENIED", "No access to this operation")

    if principal.role == Role.PROFESSOR and "teacher_id" in fields:
        raise ApplicationError("ACCESS_DENIED", "Only admin can change teacher_id")


async def update_course(
    uow_factory: UnitOfWorkFactory,
    course_id: UUID,
    principal: Principal,
    changes: CourseChanges,
) -> Course:
    fields = {name for name, value in asdict(changes).items() if value is not None}
    check_course_patch_permissions(principal, fields)

    async with uow_factory() as uow:
        await require_course_access(uow.courses, course_id, principal, lock=True)

        if changes.teacher_id is not None:
            teacher_role = await uow.courses.teacher_role(changes.teacher_id)
            if teacher_role is None:
                raise ApplicationError("TEACHER_NOT_FOUND", "Teacher not found")
            if teacher_role != Role.PROFESSOR:
                raise ApplicationError(
                    "TEACHER_ROLE_REQUIRED", "Teacher must be a professor"
                )

        updated_course = await uow.courses.update(course_id, changes)

        await uow.commit()

        return updated_course


async def create_course(
    uow_factory: UnitOfWorkFactory,
    principal: Principal,
    values: CourseValues,
    key: UUID,
    encode: Callable[[Course], CreatedResponse],
) -> CreatedResponse:
    if principal.role != Role.ADMIN:
        raise ApplicationError("ACCESS_DENIED", "No access to this operation")

    payload = asdict(values)
    payload["teacher_id"] = str(values.teacher_id)

    body_hash = request_hash(payload)

    scope = IdempotencyScope(principal.id, "POST", "/api/v1/courses", key)

    async with uow_factory() as uow:
        cached_response = await find_replay(uow.idempotency, scope, body_hash)
        if cached_response is not None:
            return cached_response

        teacher_role = await uow.courses.teacher_role(values.teacher_id)

        if teacher_role is None:
            raise ApplicationError("TEACHER_NOT_FOUND", "Teacher not found")

        if teacher_role != Role.PROFESSOR:
            raise ApplicationError(
                "TEACHER_ROLE_REQUIRED", "Teacher must be a professor"
            )

        course = await uow.courses.add(values)

        result = encode(course)

        await uow.idempotency.add(scope, StoredResponse(body_hash, result))

        await uow.commit()

        return result
