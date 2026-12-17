"""FastAPI router for /health, /score-heavy, /regrade, and /calibration/metrics."""

from __future__ import annotations

import base64
import json
import time
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request

from app.api.schemas import (
    QuestionScoreDetail,
    RegradeRequest,
    RubricQuestionInput,
    ScoreHeavyRequest,
    ScoreHeavyResponse,
)
from app.db.supabase import SupabaseBackendClient, SupabaseBackendError
from app.ml.grader import RubricSpec

router = APIRouter()

WRITTEN_KINDS = {"short_answer", "essay", "written"}


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _parse_json_field(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _exam_questions(exam: dict[str, Any]) -> list[dict[str, Any]]:
    questions = _parse_json_field(exam.get("active_questions_json")) or []
    template = _parse_json_field(exam.get("template_json")) or {}
    if not template.get("packet"):
        return questions
    ids = {q["id"] for q in questions}
    return questions + [
        {"id": c["id"], "kind": c["kind"], "max_points": c["points"]}
        for c in template["crops"]
        if c["kind"] in WRITTEN_KINDS and c["id"] not in ids
    ]


def _find_crop_path(images: list[dict[str, Any]], question_id: str) -> str | None:
    for img in images:
        name = str(img.get("name", ""))
        kind = str(img.get("kind", ""))
        if name == question_id or name == f"{question_id}.jpg" or kind == question_id:
            return str(img["storage_path"])
        if name in (f"crop-{question_id}", f"crop-{question_id}.jpg") or name.endswith(
            f"/{question_id}.jpg"
        ):
            return str(img["storage_path"])
    return None


def _get_supabase(request: Request) -> SupabaseBackendClient:
    client = getattr(request.app.state, "supabase", None)
    if client is None:
        raise HTTPException(
            status_code=503,
            detail="Supabase URL and anon key are not configured on backend.",
        )
    return client


def _score_items(
    *,
    request: Request,
    rubrics: list[RubricQuestionInput],
    active_questions: list[dict[str, Any]] | None,
    crop_bytes_by_qid: dict[str, bytes],
    saved_ocr_by_qid: dict[str, tuple[str, float]] | None = None,
) -> tuple[list[QuestionScoreDetail], float, float, bool]:
    ocr = request.app.state.ocr
    grader = request.app.state.grader
    settings = request.app.state.settings

    active_map = (
        {str(q["id"]): q for q in active_questions}
        if active_questions is not None
        else None
    )

    details: list[QuestionScoreDetail] = []
    total_ocr_ms = 0.0
    total_grading_ms = 0.0
    low_confidence = False

    for item in rubrics:
        qid = item.question_id
        if active_map is not None:
            if qid not in active_map:
                raise HTTPException(
                    status_code=422,
                    detail=f"Question {qid} is not in the exam's active_questions.",
                )
            q_def = active_map[qid]
            kind = str(q_def.get("kind", "short_answer"))
            if kind not in WRITTEN_KINDS:
                raise HTTPException(
                    status_code=422,
                    detail=f"Question {qid} has kind '{kind}', not a written question.",
                )
            max_points = float(q_def["max_points"])
        else:
            kind = "short_answer"
            if item.max_points is None:
                raise HTTPException(
                    status_code=422,
                    detail=f"max_points is required for inline scoring of {qid}.",
                )
            max_points = float(item.max_points)

        if saved_ocr_by_qid and qid in saved_ocr_by_qid:
            ocr_text, ocr_conf = saved_ocr_by_qid[qid]
            line_count = len([ln for ln in ocr_text.splitlines() if ln.strip()]) or 1
            ocr_ms = 0.0
        else:
            raw = crop_bytes_by_qid.get(qid)
            if raw is None and item.image_base64:
                raw = base64.b64decode(item.image_base64)
            if raw is None:
                raise HTTPException(
                    status_code=422,
                    detail=f"Missing crop image for question {qid}.",
                )
            ocr_res = ocr.transcribe_crop(
                raw, mock_text=item.mock_ocr_text, fast_draft=item.fast_draft
            )
            ocr_text = ocr_res.text
            ocr_conf = ocr_res.confidence
            line_count = ocr_res.line_count
            ocr_ms = ocr_res.ocr_ms

        if ocr_text and ocr_conf < settings.ocr_confidence_threshold:
            low_confidence = True
        total_ocr_ms += ocr_ms

        spec = RubricSpec(
            question_id=qid,
            max_points=max_points,
            model_answer=item.model_answer,
            criteria=[(c.description, c.weight) for c in item.criteria],
            required_keywords=item.required_keywords,
            synonyms=item.synonyms,
            misconceptions=item.misconceptions,
            semantic_weight=item.semantic_weight,
            keyword_weight=item.keyword_weight,
            contradiction_penalty=settings.contradiction_penalty,
        )
        grade_res = grader.grade(ocr_text, spec)
        total_grading_ms += grade_res.grading_ms

        details.append(
            QuestionScoreDetail(
                criterion_scores=grade_res.criterion_scores,
                question_id=qid,
                kind=kind,
                ocr_text=ocr_text,
                ocr_confidence=ocr_conf,
                line_count=line_count,
                awarded_points=grade_res.awarded_points,
                max_points=grade_res.max_points,
                semantic_similarity=grade_res.semantic_similarity,
                keyword_coverage=grade_res.keyword_coverage,
                contradiction_penalty=grade_res.contradiction_penalty,
                matched_concepts=grade_res.matched_concepts,
                missing_concepts=grade_res.missing_concepts,
                feedback=grade_res.feedback,
                ocr_ms=ocr_ms,
                grading_ms=grade_res.grading_ms,
            )
        )

    return details, round(total_ocr_ms, 2), round(total_grading_ms, 2), low_confidence


def _persist_revision(
    *,
    supa: SupabaseBackendClient,
    submission_id: str,
    target_exam_id: str | None,
    details: list[QuestionScoreDetail],
    finalize: bool,
    force_regrade_teacher: bool,
    reason: str,
    low_confidence: bool,
) -> tuple[str, int, str, float, float]:
    submission = supa.get_submission(submission_id)
    orig_exam = supa.get_exam(str(submission["exam_id"]))
    exam_id = target_exam_id or str(submission["exam_id"])
    exam = orig_exam if exam_id == orig_exam["id"] else supa.get_exam(exam_id)

    if exam.get("assessment_ref") != orig_exam.get("assessment_ref"):
        raise HTTPException(
            status_code=422,
            detail="Target exam version must belong to the same logical assessment.",
        )

    revisions = supa.get_grading_revisions(submission_id)
    active_rev = None
    for rev in revisions:
        if rev["id"] == submission.get("active_grading_revision_ref"):
            active_rev = rev
            break
    if active_rev is None and revisions:
        active_rev = revisions[-1]

    if (
        active_rev is not None
        and active_rev.get("source") == "teacher"
        and not force_regrade_teacher
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                "Submission active revision was authored by a teacher. "
                "Pass force_regrade_teacher=true to append an automated revision."
            ),
        )

    active_questions = _exam_questions(exam)
    existing_answers = (
        {
            str(a["question_id"]): a
            for a in (_parse_json_field(active_rev.get("answers_json")) or [])
        }
        if active_rev is not None
        else {}
    )
    existing_feedback = (
        dict(_parse_json_field(active_rev.get("feedback_json")) or {})
        if active_rev is not None
        else {}
    )

    scored_map = {d.question_id: d for d in details}
    merged_answers: list[dict[str, Any]] = []
    merged_feedback = dict(existing_feedback)

    for q in active_questions:
        qid = str(q["id"])
        q_max = float(q["max_points"])
        q_kind = str(q.get("kind", "mcq"))
        if qid in scored_map:
            d = scored_map[qid]
            merged_answers.append(
                {
                    "question_id": qid,
                    "awarded_points": d.awarded_points,
                    "max_points": q_max,
                    "kind": q_kind,
                    "ocr_text": d.ocr_text,
                    "ocr_confidence": d.ocr_confidence,
                    "semantic_similarity": d.semantic_similarity,
                    "criterion_scores": d.criterion_scores,
                    "keyword_coverage": d.keyword_coverage,
                    "matched_concepts": d.matched_concepts,
                    "missing_concepts": d.missing_concepts,
                    "feedback": d.feedback,
                }
            )
            merged_feedback[qid] = d.feedback
        elif qid in existing_answers:
            merged_answers.append(existing_answers[qid])
        else:
            merged_answers.append(
                {
                    "question_id": qid,
                    "awarded_points": 0.0,
                    "max_points": q_max,
                    "kind": q_kind,
                    "pending_heavy_grade": q_kind in WRITTEN_KINDS,
                }
            )

    earned_total = round(sum(float(a["awarded_points"]) for a in merged_answers), 4)
    max_total = round(sum(float(q["max_points"]) for q in active_questions), 4)
    pending_written = any(a.get("pending_heavy_grade") for a in merged_answers)
    review = low_confidence or any(a.get("needs_review") for a in merged_answers)
    is_final = finalize and not pending_written and not review
    grading_status = (
        "final"
        if is_final
        else "pending_heavy_ai"
        if pending_written
        else "needs_review"
    )

    next_number = max((int(r["revision_number"]) for r in revisions), default=0) + 1
    rev_id = uuid4().hex
    now = _utc_now()
    supa.insert_grading_revision(
        {
            "id": rev_id,
            "submission_ref": submission_id,
            "exam_id": exam_id,
            "revision_number": next_number,
            "earned_points": earned_total,
            "max_points": max_total if max_total > 0 else 1.0,
            "answers_json": merged_answers,
            "feedback_json": merged_feedback,
            "source": "automated",
            "reason": reason,
            "reviewer": "milestone9-heavy-ai",
            "created_at": now,
            "finalized_at": now if is_final else None,
        }
    )
    supa.update_submission_revision(
        submission_id,
        expected_revision=int(submission.get("revision", 1)),
        active_grading_revision_ref=rev_id,
        grading_status=grading_status,
        needs_review=not is_final,
    )
    return rev_id, next_number, grading_status, earned_total, max_total


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    return {
        "status": "ok",
        "mock_models": settings.mock_models,
        "ocr_backend": request.app.state.ocr.backend_name,
        "grader_backend": request.app.state.grader.backend_name,
        "supabase_configured": request.app.state.supabase is not None,
    }


@router.post("/score-heavy", response_model=ScoreHeavyResponse)
def score_heavy(request: Request, body: ScoreHeavyRequest) -> ScoreHeavyResponse:
    if any(item.fast_draft for item in body.rubrics):
        body.finalize = False
    t0 = time.perf_counter()
    active_questions: list[dict[str, Any]] | None = None
    crop_bytes_by_qid: dict[str, bytes] = {}
    supa: SupabaseBackendClient | None = None

    if body.submission_id is not None:
        supa = _get_supabase(request)
        try:
            submission = supa.get_submission(body.submission_id)
            exam_id = body.exam_id or str(submission["exam_id"])
            exam = supa.get_exam(exam_id)
            active_questions = _exam_questions(exam)
            images = supa.get_submission_images(body.submission_id)
            for item in body.rubrics:
                if item.image_base64:
                    crop_bytes_by_qid[item.question_id] = base64.b64decode(
                        item.image_base64
                    )
                else:
                    path = _find_crop_path(images, item.question_id)
                    if path is not None:
                        crop_bytes_by_qid[item.question_id] = supa.download_image(path)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SupabaseBackendError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    details, ocr_ms, grading_ms, low_conf = _score_items(
        request=request,
        rubrics=body.rubrics,
        active_questions=active_questions,
        crop_bytes_by_qid=crop_bytes_by_qid,
    )

    if body.submission_id is not None and supa is not None:
        try:
            rev_id, rev_num, status, earned, max_pts = _persist_revision(
                supa=supa,
                submission_id=body.submission_id,
                target_exam_id=body.exam_id,
                details=details,
                finalize=body.finalize,
                force_regrade_teacher=body.force_regrade_teacher,
                reason=body.reason,
                low_confidence=low_conf,
            )
            persisted = True
            exam_id_out = body.exam_id or str(
                supa.get_submission(body.submission_id)["exam_id"]
            )
        except SupabaseBackendError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    else:
        rev_id = None
        rev_num = None
        status = "final" if (body.finalize and not low_conf) else "needs_review"
        earned = round(sum(d.awarded_points for d in details), 4)
        max_pts = round(sum(d.max_points for d in details), 4)
        persisted = False
        exam_id_out = body.exam_id

    total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return ScoreHeavyResponse(
        submission_id=body.submission_id,
        exam_id=exam_id_out,
        revision_id=rev_id,
        revision_number=rev_num,
        grading_status=status,
        earned_points=earned,
        max_points=max_pts,
        questions=details,
        ocr_ms=ocr_ms,
        grading_ms=grading_ms,
        total_ms=total_ms,
        persisted=persisted,
    )


@router.post("/regrade/{submission_id}", response_model=ScoreHeavyResponse)
def regrade_submission(
    request: Request,
    submission_id: str,
    body: RegradeRequest,
) -> ScoreHeavyResponse:
    t0 = time.perf_counter()
    supa = _get_supabase(request)
    try:
        submission = supa.get_submission(submission_id)
        exam_id = body.exam_id or str(submission["exam_id"])
        exam = supa.get_exam(exam_id)
        active_questions = _exam_questions(exam)
        revisions = supa.get_grading_revisions(submission_id)
        images = supa.get_submission_images(submission_id) if body.rerun_ocr else []
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SupabaseBackendError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    active_rev = None
    for rev in revisions:
        if rev["id"] == submission.get("active_grading_revision_ref"):
            active_rev = rev
            break
    if active_rev is None and revisions:
        active_rev = revisions[-1]

    saved_ocr: dict[str, tuple[str, float]] = {}
    if not body.rerun_ocr and active_rev is not None:
        for ans in _parse_json_field(active_rev.get("answers_json")) or []:
            if "ocr_text" in ans:
                saved_ocr[str(ans["question_id"])] = (
                    str(ans["ocr_text"]),
                    float(ans.get("ocr_confidence", 0.9)),
                )

    crop_bytes_by_qid: dict[str, bytes] = {}
    for item in body.rubrics:
        if item.image_base64:
            crop_bytes_by_qid[item.question_id] = base64.b64decode(item.image_base64)
        elif item.question_id not in saved_ocr:
            if not images:
                images = supa.get_submission_images(submission_id)
            path = _find_crop_path(images, item.question_id)
            if path is not None:
                crop_bytes_by_qid[item.question_id] = supa.download_image(path)

    details, ocr_ms, grading_ms, low_conf = _score_items(
        request=request,
        rubrics=body.rubrics,
        active_questions=active_questions,
        crop_bytes_by_qid=crop_bytes_by_qid,
        saved_ocr_by_qid=saved_ocr,
    )

    try:
        rev_id, rev_num, status, earned, max_pts = _persist_revision(
            supa=supa,
            submission_id=submission_id,
            target_exam_id=exam_id,
            details=details,
            finalize=body.finalize,
            force_regrade_teacher=body.force_regrade_teacher,
            reason=body.reason,
            low_confidence=low_conf,
        )
    except SupabaseBackendError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return ScoreHeavyResponse(
        submission_id=submission_id,
        exam_id=exam_id,
        revision_id=rev_id,
        revision_number=rev_num,
        grading_status=status,
        earned_points=earned,
        max_points=max_pts,
        questions=details,
        ocr_ms=ocr_ms,
        grading_ms=grading_ms,
        total_ms=total_ms,
        persisted=True,
    )


@router.get("/calibration/metrics")
def calibration_metrics(request: Request) -> dict[str, Any]:
    metrics_dir = request.app.state.settings.metrics_dir
    out: dict[str, Any] = {}
    for name in (
        "omr_eval_metrics.json",
        "trocr_eval_metrics.json",
        "essay_eval_metrics.json",
    ):
        path = metrics_dir / name
        if path.exists():
            out[name.removesuffix(".json")] = json.loads(
                path.read_text(encoding="utf-8")
            )
    if not out:
        fallback = metrics_dir / "eval_metrics.json"
        if fallback.exists():
            return json.loads(fallback.read_text(encoding="utf-8"))
    return {"status": "ok", "artifacts": out}
