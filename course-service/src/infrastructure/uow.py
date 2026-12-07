from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.ports import (
    AssignmentRepository,
    CheckJobOutbox,
    CourseRepository,
    IdempotencyRepository,
    ReviewRepository,
    SubmissionRepository,
)
from src.infrastructure.assignments import SqlAlchemyAssignmentRepository
from src.infrastructure.check_jobs import SqlAlchemyCheckJobOutbox
from src.infrastructure.courses import SqlAlchemyCourseRepository
from src.infrastructure.idempotency import SqlAlchemyIdempotencyRepository
from src.infrastructure.reviews import SqlAlchemyReviewRepository
from src.infrastructure.submissions import SqlAlchemySubmissionRepository


class SqlAlchemyUnitOfWork:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.session = sessions()
        self.courses: CourseRepository = SqlAlchemyCourseRepository(self.session)
        self.idempotency: IdempotencyRepository = SqlAlchemyIdempotencyRepository(
            self.session
        )
        self.assignments: AssignmentRepository = SqlAlchemyAssignmentRepository(
            self.session
        )
        self.submissions: SubmissionRepository = SqlAlchemySubmissionRepository(
            self.session
        )
        self.check_jobs: CheckJobOutbox = SqlAlchemyCheckJobOutbox(self.session)
        self.reviews: ReviewRepository = SqlAlchemyReviewRepository(self.session)

    async def __aenter__(self) -> Self:
        await self.session.begin()
        return self

    async def commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        try:
            await self.rollback()
        finally:
            await self.session.close()
