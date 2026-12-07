from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


# Keep the fields of the submission record together.
@dataclass
# pylint: disable-next=too-many-instance-attributes
class Submission:
    id: UUID
    assignment_id: UUID
    student_id: UUID
    repository_url: str
    status: str
    submitted_at: datetime
    created_at: datetime
    updated_at: datetime


@dataclass
class Artifact:
    name: str
    content_type: str
    download_url: str


@dataclass
class SubmissionDetails:
    submission: Submission
    review_id: UUID | None
    has_artifacts: bool


@dataclass
class SubmissionValues:
    assignment_id: UUID
    repository_url: str
