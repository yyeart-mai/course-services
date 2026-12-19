from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from types import TracebackType
from typing import Literal, Self
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest

from src.application.assignments import update_assignment
from src.application.checker import process_claimed_job
from src.application.courses import (
    create_course,
    delete_course,
    get_course,
    update_course,
)
from src.application.errors import ApplicationError, CheckerFailure
from src.application.idempotency import (
    CreatedResponse,
    IdempotencyScope,
    StoredResponse,
)
from src.application.ports import (
    AssignmentRepository,
    CheckJobOutbox,
    CourseRepository,
    IdempotencyRepository,
    ReviewRepository,
    SubmissionRepository,
)
from src.application.reviews import create_review, update_review
from src.application.submissions import create_submission
from src.core.roles import Role
from src.domain.assignments import (
    Assignment,
    AssignmentChanges,
    AssignmentPage,
    AssignmentQuery,
    AssignmentValues,
)
from src.domain.check_jobs import CheckJob, ClaimedJob
from src.domain.courses import (
    Course,
    CourseChanges,
    CoursePage,
    CourseQuery,
    CourseValues,
    Principal,
)
from src.domain.reviews import Review, ReviewChanges, ReviewValues
from src.domain.submissions import (
    Artifact,
    Submission,
    SubmissionValues,
)


class FakeCourseRepository:
    def __init__(
        self,
        courses: dict[UUID, Course] | None = None,
        students: set[tuple[UUID, UUID]] | None = None,
        courses_ids: set[UUID] | None = None,
    ) -> None:
        self.courses = courses if courses is not None else {}
        self.students = students if students is not None else set()
        self.courses_ids = courses_ids if courses_ids is not None else set()

    async def get(self, course_id: UUID, *, lock: bool = False) -> Course | None:
        return self.courses.get(course_id)

    async def visibility(self, course_id: UUID, principal: Principal) -> bool | None:
        raise NotImplementedError

    async def latest_active(self, limit: int) -> list[Course]:
        raise NotImplementedError

    async def is_enrolled(self, student_id: UUID, course_id: UUID) -> bool:
        return (student_id, course_id) in self.students

    async def has_assignments(self, course_id: UUID) -> bool:
        return course_id in self.courses_ids

    async def delete(self, course_id: UUID) -> None:
        self.courses.pop(course_id, None)
        self.students = {pair for pair in self.students if pair[1] != course_id}

    async def list(self, principal: Principal, query: CourseQuery) -> CoursePage:
        raise NotImplementedError

    async def teacher_role(self, teacher_id: UUID) -> Role | None:
        raise NotImplementedError

    async def update(self, course_id: UUID, changes: CourseChanges) -> Course:
        raise NotImplementedError

    async def add(self, values: CourseValues) -> Course:
        raise NotImplementedError


class FakeUnitOfWork:
    def __init__(
        self,
        courses: CourseRepository,
        idempotency: IdempotencyRepository | None = None,
        assignments: AssignmentRepository | None = None,
        submissions: SubmissionRepository | None = None,
        check_jobs: CheckJobOutbox | None = None,
        reviews: ReviewRepository | None = None,
    ) -> None:
        self.courses = courses
        self.idempotency = idempotency if idempotency else FakeIdempotencyRepository()
        self.assignments = assignments if assignments else FakeAssignmentRepository()
        self.submissions = submissions if submissions else FakeSubmissionRepository()
        self.check_jobs = check_jobs if check_jobs else FakeCheckJobOutbox()
        self.reviews = reviews if reviews else FakeReviewRepository()

        self.committed: bool = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        pass

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        pass


class FakeIdempotencyRepository:
    async def lock(self, scope: IdempotencyScope) -> None:
        raise NotImplementedError

    async def get(self, scope: IdempotencyScope) -> StoredResponse | None:
        raise NotImplementedError

    async def add(self, scope: IdempotencyScope, result: StoredResponse) -> None:
        raise NotImplementedError


class FakeAssignmentRepository:
    async def first_page(self, course_id: UUID) -> AssignmentPage:
        raise NotImplementedError

    async def get(
        self, assignment_id: UUID, *, lock: bool = False
    ) -> Assignment | None:
        raise NotImplementedError

    async def list(
        self, principal: Principal, query: AssignmentQuery
    ) -> AssignmentPage:
        raise NotImplementedError

    async def add(self, values: AssignmentValues) -> Assignment:
        raise NotImplementedError

    async def update(
        self, assignment_id: UUID, changes: AssignmentChanges
    ) -> Assignment:
        raise NotImplementedError

    async def has_submissions(self, assignment_id: UUID) -> bool:
        raise NotImplementedError

    async def delete(self, assignment_id: UUID) -> None:
        raise NotImplementedError


class FakeSubmissionRepository:
    async def get(
        self, submission_id: UUID, *, lock: bool = False
    ) -> Submission | None:
        raise NotImplementedError

    async def get_review_id(self, submission_id: UUID) -> UUID | None:
        raise NotImplementedError

    async def has_artifacts(self, submission_id: UUID) -> bool:
        raise NotImplementedError

    async def list_artifacts(self, submission_id: UUID) -> list[Artifact]:
        raise NotImplementedError

    async def count_attempts(self, assignment_id: UUID, student_id: UUID) -> int:
        raise NotImplementedError

    async def add(self, values: SubmissionValues, *, student_id: UUID) -> Submission:
        raise NotImplementedError

    async def set_status(self, submission_id: UUID, status: str) -> None:
        raise NotImplementedError

    async def add_artifacts(
        self, submission_id: UUID, artifacts: list[Artifact]
    ) -> None:
        raise NotImplementedError

    async def set_status_many(
        self, submission_ids: Sequence[UUID], status: str
    ) -> None:
        raise NotImplementedError


class FakeCheckJobOutbox:
    async def enqueue(self, submission_id: UUID) -> None:
        raise NotImplementedError

    async def lock_next_pending(self, now: datetime) -> CheckJob | None:
        raise NotImplementedError

    async def mark_running(
        self, job_id: UUID, *, attempt: int, leased_until: datetime
    ) -> None:
        raise NotImplementedError

    async def lock_expired(self, now: datetime) -> list[CheckJob]:
        raise NotImplementedError

    async def record_failure(
        self,
        job_id: UUID,
        *,
        status: Literal["PENDING", "FAILED"],
        last_error: str,
        next_run_at: datetime | None = None,
    ) -> None:
        raise NotImplementedError

    async def get(self, job_id: UUID, *, lock: bool = False) -> CheckJob | None:
        raise NotImplementedError

    async def mark_done(self, job_id: UUID) -> None:
        raise NotImplementedError

    async def record_failure_many(
        self,
        job_ids: Sequence[UUID],
        *,
        status: Literal["PENDING", "FAILED"],
        last_error: str,
        next_run_at: datetime | None = None,
    ) -> None:
        raise NotImplementedError


class FakeReviewRepository:
    async def get_by_submission_id(
        self, submission_id: UUID, *, lock: bool = False
    ) -> Review | None:
        raise NotImplementedError

    async def add_manual(self, submission_id: UUID, values: ReviewValues) -> Review:
        raise NotImplementedError

    async def update_manual(
        self, submission_id: UUID, changes: ReviewChanges
    ) -> Review | None:
        raise NotImplementedError

    async def save_auto(
        self,
        submission_id: UUID,
        values: ReviewValues,
        *,
        review_id: UUID | None = None,
    ) -> None:
        raise NotImplementedError


@pytest.fixture
def course() -> Course:
    now = datetime(2026, 12, 4, tzinfo=timezone.utc)
    return Course(
        id=uuid4(),
        title="Backend development",
        description="A course on backend development with Python.",
        teacher_id=uuid4(),
        status="DRAFT",
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_get_course_admin_success(course: Course) -> None:
    repository = FakeCourseRepository(courses={course.id: course})
    fake_uow = FakeUnitOfWork(repository)
    admin = Principal(id=uuid4(), role=Role.ADMIN)

    result = await get_course(lambda: fake_uow, course.id, admin)

    assert result == course


@pytest.mark.asyncio
async def test_get_course_not_found() -> None:
    fake_uow = FakeUnitOfWork(FakeCourseRepository())
    admin = Principal(id=uuid4(), role=Role.ADMIN)

    with pytest.raises(ApplicationError) as exc_info:
        await get_course(lambda: fake_uow, uuid4(), admin)

    assert exc_info.value.code == "COURSE_NOT_FOUND"


@pytest.mark.asyncio
@pytest.mark.parametrize("is_owner", [True, False], ids=["own-course", "other-course"])
async def test_get_course_professor_access(course: Course, is_owner: bool) -> None:
    professor = Principal(
        id=course.teacher_id if is_owner else uuid4(), role=Role.PROFESSOR
    )
    fake_uow = FakeUnitOfWork(FakeCourseRepository(courses={course.id: course}))

    if is_owner:
        assert await get_course(lambda: fake_uow, course.id, professor) == course
    else:
        with pytest.raises(ApplicationError) as exc_info:
            await get_course(lambda: fake_uow, course.id, professor)
        assert exc_info.value.code == "ACCESS_DENIED"


@pytest.mark.asyncio
@pytest.mark.parametrize("is_active", [True, False], ids=["active", "draft"])
async def test_get_course_enrolled_student_access(
    course: Course, is_active: bool
) -> None:
    course.status = "ACTIVE" if is_active else "DRAFT"
    student = Principal(id=uuid4(), role=Role.STUDENT)
    repository = FakeCourseRepository(
        courses={course.id: course}, students={(student.id, course.id)}
    )
    fake_uow = FakeUnitOfWork(repository)

    if is_active:
        assert await get_course(lambda: fake_uow, course.id, student) == course
    else:
        with pytest.raises(ApplicationError) as exc_info:
            await get_course(lambda: fake_uow, course.id, student)
        assert exc_info.value.code == "ACCESS_DENIED"


@pytest.mark.asyncio
async def test_delete_course_success(course: Course) -> None:
    student_id = uuid4()
    unrelated_enrollment = (student_id, uuid4())
    repository = FakeCourseRepository(
        courses={course.id: course},
        students={(student_id, course.id), unrelated_enrollment},
    )
    fake_uow = FakeUnitOfWork(repository)
    admin = Principal(id=uuid4(), role=Role.ADMIN)

    await delete_course(lambda: fake_uow, course.id, admin)

    assert course.id not in repository.courses
    assert repository.students == {unrelated_enrollment}
    assert fake_uow.committed is True


@pytest.mark.asyncio
async def test_delete_course_with_assignments_is_rejected(course: Course) -> None:
    repository = FakeCourseRepository(
        courses={course.id: course}, courses_ids={course.id}
    )
    fake_uow = FakeUnitOfWork(repository)
    admin = Principal(id=uuid4(), role=Role.ADMIN)

    with pytest.raises(ApplicationError) as exc_info:
        await delete_course(lambda: fake_uow, course.id, admin)

    assert exc_info.value.code == "COURSE_HAS_ASSIGNMENTS"
    assert repository.courses[course.id] == course
    assert fake_uow.committed is False


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment(
        id=uuid4(),
        course_id=course.id,
        title="Lab",
        description="Submit the repository",
        date_start=course.created_at.date(),
        date_end=course.created_at.date(),
        attempts_limit=3,
        materials_urls=["https://example.com/material"],
        created_at=course.created_at,
        updated_at=course.updated_at,
    )


@pytest.fixture
def submission(assignment: Assignment) -> Submission:
    return Submission(
        id=uuid4(),
        assignment_id=assignment.id,
        student_id=uuid4(),
        repository_url="https://example.com/repository",
        status="SUBMITTED",
        submitted_at=assignment.created_at,
        created_at=assignment.created_at,
        updated_at=assignment.updated_at,
    )


@pytest.mark.asyncio
async def test_create_course_saves_encoded_response(course: Course) -> None:
    courses = AsyncMock(spec=FakeCourseRepository)
    courses.teacher_role.return_value = Role.PROFESSOR
    courses.add.return_value = course
    idempotency = AsyncMock(spec=FakeIdempotencyRepository)
    idempotency.get.return_value = None
    uow = FakeUnitOfWork(courses, idempotency=idempotency)
    admin = Principal(uuid4(), Role.ADMIN)
    key = uuid4()
    values = CourseValues(course.title, course.description, course.teacher_id)
    response = CreatedResponse(
        201, {"id": str(course.id)}, f"/api/v1/courses/{course.id}"
    )
    encode = Mock(return_value=response)

    assert await create_course(lambda: uow, admin, values, key, encode) is response

    scope = IdempotencyScope(admin.id, "POST", "/api/v1/courses", key)
    idempotency.lock.assert_awaited_once_with(scope)
    courses.teacher_role.assert_awaited_once_with(course.teacher_id)
    courses.add.assert_awaited_once_with(values)
    encode.assert_called_once_with(course)
    saved_scope, saved = idempotency.add.await_args.args
    assert saved_scope == scope
    assert saved.response is response
    assert uow.committed


@pytest.mark.asyncio
async def test_update_course_rejects_non_professor_teacher(course: Course) -> None:
    courses = AsyncMock(spec=FakeCourseRepository)
    courses.get.return_value = course
    courses.teacher_role.return_value = Role.STUDENT
    uow = FakeUnitOfWork(courses)
    changes = CourseChanges(teacher_id=uuid4())

    with pytest.raises(ApplicationError) as error:
        await update_course(
            lambda: uow, course.id, Principal(uuid4(), Role.ADMIN), changes
        )

    assert error.value.code == "TEACHER_ROLE_REQUIRED"
    courses.get.assert_awaited_once_with(course.id, lock=True)
    courses.update.assert_not_awaited()
    assert not uow.committed


@pytest.mark.asyncio
async def test_update_assignment_preserves_omitted_dates(
    course: Course, assignment: Assignment
) -> None:
    assignments = AsyncMock(spec=FakeAssignmentRepository)
    assignments.get.return_value = assignment
    assignments.update.return_value = replace(assignment, materials_urls=[])
    uow = FakeUnitOfWork(
        FakeCourseRepository({course.id: course}), assignments=assignments
    )
    changes = AssignmentChanges(materials_urls=[])

    result = await update_assignment(
        lambda: uow,
        assignment.id,
        Principal(course.teacher_id, Role.PROFESSOR),
        changes,
    )

    assignments.get.assert_awaited_once_with(assignment.id, lock=True)
    assignments.update.assert_awaited_once_with(
        assignment.id, AssignmentChanges(materials_urls=[])
    )
    assert changes == AssignmentChanges(materials_urls=[])
    assert result.materials_urls == []
    assert uow.committed


@pytest.mark.asyncio
@pytest.mark.parametrize("replay", [False, True], ids=["create", "replay"])
async def test_create_submission_queues_only_new_attempts(
    course: Course, assignment: Assignment, submission: Submission, replay: bool
) -> None:
    student = Principal(submission.student_id, Role.STUDENT)
    courses = FakeCourseRepository(
        {course.id: replace(course, status="ACTIVE")},
        students={(student.id, course.id)},
    )
    assignments = AsyncMock(spec=FakeAssignmentRepository)
    assignments.get.return_value = assignment
    submissions = AsyncMock(spec=FakeSubmissionRepository)
    submissions.count_attempts.return_value = assignment.attempts_limit - 1
    submissions.add.return_value = submission
    outbox = AsyncMock(spec=FakeCheckJobOutbox)
    idempotency = AsyncMock(spec=FakeIdempotencyRepository)
    response = CreatedResponse(
        201, {"id": str(submission.id)}, f"/api/v1/submissions/{submission.id}"
    )
    stored = StoredResponse("hash", response)
    idempotency.get.return_value = stored if replay else None
    uow = FakeUnitOfWork(
        courses,
        idempotency=idempotency,
        assignments=assignments,
        submissions=submissions,
        check_jobs=outbox,
    )
    today = (
        Mock(side_effect=AssertionError("Replay must bypass the clock"))
        if replay
        else Mock(return_value=assignment.date_end)
    )
    encode = Mock(return_value=response)
    values = SubmissionValues(assignment.id, submission.repository_url)
    key = uuid4()
    scope = IdempotencyScope(student.id, "POST", "/api/v1/submissions", key)

    result = await create_submission(
        lambda: uow,
        student,
        values,
        key=key,
        body_hash="hash",
        today=today,
        encode=encode,
    )

    assert result is response
    idempotency.lock.assert_awaited_once_with(scope)
    if replay:
        submissions.add.assert_not_awaited()
        outbox.enqueue.assert_not_awaited()
        idempotency.add.assert_not_awaited()
        encode.assert_not_called()
        assert not uow.committed
    else:
        submissions.count_attempts.assert_awaited_once_with(assignment.id, student.id)
        submissions.add.assert_awaited_once_with(values, student_id=student.id)
        outbox.enqueue.assert_awaited_once_with(submission.id)
        idempotency.add.assert_awaited_once_with(scope, stored)
        encode.assert_called_once_with(submission)
        assert uow.committed


@pytest.mark.asyncio
async def test_manual_review_update_locks_submission(
    course: Course, assignment: Assignment, submission: Submission
) -> None:
    assignments = AsyncMock(spec=FakeAssignmentRepository)
    assignments.get.return_value = assignment
    submissions = AsyncMock(spec=FakeSubmissionRepository)
    submissions.get.return_value = submission
    reviews = AsyncMock(spec=FakeReviewRepository)
    review = Review(
        id=uuid4(),
        submission_id=submission.id,
        type="manual",
        feedback="",
        status="FAILED",
        mark=Decimal("0"),
        created_at=assignment.created_at,
        updated_at=assignment.updated_at,
    )
    reviews.update_manual.return_value = review
    uow = FakeUnitOfWork(
        FakeCourseRepository({course.id: course}),
        assignments=assignments,
        submissions=submissions,
        reviews=reviews,
    )
    professor = Principal(course.teacher_id, Role.PROFESSOR)
    changes = ReviewChanges(mark=Decimal("0"))

    assert await update_review(lambda: uow, submission.id, professor, changes) is review

    submissions.get.assert_awaited_once_with(submission.id, lock=True)
    reviews.update_manual.assert_awaited_once_with(submission.id, changes)
    assert uow.committed


@pytest.mark.asyncio
async def test_create_review_rejects_existing_auto_review(
    course: Course, assignment: Assignment, submission: Submission
) -> None:
    assignments = AsyncMock(spec=FakeAssignmentRepository)
    assignments.get.return_value = assignment
    submissions = AsyncMock(spec=FakeSubmissionRepository)
    submissions.get.return_value = submission
    reviews = AsyncMock(spec=FakeReviewRepository)
    reviews.get_by_submission_id.return_value = Review(
        id=uuid4(),
        submission_id=submission.id,
        type="auto",
        feedback="Checked",
        status="PASSED",
        mark=Decimal("8"),
        created_at=assignment.created_at,
        updated_at=assignment.updated_at,
    )
    idempotency = AsyncMock(spec=FakeIdempotencyRepository)
    idempotency.get.return_value = None
    uow = FakeUnitOfWork(
        FakeCourseRepository({course.id: course}),
        idempotency=idempotency,
        assignments=assignments,
        submissions=submissions,
        reviews=reviews,
    )
    encode = Mock()

    with pytest.raises(ApplicationError) as error:
        await create_review(
            lambda: uow,
            submission.id,
            Principal(course.teacher_id, Role.PROFESSOR),
            ReviewValues("Manual", Decimal("9"), "PASSED"),
            key=uuid4(),
            body_hash="hash",
            encode=encode,
        )

    assert error.value.code == "REVIEW_ALREADY_EXISTS"
    reviews.add_manual.assert_not_awaited()
    idempotency.add.assert_not_awaited()
    encode.assert_not_called()
    assert not uow.committed


@pytest.mark.asyncio
@pytest.mark.parametrize("current", [True, False], ids=["current", "stale"])
async def test_checker_permanent_failure_respects_attempt(
    submission: Submission, current: bool
) -> None:
    outbox = AsyncMock(spec=FakeCheckJobOutbox)
    claimed = ClaimedJob(uuid4(), 1, submission.id, submission.repository_url)
    outbox.get.return_value = CheckJob(
        claimed.job_id, submission.id, 1 if current else 2, "RUNNING"
    )
    submissions = AsyncMock(spec=FakeSubmissionRepository)
    submissions.get.return_value = submission
    uow = FakeUnitOfWork(
        FakeCourseRepository(), submissions=submissions, check_jobs=outbox
    )
    checker = Mock()
    checker.check = AsyncMock(
        side_effect=CheckerFailure("INVALID_CHECKER_RESPONSE", retryable=False)
    )
    now = Mock(return_value=submission.submitted_at)

    failure = await process_claimed_job(
        lambda: uow, checker, claimed, max_attempts=3, now=now
    )
    assert failure is not None and not failure.retryable

    checker.check.assert_awaited_once_with(
        claimed.job_id, submission.id, submission.repository_url
    )
    outbox.mark_done.assert_not_awaited()
    submissions.add_artifacts.assert_not_awaited()
    if current:
        outbox.record_failure.assert_awaited_once_with(
            claimed.job_id, status="FAILED", last_error="INVALID_CHECKER_RESPONSE"
        )
        submissions.set_status.assert_awaited_once_with(submission.id, "FAILED")
        assert uow.committed
    else:
        outbox.record_failure.assert_not_awaited()
        submissions.set_status.assert_not_awaited()
        assert not uow.committed
