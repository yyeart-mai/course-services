from typing import Literal
from uuid import UUID

from pydantic import AnyUrl, BaseModel, Field, HttpUrl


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


class CheckRequest(BaseModel):

    job_id: UUID
    submission_id: UUID
    repository_url: AnyUrl


class CheckCompletedWebhook(CheckResult):
    job_id: UUID
