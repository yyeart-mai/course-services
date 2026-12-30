from collections.abc import Callable
from uuid import UUID

from src.application.errors import ApplicationError
from src.application.idempotency import (
    CreatedResponse,
    IdempotencyScope,
    StoredResponse,
    find_replay,
)
from src.application.ports import UnitOfWorkFactory
from src.application.submissions import require_submission_access
from src.core.roles import Role
from src.domain.courses import Principal
from src.domain.reviews import Review, ReviewChanges, ReviewValues


async def get_review(
    uow_factory: UnitOfWorkFactory,
    submission_id: UUID,
    principal: Principal,
) -> Review:
    async with uow_factory() as uow:
        await require_submission_access(uow, submission_id, principal)

        review = await uow.reviews.get_by_submission_id(submission_id)
        if review is None:
            raise ApplicationError("REVIEW_NOT_FOUND", "Review not found")

        return review


# Keep the submission ID, idempotency inputs, and response encoder explicit.
# pylint: disable-next=too-many-arguments
async def create_review(
    uow_factory: UnitOfWorkFactory,
    submission_id: UUID,
    principal: Principal,
    values: ReviewValues,
    *,
    key: UUID,
    body_hash: str,
    encode: Callable[[Review], CreatedResponse],
) -> CreatedResponse:
    if principal.role != Role.PROFESSOR:
        raise ApplicationError("ACCESS_DENIED", "No access to this operation")

    async with uow_factory() as uow:
        await require_submission_access(uow, submission_id, principal)

        scope = IdempotencyScope(
            principal.id,
            "POST",
            f"/api/v1/submissions/{submission_id}/review",
            key,
        )
        cached_response = await find_replay(uow.idempotency, scope, body_hash)
        if cached_response is not None:
            return cached_response

        await require_submission_access(uow, submission_id, principal, lock=True)

        exists = await uow.reviews.get_by_submission_id(submission_id) is not None
        if exists:
            raise ApplicationError("REVIEW_ALREADY_EXISTS", "Review already exists")

        review = await uow.reviews.add_manual(submission_id, values)

        result = encode(review)

        await uow.idempotency.add(scope, StoredResponse(body_hash, result))

        await uow.commit()

        return result


async def update_review(
    uow_factory: UnitOfWorkFactory,
    submission_id: UUID,
    principal: Principal,
    changes: ReviewChanges,
) -> Review:
    if principal.role != Role.PROFESSOR:
        raise ApplicationError("ACCESS_DENIED", "No access to this operation")

    async with uow_factory() as uow:
        await require_submission_access(uow, submission_id, principal, lock=True)

        review = await uow.reviews.update_manual(submission_id, changes)
        if review is None:
            raise ApplicationError("REVIEW_NOT_FOUND", "Review not found")

        await uow.commit()

        return review
