from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.functions import count

from src.core import models
from src.domain.submissions import (
    Artifact,
    Submission,
    SubmissionValues,
)


def to_domain(orm: models.Submission) -> Submission:
    return Submission(
        orm.id,
        orm.assignment_id,
        orm.student_id,
        orm.repository_url,
        orm.status,
        orm.submitted_at,
        orm.created_at,
        orm.updated_at,
    )


def artifact_to_domain(orm: models.Artifact) -> Artifact:
    return Artifact(
        orm.name,
        orm.content_type,
        orm.download_url,
    )


class SqlAlchemySubmissionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(
        self, submission_id: UUID, *, lock: bool = False
    ) -> Submission | None:
        submission = await self.session.get(
            models.Submission, submission_id, with_for_update=lock
        )
        if submission is None:
            return None

        return to_domain(submission)

    async def get_review_id(self, submission_id: UUID) -> UUID | None:
        review_id = await self.session.scalar(
            select(models.Review.id).where(models.Review.submission_id == submission_id)
        )

        return review_id

    async def has_artifacts(self, submission_id: UUID) -> bool:
        artifact_id = await self.session.scalar(
            select(models.Artifact.id)
            .where(models.Artifact.submission_id == submission_id)
            .limit(1)
        )

        return artifact_id is not None

    async def list_artifacts(self, submission_id: UUID) -> list[Artifact]:
        rows = await self.session.scalars(
            select(models.Artifact).where(
                models.Artifact.submission_id == submission_id
            )
        )

        return [artifact_to_domain(row) for row in rows]

    async def count_attempts(self, assignment_id: UUID, student_id: UUID) -> int:
        statement = (
            select(count())
            .select_from(models.Submission)
            .where(
                models.Submission.assignment_id == assignment_id,
                models.Submission.student_id == student_id,
            )
        )

        cnt = await self.session.scalar(statement)

        return cnt or 0

    async def add(self, values: SubmissionValues, *, student_id: UUID) -> Submission:
        submission = models.Submission(
            assignment_id=values.assignment_id,
            repository_url=values.repository_url,
            status="SUBMITTED",
            student_id=student_id,
        )

        self.session.add(submission)

        await self.session.flush()
        await self.session.refresh(submission)

        return to_domain(submission)

    async def set_status(self, submission_id: UUID, status: str) -> None:
        submission = await self.session.get(models.Submission, submission_id)
        if submission is None:
            raise RuntimeError(f"Submission with id {submission_id} not found")

        submission.status = status

        await self.session.flush()
        await self.session.refresh(submission)

    async def add_artifacts(
        self, submission_id: UUID, artifacts: list[Artifact]
    ) -> None:
        for artifact in artifacts:
            orm = models.Artifact(
                submission_id=submission_id,
                name=artifact.name,
                content_type=artifact.content_type,
                download_url=artifact.download_url,
            )

            self.session.add(orm)

    async def set_status_many(
        self, submission_ids: Sequence[UUID], status: str
    ) -> None:
        if not submission_ids:
            return

        statement = (
            update(models.Submission)
            .where(models.Submission.id.in_(submission_ids))
            .values(status=status)
            .returning(models.Submission.id)
        )

        updated_ids = set(await self.session.scalars(statement))
        missing_ids = set(submission_ids) - updated_ids

        if missing_ids:
            raise RuntimeError(f"Submissions not found: {missing_ids}")
