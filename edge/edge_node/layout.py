"""Versioned, bounded sheet geometry and answer keys shared by print/CV tools."""

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from edge_node.camera import CameraError

TEMPLATE_ROOT = Path(__file__).resolve().parents[2] / "templates"
TEMPLATE_IDS = ("a4-v1", "demo-v1", "a4-student-v1")


class LayoutError(ValueError):
    """Unknown template, invalid geometry, or incompatible answer key."""


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Box(Schema):
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)

    def slices(self) -> tuple[slice, slice]:
        return slice(self.y, self.y + self.height), slice(self.x, self.x + self.width)

    def corners(self) -> list[list[int]]:
        x, y, w, h = self.x, self.y, self.width - 1, self.height - 1
        return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


class Option(Schema):
    label: str = Field(min_length=1, max_length=8)
    text: str = Field(default="", max_length=160)
    # Interior only: the printed ring/box must not count as a student's mark.
    sample: Box
    outline: Box


class Question(Schema):
    id: str = Field(pattern=r"^q[0-9]{1,3}$")
    kind: Literal["mcq", "true_false"]
    prompt: str = Field(min_length=1, max_length=240)
    page: int = Field(default=1, ge=1, le=25)
    bbox: Box
    points: float = Field(default=1, gt=0, le=100)
    options: list[Option] = Field(min_length=2, max_length=4)

    @model_validator(mode="after")
    def unique_options(self) -> "Question":
        labels = [option.label for option in self.options]
        expected = ["A", "B", "C", "D"] if self.kind == "mcq" else ["T", "F"]
        if labels != expected:
            raise ValueError(f"{self.id} choices must be {expected}")
        return self


class Crop(Schema):
    id: str = Field(pattern=r"^(q[0-9]{1,3}|student_id)$")
    kind: Literal["student_id", "short_answer", "essay"]
    page: int = Field(default=1, ge=1, le=25)
    points: float = Field(default=1, gt=0, le=100)
    bbox: Box
    prompt: str = Field(min_length=1, max_length=240)


class Template(Schema):
    version: Literal[1]
    id: str
    title: str
    synthetic_legacy: bool = False
    width: Literal[1654]
    height: Literal[2339]
    dictionary: Literal["DICT_4X4_50"]
    markers: dict[str, Box]
    questions: list[Question] = Field(min_length=1, max_length=100)
    crops: list[Crop] = Field(max_length=20)
    qr_zone: Box | None = None
    packet: bool = False
    page_count: int = Field(default=1, ge=1, le=25)
    print_metadata: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def bounded_geometry(self) -> "Template":
        if set(self.markers) != {"0", "1", "2", "3"}:
            raise ValueError("Exactly four markers with IDs 0-3 are required")
        ids = [q.id for q in self.questions] + [crop.id for crop in self.crops]
        if len(ids) != len(set(ids)):
            raise ValueError("Question and crop IDs must be unique")
        if any(q.page > self.page_count for q in self.questions):
            raise ValueError("Question page exceeds page count")
        if any(c.page > self.page_count for c in self.crops):
            raise ValueError("Crop page exceeds page count")
        boxes = list(self.markers.values()) + [q.bbox for q in self.questions]
        boxes += [c.bbox for c in self.crops]
        if self.qr_zone is not None:
            boxes.append(self.qr_zone)
        for question in self.questions:
            for option in question.options:
                boxes.extend([option.sample, option.outline])
                a, b = option.sample, option.outline
                if not (
                    b.x <= a.x < a.x + a.width <= b.x + b.width
                    and b.y <= a.y < a.y + a.height <= b.y + b.height
                ):
                    raise ValueError("Sample must be inside its printed outline")
        if any(
            b.x + b.width > self.width or b.y + b.height > self.height for b in boxes
        ):
            raise ValueError("ROI must stay within the normalized page")
        if self.qr_zone is not None:
            q = self.qr_zone
            reserved = [b for b in boxes if b is not q]
            for b in reserved:
                pad = 20 if b in self.markers.values() else 0
                if (
                    q.x < b.x + b.width + pad
                    and q.x + q.width > b.x - pad
                    and q.y < b.y + b.height + pad
                    and q.y + q.height > b.y - pad
                ):
                    raise ValueError("Student QR overlaps a marker quiet zone or ROI")
        return self


class GradeRequest(Schema):
    # Explicit selection; identical marker IDs cannot identify an exam/answer key.
    template_id: Literal["a4-v1", "demo-v1", "a4-student-v1"] | None = None
    answer_key: dict[str, str] | None = None
    exam_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    student_id: str | None = Field(default=None, min_length=1, max_length=64)
    student_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")

    @model_validator(mode="after")
    def select_exam(self) -> "GradeRequest":
        if (self.template_id is None) == (self.exam_id is None):
            raise ValueError("Select exactly one of template_id or saved exam_id")
        if self.exam_id is not None and self.answer_key is not None:
            raise ValueError("Saved exams use their stored answer key")
        if self.student_id is not None and not self.student_id.strip():
            raise ValueError("Student ID cannot be blank")
        if self.student_id is not None:
            self.student_id = self.student_id.strip()
        return self


class WrittenQuestion(Schema):
    id: str = Field(pattern=r"^q[0-9]{1,3}$")
    max_points: float = Field(gt=0, le=100)


class CreateExamRequest(Schema):
    title: str = Field(min_length=1, max_length=120)
    template_id: Literal["a4-v1", "demo-v1", "a4-student-v1"]
    answer_key: dict[str, str]
    assessment_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    subject_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    due_at: str | None = None
    objective_points: dict[str, float] = Field(default_factory=dict, max_length=30)
    written_questions: list[WrittenQuestion] = Field(
        default_factory=list, max_length=10
    )
    question_topics: dict[str, list[str]] = Field(default_factory=dict, max_length=100)
    allow_points_change: bool = False

    @model_validator(mode="after")
    def nonblank_title(self) -> "CreateExamRequest":
        self.title = self.title.strip()
        if not self.title:
            raise ValueError("Exam title cannot be blank")
        if self.due_at is not None:
            from datetime import UTC, datetime

            value = datetime.fromisoformat(self.due_at.replace("Z", "+00:00"))
            if value.tzinfo is None:
                raise ValueError("Due time requires a timezone")
            self.due_at = value.astimezone(UTC).isoformat()
        for topics in self.question_topics.values():
            if len(topics) > 20 or any(not t.strip() or len(t) > 80 for t in topics):
                raise ValueError(
                    "Use at most 20 nonblank topic labels of up to 80 characters"
                )
        self.question_topics = {
            key: list(dict.fromkeys(t.strip() for t in topics))
            for key, topics in self.question_topics.items()
        }
        return self


def load_template(template_id: str) -> Template:
    if template_id not in TEMPLATE_IDS:
        raise LayoutError("Unknown template; see GET /templates.")
    try:
        template = Template.model_validate_json(
            (TEMPLATE_ROOT / "layouts" / f"{template_id}.json").read_text()
        )
    except (OSError, ValidationError) as exc:
        raise CameraError("Selected template file is unavailable or invalid") from exc
    if template.id != template_id:
        raise CameraError("Template ID does not match its filename")
    return template


def resolve_key(template: Template, supplied: dict[str, str] | None) -> dict[str, str]:
    """An omitted key selects the bundled science example, never learned answers."""
    key = supplied
    if key is None:
        try:
            key = json.loads(
                (TEMPLATE_ROOT / "answer_keys" / "science-v1.json").read_text()
            )
        except (OSError, ValueError) as exc:
            raise CameraError(
                "Bundled science answer key is unavailable or invalid"
            ) from exc
    error_type = CameraError if supplied is None else LayoutError
    if not isinstance(key, dict) or any(
        not isinstance(k, str) or not isinstance(v, str) for k, v in key.items()
    ):
        raise error_type("Answer key must map question IDs to choice labels")
    if set(key) != {q.id for q in template.questions}:
        raise error_type("Answer key must contain exactly all objective question IDs")
    for question in template.questions:
        if key[question.id] not in {o.label for o in question.options}:
            raise error_type(f"Invalid answer for {question.id}")
    return key.copy()
