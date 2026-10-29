"""Validated local roster, assignment, import and teacher-review requests."""

import re
from datetime import UTC, datetime
from typing import Annotated, Self

from pydantic import Field, StringConstraints, field_validator, model_validator

from edge_node.layout import Schema

Ref = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Code = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Reason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
]


class StudentError(ValueError):
    pass


class StudentConflict(StudentError):
    pass


class StudentNotFound(LookupError):
    pass


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def timestamp(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Use an ISO datetime with a timezone") from exc
    if parsed.tzinfo is None:
        raise ValueError("Datetime requires a timezone")
    return parsed.astimezone(UTC).isoformat()


def validate_email(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    if len(value) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
        raise ValueError("Invalid email address")
    return value


class StudentCreate(Schema):
    student_code: Code
    name: Name
    email: str | None = None
    _email = field_validator("email")(validate_email)


class StudentPatch(Schema):
    expected_revision: int = Field(ge=1)
    student_code: Code | None = None
    name: Name | None = None
    email: str | None = None
    archived: bool | None = None
    _email = field_validator("email")(validate_email)

    @model_validator(mode="after")
    def nonnull_fields(self) -> Self:
        if any(
            k in self.model_fields_set and getattr(self, k) is None
            for k in ("student_code", "name", "archived")
        ):
            raise ValueError("Only email may be cleared")
        return self


class GroupCreate(Schema):
    code: Code
    name: Name
    academic_year: str | None = Field(default=None, max_length=32)


class GroupPatch(Schema):
    expected_revision: int = Field(ge=1)
    code: Code | None = None
    name: Name | None = None
    academic_year: str | None = Field(default=None, max_length=32)
    archived: bool | None = None

    @model_validator(mode="after")
    def nonnull_fields(self) -> Self:
        if any(
            k in self.model_fields_set and getattr(self, k) is None
            for k in ("code", "name", "archived")
        ):
            raise ValueError("Required group fields cannot be null")
        return self


class MembershipRequest(Schema):
    expected_revision: int = Field(ge=1)
    class_ref: Ref
    active: bool = True


class AssessmentPatch(Schema):
    expected_revision: int = Field(ge=1)
    title: Name | None = None
    subject_ref: Ref | None = None
    due_at: str | None = None
    closed_at: str | None = None
    archived: bool | None = None
    _times = field_validator("due_at", "closed_at")(timestamp)

    @model_validator(mode="after")
    def nonnull_fields(self) -> Self:
        if "title" in self.model_fields_set and self.title is None:
            raise ValueError("Title cannot be null")
        if "archived" in self.model_fields_set and self.archived is None:
            raise ValueError("Archived cannot be null")
        return self


class AssignmentRequest(Schema):
    expected_revision: int = Field(ge=1)
    student_refs: list[Ref] = Field(default_factory=list, max_length=5000)
    class_refs: list[Ref] = Field(default_factory=list, max_length=100)


class WithdrawRequest(Schema):
    expected_revision: int = Field(ge=1)
    reason: Reason
    withdrawn: bool = True


class LinkStudentRequest(Schema):
    student_ref: Ref
    reason: Reason
    expected_revision: int = Field(ge=1)


class ReviewRequest(Schema):
    expected_revision: int = Field(ge=1)
    exam_id: Ref | None = None
    scores: dict[str, float] = Field(max_length=100)
    feedback: dict[str, str] = Field(default_factory=dict, max_length=100)
    reason: Reason
    reviewer: str | None = Field(default=None, max_length=120)
    finalize: bool = True


class ImportPreviewRequest(Schema):
    csv_text: str = Field(max_length=2 * 1024 * 1024)
    class_refs: list[Ref] = Field(default_factory=list, max_length=100)


class ImportCommitRequest(Schema):
    preview_id: Ref
    link_submission_ids: list[Ref] = Field(default_factory=list, max_length=5000)
