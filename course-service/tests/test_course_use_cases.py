from datetime import datetime, timezone
from unittest.mock import create_autospec
from uuid import uuid4

import pytest

from src.application.courses import (
    check_course_patch_permissions,
    require_course_access,
)
from src.application.errors import ApplicationError
from src.application.ports import CourseRepository
from src.core.roles import Role
from src.domain.courses import Course, Principal

pytestmark = pytest.mark.unit


def test_admin_can_reassign_teacher():
    check_course_patch_permissions(Principal(uuid4(), Role.ADMIN), {"teacher_id"})


def test_professor_cannot_reassign_teacher():
    with pytest.raises(ApplicationError) as error:
        check_course_patch_permissions(
            Principal(uuid4(), Role.PROFESSOR), {"teacher_id"}
        )
    assert error.value.code == "ACCESS_DENIED"


def test_student_cannot_edit_course():
    with pytest.raises(ApplicationError) as error:
        check_course_patch_permissions(Principal(uuid4(), Role.STUDENT), {"title"})
    assert error.value.code == "ACCESS_DENIED"


@pytest.fixture
def course():
    now = datetime.now(timezone.utc)
    return Course(uuid4(), "Python", "Course", uuid4(), "ACTIVE", now, now)


@pytest.fixture
def repository(course):
    repository = create_autospec(CourseRepository, instance=True)
    repository.get.return_value = course
    repository.is_enrolled.return_value = False
    return repository


@pytest.mark.asyncio
async def test_admin_can_access_any_course(course, repository):
    principal = Principal(uuid4(), Role.ADMIN)

    assert await require_course_access(repository, course.id, principal) == course


@pytest.mark.asyncio
async def test_professor_can_access_own_course(course, repository):
    principal = Principal(course.teacher_id, Role.PROFESSOR)

    assert await require_course_access(repository, course.id, principal) == course


@pytest.mark.asyncio
async def test_professor_cannot_access_another_teachers_course(course, repository):
    principal = Principal(uuid4(), Role.PROFESSOR)

    with pytest.raises(ApplicationError) as error:
        await require_course_access(repository, course.id, principal)

    assert error.value.code == "ACCESS_DENIED"


@pytest.mark.asyncio
async def test_enrolled_student_can_access_active_course(course, repository):
    principal = Principal(uuid4(), Role.STUDENT)
    repository.is_enrolled.return_value = True

    assert await require_course_access(repository, course.id, principal) == course
    repository.is_enrolled.assert_awaited_once_with(principal.id, course.id)


@pytest.mark.asyncio
async def test_unenrolled_student_cannot_access_course(course, repository):
    principal = Principal(uuid4(), Role.STUDENT)

    with pytest.raises(ApplicationError) as error:
        await require_course_access(repository, course.id, principal)

    assert error.value.code == "ACCESS_DENIED"


@pytest.mark.asyncio
async def test_enrolled_student_cannot_access_draft_course(course, repository):
    principal = Principal(uuid4(), Role.STUDENT)
    course.status = "DRAFT"
    repository.is_enrolled.return_value = True

    with pytest.raises(ApplicationError) as error:
        await require_course_access(repository, course.id, principal)

    assert error.value.code == "ACCESS_DENIED"


@pytest.mark.asyncio
async def test_missing_course_returns_not_found(repository):
    repository.get.return_value = None

    with pytest.raises(ApplicationError) as error:
        await require_course_access(repository, uuid4(), Principal(uuid4(), Role.ADMIN))

    assert error.value.code == "COURSE_NOT_FOUND"
