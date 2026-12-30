from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from src.core.roles import Role

CourseStatus = Literal["DRAFT", "ACTIVE", "CLOSED"]


@dataclass
class Course:
    id: UUID
    title: str
    description: str
    teacher_id: UUID
    status: CourseStatus
    created_at: datetime
    updated_at: datetime


@dataclass
class Principal:
    id: UUID
    role: Role


@dataclass
class CourseQuery:
    offset: int = 0
    limit: int = 10
    sort: Literal["created_at:asc", "created_at:desc"] = "created_at:desc"
    status: CourseStatus | None = None
    teacher_id: UUID | None = None


@dataclass
class CoursePage:
    data: list[Course]
    total: int


@dataclass
class CourseChanges:
    title: str | None = None
    description: str | None = None
    teacher_id: UUID | None = None
    status: CourseStatus | None = None


@dataclass
class CourseValues:
    title: str
    description: str
    teacher_id: UUID
    status: CourseStatus = "DRAFT"
