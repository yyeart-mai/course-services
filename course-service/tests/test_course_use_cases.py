from uuid import uuid4

import pytest

from src.application.courses import check_course_patch_permissions
from src.application.errors import ApplicationError
from src.core.roles import Role
from src.domain.courses import Principal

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
