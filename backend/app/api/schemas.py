"""Pydantic request/response schemas for heavy AI scoring & re-grading."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Criterion(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    description: str = Field(min_length=1, max_length=400)
    weight: float = Field(default=1, gt=0, le=100)


class RubricQuestionInput(BaseModel):
    """Teacher rubric definition for a single short-answer or essay question."""

    question_id: str = Field(min_length=1, max_length=32)
    max_points: float | None = Field(default=None, gt=0, le=100)
    model_answer: str = Field(min_length=1, max_length=4000)
    criteria: list[Criterion] = Field(default_factory=list, max_length=10)
    required_keywords: list[str] = Field(default_factory=list, max_length=40)
    synonyms: dict[str, list[str]] = Field(default_factory=dict)
    misconceptions: list[str] = Field(default_factory=list, max_length=20)
    semantic_weight: float = Field(default=1.0, ge=0.0, le=1.0)
    keyword_weight: float = Field(default=0.0, ge=0.0, le=1.0)
    image_base64: str | None = None
    mock_ocr_text: str | None = None
    fast_draft: bool = False


class ScoreHeavyRequest(BaseModel):
    """Score written crops via Supabase submission_id or inline base64 crops."""

    submission_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    exam_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    rubrics: list[RubricQuestionInput] = Field(min_length=1, max_length=20)
    finalize: bool = True
    force_regrade_teacher: bool = False
    reason: str = Field(
        default="Automated TrOCR + DeBERTa/SBERT heavy scoring",
        min_length=1,
        max_length=240,
    )


class RegradeRequest(BaseModel):
    """Re-grade an existing submission with updated teacher rubrics."""

    exam_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    rubrics: list[RubricQuestionInput] = Field(min_length=1, max_length=20)
    rerun_ocr: bool = False
    finalize: bool = True
    force_regrade_teacher: bool = False
    reason: str = Field(
        default="Live rubric re-grade",
        min_length=1,
        max_length=240,
    )


class QuestionScoreDetail(BaseModel):
    criterion_scores: list[dict] = Field(default_factory=list)
    question_id: str
    kind: str
    ocr_text: str
    ocr_confidence: float
    line_count: int
    awarded_points: float
    max_points: float
    semantic_similarity: float
    keyword_coverage: float
    contradiction_penalty: float
    matched_concepts: list[str]
    missing_concepts: list[str]
    feedback: str
    ocr_ms: float
    grading_ms: float


class ScoreHeavyResponse(BaseModel):
    submission_id: str | None = None
    exam_id: str | None = None
    revision_id: str | None = None
    revision_number: int | None = None
    grading_status: str
    earned_points: float
    max_points: float
    questions: list[QuestionScoreDetail]
    ocr_ms: float
    grading_ms: float
    total_ms: float
    persisted: bool
    metadata: dict[str, Any] = Field(default_factory=dict)
