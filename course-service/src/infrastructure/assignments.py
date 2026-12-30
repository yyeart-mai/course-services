from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import ColumnElement, delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.functions import count

from src.core import models
from src.domain.assignments import (
    Assignment,
    AssignmentChanges,
    AssignmentPage,
    AssignmentQuery,
    AssignmentValues,
)
from src.domain.courses import Principal
from src.infrastructure.course_visibility import visible_course_conditions


def to_domain(orm: models.Assignment) -> Assignment:
    return Assignment(
        orm.id,
        orm.course_id,
        orm.title,
        orm.description,
        orm.date_start,
        orm.date_end,
        orm.attempts_limit,
        orm.materials_urls,
        orm.created_at,
        orm.updated_at,
    )


class SqlAlchemyAssignmentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(
        self, assignment_id: UUID, *, lock: bool = False
    ) -> Assignment | None:
        assignment = await self.session.get(
            models.Assignment, assignment_id, with_for_update=lock
        )
        if assignment is None:
            return None

        return to_domain(assignment)

    async def list(
        self, principal: Principal, query: AssignmentQuery
    ) -> AssignmentPage:
        return await self._page(query, visible_course_conditions(principal))

    async def first_page(self, course_id: UUID) -> AssignmentPage:
        return await self._page(AssignmentQuery(course_id=course_id), [])

    async def _page(
        self, query: AssignmentQuery, conditions: Sequence[ColumnElement[bool]]
    ) -> AssignmentPage:
        assignment = models.Assignment
        course = models.Course
        course_join = assignment.course_id == course.id

        if query.course_id is not None:
            conditions = [*conditions, assignment.course_id == query.course_id]

        total = await self.session.scalar(
            select(count())
            .select_from(assignment)
            .join(course, course_join)
            .where(*conditions)
        )

        created_order = (
            assignment.created_at.asc()
            if query.sort == "created_at:asc"
            else assignment.created_at.desc()
        )

        rows = await self.session.scalars(
            select(assignment)
            .join(course, course_join)
            .where(*conditions)
            .order_by(created_order, assignment.id.asc())
            .offset(query.offset)
            .limit(query.limit)
        )

        return AssignmentPage(
            data=[to_domain(row) for row in rows],
            total=total or 0,
        )

    async def add(self, values: AssignmentValues) -> Assignment:
        assignment = models.Assignment(
            course_id=values.course_id,
            title=values.title,
            description=values.description,
            attempts_limit=values.attempts_limit,
            date_start=values.date_start,
            date_end=values.date_end,
            materials_urls=values.materials_urls,
        )

        self.session.add(assignment)

        await self.session.flush()
        await self.session.refresh(assignment)

        return to_domain(assignment)

    async def update(
        self, assignment_id: UUID, changes: AssignmentChanges
    ) -> Assignment:
        assignment = await self.session.get(models.Assignment, assignment_id)
        if assignment is None:
            raise LookupError(assignment_id)

        if changes.title is not None:
            assignment.title = changes.title
        if changes.description is not None:
            assignment.description = changes.description
        if changes.date_start is not None:
            assignment.date_start = changes.date_start
        if changes.date_end is not None:
            assignment.date_end = changes.date_end
        if changes.attempts_limit is not None:
            assignment.attempts_limit = changes.attempts_limit
        if changes.materials_urls is not None:
            assignment.materials_urls = changes.materials_urls

        await self.session.flush()
        await self.session.refresh(assignment)

        return to_domain(assignment)

    async def has_submissions(self, assignment_id: UUID) -> bool:
        submission_id = await self.session.scalar(
            select(models.Submission.id)
            .where(
                models.Submission.assignment_id == assignment_id,
            )
            .limit(1)
        )

        return submission_id is not None

    async def delete(self, assignment_id: UUID) -> None:
        await self.session.execute(
            delete(models.Assignment).where(models.Assignment.id == assignment_id)
        )
