import asyncio
from decimal import Decimal
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, HttpUrl

from src.application.errors import CheckerFailure
from src.domain.check_jobs import CheckCompletion
from src.domain.reviews import ReviewValues
from src.domain.submissions import Artifact


class AutoReviewResult(BaseModel):

    feedback: str
    mark: float = Field(ge=0, le=10, multiple_of=0.01)
    status: Literal["PASSED", "FAILED"]


class ArtifactResult(BaseModel):

    name: str = Field(min_length=1)
    content_type: str = Field(min_length=1)
    download_url: HttpUrl


class CheckResult(BaseModel):

    submission_id: UUID
    status: Literal["COMPLETED"]
    review: AutoReviewResult | None = None
    artifacts: list[ArtifactResult] = Field(default_factory=list)


async def call_checker(
    client: httpx.AsyncClient,
    checker_url: str,
    submission_id: UUID,
    repository_url: str,
) -> CheckResult:
    response = await client.post(
        checker_url,
        json={
            "submission_id": str(submission_id),
            "repository_url": repository_url,
        },
    )

    response.raise_for_status()

    return CheckResult.model_validate(response.json())


def to_check_completion(result: CheckResult) -> CheckCompletion:
    review = result.review
    return CheckCompletion(
        submission_id=result.submission_id,
        status=result.status,
        review=(
            ReviewValues(
                feedback=review.feedback,
                mark=Decimal(str(review.mark)),
                status=review.status,
            )
            if review is not None
            else None
        ),
        artifacts=[
            Artifact(
                name=item.name,
                content_type=item.content_type,
                download_url=str(item.download_url),
            )
            for item in result.artifacts
        ],
    )


class HttpChecker:
    def __init__(
        self,
        client: httpx.AsyncClient,
        checker_url: str,
        timeout_seconds: float,
    ) -> None:
        self.client = client
        self.checker_url = checker_url
        self.timeout_seconds = timeout_seconds

    async def check(self, submission_id: UUID, repository_url: str) -> CheckCompletion:
        try:
            async with asyncio.timeout(self.timeout_seconds):
                result = await call_checker(
                    self.client,
                    self.checker_url,
                    submission_id,
                    repository_url,
                )
            return to_check_completion(result)

        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            raise CheckerFailure(f"UPSTREAM_{status}", retryable=status >= 500) from e

        except (httpx.TimeoutException, TimeoutError) as e:
            raise CheckerFailure("TIMEOUT", retryable=True) from e

        except httpx.RequestError as e:
            raise CheckerFailure("NETWORK_ERROR", retryable=True) from e

        except ValueError as e:
            raise CheckerFailure("INVALID_CHECKER_RESPONSE", retryable=False) from e
