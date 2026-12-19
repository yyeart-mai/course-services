from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from src.domain.reviews import ReviewValues
from src.domain.submissions import Artifact


@dataclass
class CheckJob:
    id: UUID
    submission_id: UUID
    attempts: int
    status: str
    last_error: str | None = None


@dataclass
class ClaimedJob:
    job_id: UUID
    attempt: int
    submission_id: UUID
    repository_url: str


@dataclass
class CheckCompletion:
    submission_id: UUID
    status: Literal["COMPLETED"]
    review: ReviewValues | None
    artifacts: list[Artifact]
