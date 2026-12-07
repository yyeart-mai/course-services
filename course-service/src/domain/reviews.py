from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID


# Keep the fields of the review record together.
@dataclass
# pylint: disable-next=too-many-instance-attributes
class Review:
    id: UUID
    submission_id: UUID
    type: str
    feedback: str
    status: str
    mark: Decimal
    created_at: datetime
    updated_at: datetime


@dataclass
class ReviewValues:
    feedback: str
    mark: Decimal
    status: str


@dataclass
class ReviewChanges:
    feedback: str | None = None
    mark: Decimal | None = None
    status: str | None = None
