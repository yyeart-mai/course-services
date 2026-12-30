from sqlalchemy import ColumnElement, select

from src.core import models
from src.core.roles import Role
from src.domain.courses import Principal


def visible_course_conditions(principal: Principal) -> list[ColumnElement[bool]]:
    if principal.role == Role.PROFESSOR:
        return [models.Course.teacher_id == principal.id]

    if principal.role == Role.STUDENT:
        enrolled = (
            select(models.Enrollment.course_id)
            .where(
                models.Enrollment.course_id == models.Course.id,
                models.Enrollment.student_id == principal.id,
            )
            .exists()
        )

        return [models.Course.status != "DRAFT", enrolled]

    return []
