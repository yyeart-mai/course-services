from collections.abc import Callable, Sequence
from datetime import datetime
from types import TracebackType
from typing import Literal, Protocol, Self
from uuid import UUID

from src.application.idempotency import IdempotencyScope, StoredResponse
from src.core.roles import Role
from src.domain.assignments import (
    Assignment,
    AssignmentChanges,
    AssignmentPage,
    AssignmentQuery,
    AssignmentValues,
)
from src.domain.check_jobs import CheckCompletion, CheckJob
from src.domain.courses import (
    Course,
    CourseChanges,
    CoursePage,
    CourseQuery,
    CourseValues,
    Principal,
)
from src.domain.reviews import Review, ReviewChanges, ReviewValues
from src.domain.submissions import Artifact, Submission, SubmissionValues


class CourseRepository(Protocol):
    async def get(self, course_id: UUID, *, lock: bool = False) -> Course | None: ...
    async def is_enrolled(self, student_id: UUID, course_id: UUID) -> bool: ...
    async def has_assignments(self, course_id: UUID) -> bool: ...
    async def delete(self, course_id: UUID) -> None: ...
    async def list(self, principal: Principal, query: CourseQuery) -> CoursePage: ...
    async def teacher_role(self, teacher_id: UUID) -> Role | None: ...
    async def update(self, course_id: UUID, changes: CourseChanges) -> Course: ...
    async def add(self, values: CourseValues) -> Course: ...


class UnitOfWork(Protocol):
    courses: CourseRepository
    idempotency: IdempotencyRepository
    assignments: AssignmentRepository
    submissions: SubmissionRepository
    check_jobs: CheckJobOutbox
    reviews: ReviewRepository

    async def __aenter__(self) -> Self: ...
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...
    async def commit(self) -> None: ...
    async def rollback(self) -> None: ...


UnitOfWorkFactory = Callable[[], UnitOfWork]


class IdempotencyRepository(Protocol):
    async def lock(self, scope: IdempotencyScope) -> None: ...
    async def get(self, scope: IdempotencyScope) -> StoredResponse | None: ...
    async def add(self, scope: IdempotencyScope, result: StoredResponse) -> None: ...


class AssignmentRepository(Protocol):
    async def get(
        self, assignment_id: UUID, *, lock: bool = False
    ) -> Assignment | None: ...
    async def list(
        self, principal: Principal, query: AssignmentQuery
    ) -> AssignmentPage: ...
    async def add(self, values: AssignmentValues) -> Assignment: ...
    async def update(
        self, assignment_id: UUID, changes: AssignmentChanges
    ) -> Assignment: ...
    async def has_submissions(self, assignment_id: UUID) -> bool: ...
    async def delete(self, assignment_id: UUID) -> None: ...


class SubmissionRepository(Protocol):
    async def get(
        self, submission_id: UUID, *, lock: bool = False
    ) -> Submission | None: ...
    async def get_review_id(self, submission_id: UUID) -> UUID | None: ...
    async def has_artifacts(self, submission_id: UUID) -> bool: ...
    async def list_artifacts(self, submission_id: UUID) -> list[Artifact]: ...
    async def count_attempts(self, assignment_id: UUID, student_id: UUID) -> int: ...
    async def add(
        self, values: SubmissionValues, *, student_id: UUID
    ) -> Submission: ...
    async def set_status(self, submission_id: UUID, status: str) -> None: ...
    async def add_artifacts(
        self, submission_id: UUID, artifacts: list[Artifact]
    ) -> None: ...
    async def set_status_many(
        self, submission_ids: Sequence[UUID], status: str
    ) -> None: ...


class CheckJobOutbox(Protocol):
    async def enqueue(self, submission_id: UUID) -> None: ...
    async def lock_next_pending(self, now: datetime) -> CheckJob | None: ...
    async def mark_running(
        self, job_id: UUID, *, attempt: int, leased_until: datetime
    ) -> None: ...
    async def lock_expired(self, now: datetime) -> list[CheckJob]: ...
    async def record_failure(
        self,
        job_id: UUID,
        *,
        status: Literal["PENDING", "FAILED"],
        last_error: str,
        next_run_at: datetime | None = None,
    ) -> None: ...
    async def get(self, job_id: UUID, *, lock: bool = False) -> CheckJob | None: ...
    async def mark_done(self, job_id: UUID) -> None: ...
    async def record_failure_many(
        self,
        job_ids: Sequence[UUID],
        *,
        status: Literal["PENDING", "FAILED"],
        last_error: str,
        next_run_at: datetime | None = None,
    ) -> None: ...


class ReviewRepository(Protocol):
    async def get_by_submission_id(
        self, submission_id: UUID, *, lock: bool = False
    ) -> Review | None: ...
    async def add_manual(self, submission_id: UUID, values: ReviewValues) -> Review: ...
    async def update_manual(
        self, submission_id: UUID, changes: ReviewChanges
    ) -> Review | None: ...
    async def save_auto(
        self,
        submission_id: UUID,
        values: ReviewValues,
        *,
        review_id: UUID | None = None,
    ) -> None: ...


class Checker(Protocol):
    async def check(
        self, submission_id: UUID, repository_url: str
    ) -> CheckCompletion: ...
