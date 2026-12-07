from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core import models
from src.domain.reviews import Review, ReviewChanges, ReviewValues


def to_domain(orm: models.Review) -> Review:
    return Review(
        orm.id,
        orm.submission_id,
        orm.type,
        orm.feedback,
        orm.status,
        orm.mark,
        orm.created_at,
        orm.updated_at,
    )


class SqlAlchemyReviewRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_submission_id(
        self, submission_id: UUID, *, lock: bool = False
    ) -> Review | None:
        statement = select(models.Review).where(
            models.Review.submission_id == submission_id,
        )
        if lock:
            statement = statement.with_for_update()

        review = await self.session.scalar(statement)
        if review is None:
            return None

        return to_domain(review)

    async def add_manual(self, submission_id: UUID, values: ReviewValues) -> Review:
        review = models.Review(
            type="manual",
            feedback=values.feedback,
            mark=values.mark,
            status=values.status,
            submission_id=submission_id,
        )

        self.session.add(review)

        await self.session.flush()
        await self.session.refresh(review)

        return to_domain(review)

    async def update_manual(
        self, submission_id: UUID, changes: ReviewChanges
    ) -> Review | None:
        review = await self.session.scalar(
            select(models.Review)
            .where(models.Review.submission_id == submission_id)
            .with_for_update()
        )
        if review is None:
            return None

        if changes.status is not None:
            review.status = changes.status
        if changes.feedback is not None:
            review.feedback = changes.feedback
        if changes.mark is not None:
            review.mark = changes.mark
        review.type = "manual"

        await self.session.flush()
        await self.session.refresh(review)

        return to_domain(review)

    async def save_auto(
        self,
        submission_id: UUID,
        values: ReviewValues,
        *,
        review_id: UUID | None = None,
    ) -> None:
        if review_id is None:
            orm = models.Review(
                submission_id=submission_id,
                type="auto",
                feedback=values.feedback,
                mark=values.mark,
                status=values.status,
            )

            self.session.add(orm)

            return

        review = await self.session.get(models.Review, review_id)
        if review is None:
            raise RuntimeError(f"Review with id {review_id} not found")

        review.feedback = values.feedback
        review.mark = values.mark
        review.status = values.status

        await self.session.flush()
        await self.session.refresh(review)
