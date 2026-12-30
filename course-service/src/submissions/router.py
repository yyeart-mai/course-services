from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from src.application import reviews as reviews_use_case
from src.application import submissions as submissions_use_case
from src.application.idempotency import CreatedResponse, request_hash
from src.application.ports import UnitOfWorkFactory
from src.core.roles import Role
from src.domain.reviews import Review, ReviewChanges, ReviewValues
from src.domain.submissions import Submission, SubmissionValues
from src.reviews.schemas import ReviewCreate, ReviewPatch, ReviewRead
from src.submissions.schemas import ArtifactRead, SubmissionCreate, SubmissionRead
from src.web.dependencies import (
    Principal,
    get_uow_factory,
    require_roles,
)
from src.web.errors import documented_created, documented_errors
from src.web.idempotency import IDEMPOTENCY_HEADER, get_idempotency_key

submissions_router = APIRouter(
    prefix="/api/v1/submissions",
)


def today_in_moscow() -> date:
    return datetime.now(ZoneInfo("Europe/Moscow")).date()


def encode_created_submission(submission: Submission) -> CreatedResponse:
    body = SubmissionRead.model_validate(
        {**asdict(submission), "review_id": None, "artifacts_url": None}
    ).model_dump(mode="json")

    return CreatedResponse(
        201,
        body,
        f"/api/v1/submissions/{submission.id}",
    )


@submissions_router.post(
    "",
    response_model=SubmissionRead,
    status_code=201,
    responses=documented_created(401, 403, 404, 409, 422),
    openapi_extra=IDEMPOTENCY_HEADER,
    operation_id="create_submission",
    tags=["Submissions"],
)
async def create_submission(
    body: SubmissionCreate,
    principal: Annotated[Principal, Depends(require_roles(Role.STUDENT))],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
    key: Annotated[UUID, Depends(get_idempotency_key)],
) -> JSONResponse:
    body_hash = request_hash(body.model_dump(mode="json"))

    values = SubmissionValues(body.assignment_id, str(body.repository_url))

    result = await submissions_use_case.create_submission(
        uow_factory,
        principal,
        values,
        key=key,
        body_hash=body_hash,
        today=today_in_moscow,
        encode=encode_created_submission,
    )

    return JSONResponse(
        status_code=result.status,
        content=result.body,
        headers={"Location": result.location},
    )


@submissions_router.get(
    "/{id}",
    response_model=SubmissionRead,
    responses=documented_errors(401, 403, 404, 422),
    operation_id="get_submission",
    tags=["Submissions"],
)
async def get_submission(
    id: UUID,
    request: Request,
    principal: Annotated[
        Principal, Depends(require_roles(Role.PROFESSOR, Role.STUDENT))
    ],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
) -> SubmissionRead:
    details = await submissions_use_case.get_submission(uow_factory, id, principal)

    artifacts_url = (
        str(request.url_for("get_artifacts", id=id)) if details.has_artifacts else None
    )

    return SubmissionRead.model_validate(
        {
            **asdict(details.submission),
            "review_id": details.review_id,
            "artifacts_url": artifacts_url,
        }
    )


@submissions_router.get(
    "/{id}/artifacts",
    operation_id="get_artifacts",
    tags=["Artifacts"],
    response_model=list[ArtifactRead],
    responses=documented_errors(401, 403, 404, 422),
)
async def get_artifacts(
    id: UUID,
    principal: Annotated[
        Principal, Depends(require_roles(Role.PROFESSOR, Role.STUDENT))
    ],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
) -> list[ArtifactRead]:
    artifacts = await submissions_use_case.get_artifacts(uow_factory, id, principal)

    return [ArtifactRead.model_validate(artifact) for artifact in artifacts]


@submissions_router.get(
    "/{id}/review",
    response_model=ReviewRead,
    responses=documented_errors(401, 403, 404, 422),
    operation_id="get_review",
    tags=["Reviews"],
)
async def get_review(
    id: UUID,
    principal: Annotated[
        Principal, Depends(require_roles(Role.PROFESSOR, Role.STUDENT))
    ],
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
) -> ReviewRead:
    review = await reviews_use_case.get_review(uow_factory, id, principal)

    return ReviewRead.model_validate(review)


def encode_created_review(review: Review) -> CreatedResponse:
    return CreatedResponse(
        201,
        ReviewRead.model_validate(review).model_dump(mode="json"),
        f"/api/v1/submissions/{review.submission_id}/review",
    )


@submissions_router.post(
    "/{id}/review",
    response_model=ReviewRead,
    status_code=201,
    responses=documented_created(401, 403, 404, 409, 422),
    openapi_extra=IDEMPOTENCY_HEADER,
    operation_id="create_review",
    tags=["Reviews"],
)
async def create_review(
    id: UUID,
    principal: Annotated[Principal, Depends(require_roles(Role.PROFESSOR))],
    body: ReviewCreate,
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
    key: Annotated[UUID, Depends(get_idempotency_key)],
) -> JSONResponse:
    values = ReviewValues(
        body.feedback,
        Decimal(str(body.mark)),
        body.status,
    )

    body_hash = request_hash(body.model_dump(mode="json"))

    result = await reviews_use_case.create_review(
        uow_factory,
        id,
        principal,
        values,
        key=key,
        body_hash=body_hash,
        encode=encode_created_review,
    )

    return JSONResponse(
        status_code=result.status,
        content=result.body,
        headers={"Location": result.location},
    )


@submissions_router.patch(
    "/{id}/review",
    response_model=ReviewRead,
    responses=documented_errors(401, 403, 404, 422),
    operation_id="update_review",
    tags=["Reviews"],
)
async def update_review(
    id: UUID,
    principal: Annotated[Principal, Depends(require_roles(Role.PROFESSOR))],
    body: ReviewPatch,
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
) -> ReviewRead:
    changes = ReviewChanges(
        body.feedback,
        Decimal(str(body.mark)) if body.mark is not None else None,
        body.status,
    )

    review = await reviews_use_case.update_review(uow_factory, id, principal, changes)

    return ReviewRead.model_validate(review)
