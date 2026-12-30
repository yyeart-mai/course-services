from collections.abc import Callable
from datetime import date
from uuid import UUID

from src.application.assignments import require_assignment_access
from src.application.courses import require_course_access
from src.application.errors import ApplicationError
from src.application.idempotency import (
    CreatedResponse,
    IdempotencyScope,
    StoredResponse,
    find_replay,
)
from src.application.ports import UnitOfWork, UnitOfWorkFactory
from src.core.roles import Role
from src.domain.courses import Principal
from src.domain.submissions import (
    Artifact,
    Submission,
    SubmissionDetails,
    SubmissionValues,
)


async def require_submission_access(
    uow: UnitOfWork,
    submission_id: UUID,
    principal: Principal,
    *,
    lock: bool = False,
) -> Submission:
    if principal.role == Role.ADMIN:
        raise ApplicationError("ACCESS_DENIED", "No access to this submission")

    submission = await uow.submissions.get(submission_id, lock=lock)
    if submission is None:
        raise ApplicationError("SUBMISSION_NOT_FOUND", "Submission not found")

    match principal.role:
        case Role.PROFESSOR:
            await require_assignment_access(
                uow,
                submission.assignment_id,
                principal,
            )
            return submission

        case Role.STUDENT:
            if principal.id == submission.student_id:
                return submission

    raise ApplicationError("ACCESS_DENIED", "No access to this submission")


async def get_submission(
    uow_factory: UnitOfWorkFactory,
    submission_id: UUID,
    principal: Principal,
) -> SubmissionDetails:
    async with uow_factory() as uow:
        submission = await require_submission_access(uow, submission_id, principal)
        review_id = await uow.submissions.get_review_id(submission_id)
        has_artifacts = await uow.submissions.has_artifacts(submission_id)

        return SubmissionDetails(submission, review_id, has_artifacts)


async def get_artifacts(
    uow_factory: UnitOfWorkFactory,
    submission_id: UUID,
    principal: Principal,
) -> list[Artifact]:
    async with uow_factory() as uow:
        await require_submission_access(uow, submission_id, principal)

        return await uow.submissions.list_artifacts(submission_id)


# Keep the idempotency inputs and the injected clock and encoder explicit.
# pylint: disable-next=too-many-arguments
async def create_submission(
    uow_factory: UnitOfWorkFactory,
    principal: Principal,
    values: SubmissionValues,
    *,
    key: UUID,
    body_hash: str,
    today: Callable[[], date],
    encode: Callable[[Submission], CreatedResponse],
) -> CreatedResponse:
    if principal.role != Role.STUDENT:
        raise ApplicationError("ACCESS_DENIED", "No access to this operation")

    async with uow_factory() as uow:
        await require_assignment_access(uow, values.assignment_id, principal)

        scope = IdempotencyScope(principal.id, "POST", "/api/v1/submissions", key)
        cached_response = await find_replay(uow.idempotency, scope, body_hash)
        if cached_response is not None:
            return cached_response

        assignment = await require_assignment_access(
            uow, values.assignment_id, principal, lock=True
        )
        course = await require_course_access(
            uow.courses, assignment.course_id, principal, lock=True
        )

        if course.status != "ACTIVE":
            raise ApplicationError("COURSE_NOT_ACTIVE", "Course is not active")

        current_date = today()
        if current_date < assignment.date_start:
            raise ApplicationError(
                "SUBMISSION_NOT_STARTED", "Submission has not started"
            )
        if current_date > assignment.date_end:
            raise ApplicationError(
                "SUBMISSION_DEADLINE_PASSED", "Submission deadline passed"
            )

        if (
            await uow.submissions.count_attempts(assignment.id, principal.id)
            >= assignment.attempts_limit
        ):
            raise ApplicationError(
                "SUBMISSION_LIMIT_REACHED", "Submission limit reached"
            )

        submission = await uow.submissions.add(values, student_id=principal.id)

        await uow.check_jobs.enqueue(submission.id)

        result = encode(submission)

        await uow.idempotency.add(scope, StoredResponse(body_hash, result))

        await uow.commit()

        return result
