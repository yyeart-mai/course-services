from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID


# Keep the fields of the assignment record together.
@dataclass
# pylint: disable-next=too-many-instance-attributes
class Assignment:
    id: UUID
    course_id: UUID
    title: str
    description: str
    date_start: date
    date_end: date
    attempts_limit: int
    materials_urls: list[str]
    created_at: datetime
    updated_at: datetime


@dataclass
class AssignmentQuery:
    offset: int = 0
    limit: int = 10
    sort: str = "created_at:desc"
    course_id: UUID | None = None


@dataclass
class AssignmentPage:
    data: list[Assignment]
    total: int


@dataclass
class AssignmentValues:
    course_id: UUID
    title: str
    description: str
    date_start: date
    date_end: date
    attempts_limit: int
    materials_urls: list[str]


@dataclass
class AssignmentChanges:
    title: str | None = None
    description: str | None = None
    date_start: date | None = None
    date_end: date | None = None
    attempts_limit: int | None = None
    materials_urls: list[str] | None = None
