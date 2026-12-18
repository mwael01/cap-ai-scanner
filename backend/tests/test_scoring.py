"""Unit and API tests for Milestone 9 heavy AI scoring & revision safety."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import cv2
import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.supabase import SupabaseBackendClient
from app.main import create_app
from app.ml.grader import RubricSpec, SemanticRubricGrader
from app.ml.line_segmenter import segment_lines
from app.ml.ocr import HandwritingOCR


@pytest.mark.parametrize("failed", [False, True])
def test_parallel_draft_keeps_line_order_and_recovers_missing_lines(
    monkeypatch: pytest.MonkeyPatch, failed: bool
) -> None:
    ocr = HandwritingOCR(model_id="test", model_dir=Path("."), mock_mode=True)
    lines = [np.full((2, 2), i, dtype=np.uint8) for i in range(5)]

    def decode(line: np.ndarray) -> tuple[str, float]:
        return str(line[0, 0]), 0.9

    def remote(tail: list[np.ndarray]) -> list[tuple[str, float]]:
        return [] if failed else list(map(decode, tail))

    monkeypatch.setattr(ocr, "_greedy_decode_onnx", decode)
    ocr.parallel_decode = remote
    assert ocr._draft_lines(lines) == list(map(decode, lines))


def test_final_ocr_preserves_order_and_checks_only_uncertain_lines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ocr = HandwritingOCR(model_id="test", model_dir=Path("."), mock_mode=True)
    lines = [np.full((8, 8, 3), i, dtype=np.uint8) for i in range(6)]
    checked = []

    def decode(line: np.ndarray) -> tuple[str, float]:
        i = int(line[0, 0, 0])
        if line.shape[0] > 8 or i == 255:
            checked.append(i)
            return "x", 0.99
        return str(i), 0.6 if i == 2 else 0.98

    def remote(lane: int, line: np.ndarray, other: np.ndarray | None, recovered: bool):
        if lane == 0:
            raise TimeoutError
        return ocr.read_line(line, other, recovered)

    monkeypatch.setattr(ocr, "_greedy_decode_onnx", decode)
    ocr.parallel_line = remote
    readings = ocr._final_lines(lines, lines, False)
    assert [s for s, _ in readings] == ["0", "1", "x", "3", "4", "5"]
    assert checked == [255, 2, 2]


def test_ocr_disagreement_rechecks_alternate_crop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ocr = HandwritingOCR(model_id="test", model_dir=Path("."), mock_mode=True)
    line = np.zeros((8, 8, 3), dtype=np.uint8)
    alternate = np.ones_like(line)
    calls = []

    def decode(image: np.ndarray) -> tuple[str, float]:
        calls.append(image)
        if image is alternate:
            return "water", 0.99
        return ("water" if image.shape[0] > 8 else "waler"), 0.7

    monkeypatch.setattr(ocr, "_greedy_decode_onnx", decode)
    assert ocr.read_line(line, alternate, False) == ("water", 0.99)
    assert calls[-1] is alternate
    assert sum(image is line for image in calls) == 1


def test_slow_primary_ocr_keeps_text_without_starting_optional_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ocr = HandwritingOCR(model_id="test", model_dir=Path("."), mock_mode=True)
    line = np.zeros((8, 8, 3), dtype=np.uint8)
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(
        "app.ml.ocr.time", SimpleNamespace(perf_counter=lambda: clock.now)
    )

    def decode(image: np.ndarray) -> tuple[str, float]:
        assert image is line
        clock.now += 2.0
        return "water moves", 0.7

    monkeypatch.setattr(ocr, "_greedy_decode_onnx", decode)
    assert ocr.read_line(line, line, False) == ("water moves", 0.7)
    assert clock.now == 2.0


@pytest.mark.parametrize("eos", [2, [2]])
def test_ocr_loads_exported_decoder_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, eos: int | list[int]
) -> None:
    for name in ("encoder_model.onnx", "decoder_model.onnx"):
        (tmp_path / name).touch()
    (tmp_path / "generation_config.json").write_text(
        json.dumps({"decoder_start_token_id": 2, "eos_token_id": eos})
    )
    monkeypatch.setitem(
        sys.modules,
        "onnxruntime",
        SimpleNamespace(
            InferenceSession=lambda *a, **k: object(), SessionOptions=SimpleNamespace
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        "transformers",
        SimpleNamespace(
            TrOCRProcessor=SimpleNamespace(from_pretrained=lambda _: object())
        ),
    )
    ocr = HandwritingOCR(model_id="test", model_dir=tmp_path)
    ocr.load()
    assert ocr.backend_name == "trocr-onnx"
    assert ocr._decoder_tokens == (2, (2,))


def _make_crop_bytes(num_lines: int) -> bytes:
    height = max(60, 40 * max(1, num_lines) + 20)
    img = np.full((height, 360, 3), 255, dtype=np.uint8)
    for i in range(num_lines):
        y = 30 + i * 40
        cv2.putText(
            img,
            f"Line {i + 1} mitochondria",
            (15, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (20, 20, 20),
            2,
        )
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return buf.tobytes()


class FakeSupabaseStore:
    """In-memory PostgREST + exam-scans bucket handler for httpx.MockTransport."""

    def __init__(self) -> None:
        self.exams: dict[str, dict[str, Any]] = {}
        self.submissions: dict[str, dict[str, Any]] = {}
        self.revisions: list[dict[str, Any]] = []
        self.images: list[dict[str, Any]] = []
        self.objects: dict[str, bytes] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        params = dict(request.url.params)

        if path == "/rest/v1/submissions" and request.method == "GET":
            sid = params["id"].removeprefix("eq.")
            row = self.submissions.get(sid)
            return httpx.Response(200, json=[row] if row else [])

        if path == "/rest/v1/submissions" and request.method == "PATCH":
            sid = params["id"].removeprefix("eq.")
            expected = int(params["revision"].removeprefix("eq."))
            row = self.submissions.get(sid)
            if row is None or int(row["revision"]) != expected:
                return httpx.Response(200, json=[])
            patch = json.loads(request.content.decode("utf-8"))
            row.update(patch)
            return httpx.Response(200, json=[row])

        if path == "/rest/v1/exams" and request.method == "GET":
            eid = params["id"].removeprefix("eq.")
            row = self.exams.get(eid)
            return httpx.Response(200, json=[row] if row else [])

        if path == "/rest/v1/grading_revisions" and request.method == "GET":
            sid = params["submission_ref"].removeprefix("eq.")
            rows = sorted(
                [r for r in self.revisions if r["submission_ref"] == sid],
                key=lambda r: r["revision_number"],
            )
            return httpx.Response(200, json=rows)

        if path == "/rest/v1/grading_revisions" and request.method == "POST":
            row = json.loads(request.content.decode("utf-8"))
            self.revisions.append(row)
            return httpx.Response(201, json=[row])

        if path == "/rest/v1/submission_images" and request.method == "GET":
            sid = params["submission_id"].removeprefix("eq.")
            rows = [i for i in self.images if i["submission_id"] == sid]
            return httpx.Response(200, json=rows)

        if path.startswith("/storage/v1/object/public/exam-scans/"):
            obj_key = path.removeprefix("/storage/v1/object/public/exam-scans/")
            if obj_key not in self.objects:
                return httpx.Response(404, json={"error": "not found"})
            return httpx.Response(200, content=self.objects[obj_key])

        return httpx.Response(404, json={"error": f"Unhandled {request.method} {path}"})


def test_line_segmenter_single_multi_and_blank() -> None:
    blank = _make_crop_bytes(0)
    assert segment_lines(blank) == []

    single = _make_crop_bytes(1)
    assert len(segment_lines(single)) == 1

    multi = _make_crop_bytes(3)
    assert len(segment_lines(multi)) == 3


def test_grader_fuzzy_ocr_typo_and_negation() -> None:
    grader = SemanticRubricGrader(
        model_id="mock",
        model_dir=Settings().grader_model_dir,
        fuzzy_threshold=85,
        mock_mode=True,
    )
    rubric = RubricSpec(
        question_id="q11",
        max_points=4.0,
        model_answer=(
            "Mitochondria generate ATP through cellular respiration and oxidative "
            "phosphorylation."
        ),
        required_keywords=["mitochondria", "ATP", "cellular respiration"],
        synonyms={"ATP": ["adenosine triphosphate"]},
    )

    # 1-letter OCR slip ("mitochondrla") should still match via rapidfuzz >= 85
    good = grader.grade(
        "The mitochondrla produces ATP during cellular respiration.", rubric
    )
    assert good.matched_concepts == ["mitochondria", "ATP", "cellular respiration"]
    assert good.missing_concepts == []
    assert good.awarded_points >= 3.25

    # Explicit negation should penalize and flag contradiction
    neg = grader.grade(
        "Mitochondria do not produce ATP in cellular respiration.", rubric
    )
    assert neg.contradiction_penalty > 0
    assert neg.awarded_points < good.awarded_points


def test_model_answer_drives_marks_even_when_terms_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    grader = SemanticRubricGrader(model_id="test", model_dir=Path("."), mock_mode=True)
    target = "Water moves out of the cell through a membrane."
    rubric = RubricSpec(
        question_id="q",
        max_points=3.33,
        model_answer=target,
        required_keywords=["water", "cell", "membrane"],
        synonyms={},
    )
    paraphrase = "Fluid escapes across the outer barrier."
    monkeypatch.setattr(
        grader,
        "_semantic_similarity",
        lambda text, ref: 0.94 if ref == target and text == paraphrase else 0.3,
    )
    assert grader.grade(paraphrase, rubric).awarded_points == 3.33
    assert grader.grade("water cell membrane", rubric).awarded_points <= 0.84
    assert (
        grader.grade(
            "Water moves into the cell through a membrane.", rubric
        ).awarded_points
        < 1
    )
    assert (
        grader.grade(
            "Water never moves out of the cell through a membrane.", rubric
        ).awarded_points
        == 0
    )


def test_criterion_negation_preserves_other_credit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    grader = SemanticRubricGrader(model_id="test", model_dir=Path("."), mock_mode=True)
    monkeypatch.setattr(grader, "_semantic_similarity", lambda text, ref: 1.0)
    first = "Oxygen is the final electron acceptor."
    second = "Mitochondria generate ATP."
    rubric = RubricSpec(
        question_id="q",
        max_points=8,
        model_answer=f"{first} {second}",
        required_keywords=[],
        synonyms={},
        criteria=[(first, 3), (second, 1)],
    )
    assert grader.grade(rubric.model_answer, rubric).awarded_points == 8
    for negative in ["is not", "isn't"]:
        result = grader.grade(
            f"Oxygen {negative} the final electron acceptor. {second}", rubric
        )
        assert [c["coverage"] for c in result.criterion_scores] == [0, 1]
        assert result.awarded_points == 2
    assert [c["coverage"] for c in grader.grade("", rubric).criterion_scores] == [0, 0]
    monkeypatch.setattr(
        grader, "_semantic_similarity", lambda text, ref: float(ref != second)
    )
    incomplete = RubricSpec(
        question_id="q",
        max_points=8,
        model_answer=first,
        required_keywords=[],
        synonyms={},
        criteria=[(first, 3), (second, 1)],
    )
    assert grader.grade(first, incomplete).awarded_points == 7
    monkeypatch.setattr(grader, "_semantic_similarity", lambda text, ref: 0.25)
    assert grader.grade("Cells divide by mitosis.", rubric).awarded_points == 0


def test_criteria_weights_change_partial_credit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    grader = SemanticRubricGrader(model_id="test", model_dir=Path("."), mock_mode=True)
    monkeypatch.setattr(
        grader,
        "_semantic_similarity",
        lambda text, ref: {"Both statements": 0.49, "First idea": 1, "Second idea": 0}[
            ref
        ],
    )

    def score(first: int, second: int):
        return grader.grade(
            "Only the first explanation",
            RubricSpec(
                question_id="q1",
                max_points=8,
                model_answer="Both statements",
                required_keywords=[],
                synonyms={},
                criteria=[("First idea", first), ("Second idea", second)],
            ),
        )

    assert score(3, 1).awarded_points == 5
    assert score(1, 3).awarded_points == 3
    assert len(score(1, 1).criterion_scores) == 2


def test_inline_score_heavy_and_health() -> None:
    settings = Settings(mock_models=True)
    app = create_app(settings)
    with TestClient(app) as client:
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json()["mock_models"] is True

        crop_b64 = base64.b64encode(_make_crop_bytes(2)).decode("ascii")
        res = client.post(
            "/score-heavy",
            json={
                "rubrics": [
                    {
                        "question_id": "q13",
                        "max_points": 5.0,
                        "model_answer": "Hyperpolarization closes calcium channels.",
                        "criteria": [
                            {"description": "Calcium channels close", "weight": 2}
                        ],
                        "required_keywords": ["hyperpolarization", "calcium"],
                        "image_base64": crop_b64,
                        "mock_ocr_text": (
                            "Hyperpolarization closes voltage-gated calcium channels."
                        ),
                    }
                ]
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["persisted"] is False
        assert body["questions"][0]["criterion_scores"][0]["weight"] == 2
        assert body["earned_points"] >= 4.0
        assert body["ocr_ms"] >= 0.0
        assert body["grading_ms"] >= 0.0
        assert body["total_ms"] >= 0.0


def test_supabase_revision_preservation_and_regrade() -> None:
    store = FakeSupabaseStore()
    exam_id = "e" * 32
    sub_id = "1" * 32
    rev1_id = "r" * 32

    store.exams[exam_id] = {
        "id": exam_id,
        "assessment_ref": "a" * 32,
        "active_questions_json": [
            {"id": "q1", "kind": "mcq", "max_points": 2.0},
        ],
        "template_json": {
            "packet": True,
            "crops": [{"id": "q11", "kind": "short_answer", "points": 4.0}],
        },
    }
    store.revisions.append(
        {
            "id": rev1_id,
            "submission_ref": sub_id,
            "exam_id": exam_id,
            "revision_number": 1,
            "earned_points": 2.0,
            "max_points": 6.0,
            "answers_json": [
                {
                    "question_id": "q1",
                    "awarded_points": 2.0,
                    "max_points": 2.0,
                    "kind": "mcq",
                }
            ],
            "feedback_json": {},
            "source": "automated",
        }
    )
    store.submissions[sub_id] = {
        "id": sub_id,
        "exam_id": exam_id,
        "active_grading_revision_ref": rev1_id,
        "grading_status": "needs_review",
        "revision": 1,
    }
    crop_path = f"crops/{exam_id}/{sub_id}/q11.jpg"
    store.images.append(
        {"submission_id": sub_id, "name": "q11.jpg", "storage_path": crop_path}
    )
    store.objects[crop_path] = _make_crop_bytes(1)

    supa = SupabaseBackendClient(
        "https://example.supabase.co",
        "anon",
        transport=httpx.MockTransport(store.handler),
    )
    app = create_app(Settings(mock_models=True), supabase_client=supa)
    with TestClient(app) as client:
        # 1. Score q11 and merge with q1 MCQ score
        res = client.post(
            "/score-heavy",
            json={
                "submission_id": sub_id,
                "rubrics": [
                    {
                        "question_id": "q11",
                        "model_answer": "Osmosis moves water across a membrane.",
                        "required_keywords": ["osmosis", "water", "membrane"],
                        "mock_ocr_text": "Osmosis moves water across a membrane.",
                    }
                ],
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["persisted"] is True
        assert body["revision_number"] == 2
        assert body["grading_status"] == "final"
        assert body["earned_points"] == 6.0  # 2.0 MCQ + 4.0 written
        assert store.submissions[sub_id]["revision"] == 2

        # 2. Simulate teacher correction; automated regrade must refuse without force
        teacher_rev_id = "t" * 32
        store.revisions.append(
            {
                "id": teacher_rev_id,
                "submission_ref": sub_id,
                "exam_id": exam_id,
                "revision_number": 3,
                "earned_points": 5.0,
                "max_points": 6.0,
                "answers_json": store.revisions[-1]["answers_json"],
                "feedback_json": {"q11": "Teacher adjusted"},
                "source": "teacher",
            }
        )
        store.submissions[sub_id]["active_grading_revision_ref"] = teacher_rev_id

        blocked = client.post(
            f"/regrade/{sub_id}",
            json={
                "rubrics": [
                    {
                        "question_id": "q11",
                        "model_answer": "Osmosis moves water.",
                        "required_keywords": ["osmosis", "water"],
                    }
                ]
            },
        )
        assert blocked.status_code == 409

        # 3. With force_regrade_teacher=true, appends revision 4 while keeping 1-3
        forced = client.post(
            f"/regrade/{sub_id}",
            json={
                "force_regrade_teacher": True,
                "rubrics": [
                    {
                        "question_id": "q11",
                        "model_answer": "Osmosis moves water.",
                        "required_keywords": ["osmosis", "water"],
                    }
                ],
            },
        )
        assert forced.status_code == 200
        assert forced.json()["revision_number"] == 4
        assert len(store.revisions) == 4
