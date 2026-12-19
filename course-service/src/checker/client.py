import asyncio
from decimal import Decimal
from uuid import UUID

import httpx
from pydantic import AnyUrl

from src.application.errors import CheckerFailure, is_retryable_http_status
from src.checker.schemas import CheckRequest, CheckResult
from src.domain.check_jobs import CheckCompletion
from src.domain.reviews import ReviewValues
from src.domain.submissions import Artifact


async def call_checker(
    client: httpx.AsyncClient,
    checker_url: str,
    job_id: UUID,
    submission_id: UUID,
    repository_url: str,
) -> None:
    payload = CheckRequest(
        job_id=job_id,
        submission_id=submission_id,
        repository_url=AnyUrl(repository_url),
    )

    response = await client.post(
        checker_url,
        json=payload.model_dump(mode="json"),
        headers={"Idempotency-Key": str(job_id)},
    )

    response.raise_for_status()

    if response.status_code != 202:
        raise CheckerFailure(
            "INVALID_CHECKER_RESPONSE",
            retryable=False,
        )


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

    async def check(
        self, job_id: UUID, submission_id: UUID, repository_url: str
    ) -> None:
        try:
            async with asyncio.timeout(self.timeout_seconds):
                await call_checker(
                    self.client,
                    self.checker_url,
                    job_id,
                    submission_id,
                    repository_url,
                )

        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            raise CheckerFailure(
                f"UPSTREAM_{status}", retryable=is_retryable_http_status(status)
            ) from e

        except (httpx.TimeoutException, TimeoutError) as e:
            raise CheckerFailure("TIMEOUT", retryable=True) from e

        except httpx.RequestError as e:
            raise CheckerFailure("NETWORK_ERROR", retryable=True) from e

        except ValueError as e:
            raise CheckerFailure("INVALID_CHECKER_RESPONSE", retryable=False) from e
