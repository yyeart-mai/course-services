from typing import cast
from uuid import UUID

from sqlalchemy import and_, delete, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.functions import count

from src.core import models
from src.core.roles import Role
from src.domain.courses import (
    Course,
    CourseChanges,
    CoursePage,
    CourseQuery,
    CourseStatus,
    CourseValues,
    Principal,
)
from src.infrastructure.course_visibility import visible_course_conditions


def to_domain(row: models.Course) -> Course:
    return Course(
        id=row.id,
        title=row.title,
        description=row.description,
        teacher_id=row.teacher_id,
        status=cast(CourseStatus, row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlAlchemyCourseRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, course_id: UUID, *, lock: bool = False) -> Course | None:
        course = await self.session.get(models.Course, course_id, with_for_update=lock)
        if course is None:
            return None

        return to_domain(course)

    async def latest_active(self, limit: int) -> list[Course]:
        rows = await self.session.scalars(
            select(models.Course)
            .where(models.Course.status == "ACTIVE")
            .order_by(models.Course.created_at.desc(), models.Course.id)
            .limit(limit)
        )
        return [to_domain(row) for row in rows]

    async def visibility(self, course_id: UUID, principal: Principal) -> bool | None:
        visible = and_(true(), *visible_course_conditions(principal))
        return cast(
            bool | None,
            await self.session.scalar(
                select(visible)
                .select_from(models.Course)
                .where(models.Course.id == course_id)
            ),
        )

    async def is_enrolled(self, student_id: UUID, course_id: UUID) -> bool:
        enrollment = await self.session.get(models.Enrollment, (student_id, course_id))

        return enrollment is not None

    async def has_assignments(self, course_id: UUID) -> bool:
        assignment_id = await self.session.scalar(
            select(models.Assignment.id)
            .where(models.Assignment.course_id == course_id)
            .limit(1)
        )

        return assignment_id is not None

    async def delete(self, course_id: UUID) -> None:
        await self.session.execute(
            delete(models.Enrollment).where(models.Enrollment.course_id == course_id)
        )

        await self.session.execute(
            delete(models.Course).where(models.Course.id == course_id)
        )

    async def list(self, principal: Principal, query: CourseQuery) -> CoursePage:
        conditions = visible_course_conditions(principal)

        if query.status is not None:
            conditions.append(models.Course.status == query.status)

        if query.teacher_id is not None:
            conditions.append(models.Course.teacher_id == query.teacher_id)

        total = await self.session.scalar(
            select(count()).select_from(models.Course).where(*conditions)
        )

        created_order = (
            models.Course.created_at.asc()
            if query.sort == "created_at:asc"
            else models.Course.created_at.desc()
        )

        rows = await self.session.scalars(
            select(models.Course)
            .where(*conditions)
            .order_by(created_order, models.Course.id.asc())
            .offset(query.offset)
            .limit(query.limit)
        )

        return CoursePage(
            data=[to_domain(row) for row in rows],
            total=total or 0,
        )

    async def teacher_role(self, teacher_id: UUID) -> Role | None:
        teacher = await self.session.get(models.User, teacher_id)
        if teacher is None:
            return None

        return Role(teacher.role)

    async def update(self, course_id: UUID, changes: CourseChanges) -> Course:
        course = await self.session.get(models.Course, course_id)
        if course is None:
            raise LookupError(course_id)

        if changes.title is not None:
            course.title = changes.title
        if changes.description is not None:
            course.description = changes.description
        if changes.teacher_id is not None:
            course.teacher_id = changes.teacher_id
        if changes.status is not None:
            course.status = changes.status

        await self.session.flush()
        await self.session.refresh(course)

        return to_domain(course)

    async def add(self, values: CourseValues) -> Course:
        course = models.Course(
            title=values.title,
            description=values.description,
            teacher_id=values.teacher_id,
            status=values.status,
        )

        self.session.add(course)

        await self.session.flush()
        await self.session.refresh(course)

        return to_domain(course)
