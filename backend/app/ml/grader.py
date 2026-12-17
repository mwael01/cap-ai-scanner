"""Semantic essay/short-answer grader (ONNX encoder + RapidFuzz + feedback)."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from loguru import logger
from rapidfuzz import fuzz

NEGATION_TOKENS = {"not", "never", "no", "without", "cannot", "cant", "dont", "isnt"}
_WORD_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


@dataclass(frozen=True)
class RubricSpec:
    """Teacher-defined grading rubric for one written question."""

    question_id: str
    max_points: float
    model_answer: str
    required_keywords: list[str]
    synonyms: dict[str, list[str]]
    misconceptions: list[str] = field(default_factory=list)
    semantic_weight: float = 0.60
    keyword_weight: float = 0.40
    contradiction_penalty: float = 0.25


@dataclass(frozen=True)
class GraderResult:
    """Interpretable rubric grading output and student feedback."""

    question_id: str
    awarded_points: float
    max_points: float
    semantic_similarity: float
    keyword_coverage: float
    contradiction_penalty: float
    matched_concepts: list[str]
    missing_concepts: list[str]
    feedback: str
    grading_ms: float
    backend: str


class SemanticRubricGrader:
    """Scores OCR text against a teacher's model answer and rubric keywords."""

    def __init__(
        self,
        *,
        model_id: str,
        model_dir: Path,
        fuzzy_threshold: int = 85,
        mock_mode: bool = False,
    ) -> None:
        self.model_id = model_id
        self.model_dir = model_dir
        self.fuzzy_threshold = fuzzy_threshold
        self.mock_mode = mock_mode
        self._tokenizer = None
        self._session = None
        self._backend = "mock" if mock_mode else "uninitialized"

    @property
    def backend_name(self) -> str:
        return self._backend

    def load(self, *, weights: dict[str, bytes] | None = None) -> None:
        """Load ONNX encoder session if available and not in mock mode."""
        if self.mock_mode:
            self._backend = "mock"
            return
        if self._session is not None:
            return
        onnx_path = self.model_dir / "model.onnx"
        if weights is None and not onnx_path.exists():
            logger.warning(
                f"ONNX grader weights not found at {onnx_path}; "
                "using lexical-cosine fallback."
            )
            self._backend = "mock-fallback"
            self.mock_mode = True
            return
        try:
            import onnxruntime as ort
            from transformers import AutoTokenizer

            self._tokenizer = AutoTokenizer.from_pretrained(str(self.model_dir))
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1
            self._session = ort.InferenceSession(
                weights.pop(onnx_path.name) if weights is not None else str(onnx_path),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            self._backend = "deberta-sbert-onnx"
            logger.info(f"Loaded ONNX semantic grader from {self.model_dir}")
        except Exception as exc:
            logger.warning(
                f"ONNX grader load failed ({exc}); using lexical-cosine fallback."
            )
            self._backend = "mock-fallback"
            self.mock_mode = True

    def _embed(self, text: str) -> np.ndarray:
        assert self._tokenizer is not None
        assert self._session is not None
        encoded = self._tokenizer(
            text,
            padding=True,
            truncation=True,
            max_length=256,
            return_tensors="np",
        )
        inputs = {
            name: encoded[name].astype(np.int64)
            for name in (inp.name for inp in self._session.get_inputs())
            if name in encoded
        }
        outputs = self._session.run(None, inputs)
        hidden = outputs[0]
        if hidden.ndim == 3:
            mask = encoded["attention_mask"][..., None].astype(np.float32)
            pooled = (hidden * mask).sum(axis=1) / np.clip(mask.sum(axis=1), 1e-6, None)
        else:
            pooled = hidden
        vec = pooled[0].astype(np.float32)
        norm = float(np.linalg.norm(vec))
        return vec / max(norm, 1e-8)

    def _semantic_similarity(self, student_text: str, model_answer: str) -> float:
        if not student_text.strip() or not model_answer.strip():
            return 0.0
        if not self.mock_mode and self._session is None:
            self.load()
        if not self.mock_mode and self._session is not None:
            v1 = self._embed(student_text)
            v2 = self._embed(model_answer)
            return float(np.clip(np.dot(v1, v2), 0.0, 1.0))

        # Deterministic cosine + fuzzy token overlap fallback for tests/offline.
        # Compare content words so concise answers aren't penalized for phrasing.
        stop = {"a", "an", "the", "and", "in", "during", "through", "of", "to"}
        t_stu = set(_tokenize(student_text)) - stop
        t_ref = set(_tokenize(model_answer)) - stop
        if not t_stu or not t_ref:
            return 0.0
        shared = t_ref & t_stu
        remaining = t_stu - shared
        for ref_tok in sorted(t_ref - shared):
            best = max(
                ((fuzz.ratio(ref_tok, tok), tok) for tok in remaining),
                default=(0, ""),
            )
            if best[0] >= self.fuzzy_threshold and remaining:
                remaining.remove(best[1])
        cosine = (len(t_stu) - len(remaining)) / (len(t_stu) * len(t_ref)) ** 0.5
        token_set = fuzz.token_set_ratio(student_text.lower(), model_answer.lower())
        return float(np.clip(0.55 * cosine + 0.45 * (token_set / 100.0), 0.0, 1.0))

    @staticmethod
    def _has_negation_near(student_text: str, candidate: str) -> bool:
        tokens = _tokenize(student_text)
        cand_tokens = _tokenize(candidate)
        if not cand_tokens:
            return False
        target = cand_tokens[0]
        for idx, tok in enumerate(tokens):
            if fuzz.ratio(tok, target) >= 85:
                window = tokens[max(0, idx - 3) : idx]
                if any(w in NEGATION_TOKENS for w in window):
                    return True
        return False

    def grade(self, student_text: str, rubric: RubricSpec) -> GraderResult:
        """Compute rubric score and constructive feedback for a student answer."""
        t0 = time.perf_counter()
        clean_text = student_text.strip()
        if not clean_text:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            return GraderResult(
                question_id=rubric.question_id,
                awarded_points=0.0,
                max_points=rubric.max_points,
                semantic_similarity=0.0,
                keyword_coverage=0.0,
                contradiction_penalty=0.0,
                matched_concepts=[],
                missing_concepts=list(rubric.required_keywords),
                feedback=(
                    "No handwritten answer detected. Review the rubric concepts: "
                    + ", ".join(rubric.required_keywords)
                    if rubric.required_keywords
                    else "No handwritten answer detected."
                ),
                grading_ms=elapsed,
                backend=self._backend,
            )

        sim = self._semantic_similarity(clean_text, rubric.model_answer)
        lowered = clean_text.lower()

        matched_concepts: list[str] = []
        missing_concepts: list[str] = []
        negated_count = 0

        for kw in rubric.required_keywords:
            candidates = [kw, *rubric.synonyms.get(kw, [])]
            # Short abbreviations such as ETC must be words, not substrings.
            best_score = max(
                (100 if cand.lower() in _tokenize(lowered) else 0)
                if len(cand) <= 3
                else fuzz.partial_ratio(cand.lower(), lowered)
                for cand in candidates
            )
            if best_score >= self.fuzzy_threshold:
                if any(self._has_negation_near(lowered, cand) for cand in candidates):
                    negated_count += 1
                    missing_concepts.append(kw)
                else:
                    matched_concepts.append(kw)
            else:
                missing_concepts.append(kw)

        if rubric.required_keywords:
            kw_cov = len(matched_concepts) / len(rubric.required_keywords)
            w_sem = rubric.semantic_weight
            w_kw = rubric.keyword_weight
        else:
            kw_cov = 0.0
            w_sem = 1.0
            w_kw = 0.0

        weight_sum = max(w_sem + w_kw, 1e-6)
        raw_ratio = (w_sem * sim + w_kw * kw_cov) / weight_sum
        matched_misconceptions = [
            phrase
            for phrase in rubric.misconceptions
            if re.search(r"\b" + re.escape(phrase.lower()) + r"\b", lowered)
            and not self._has_negation_near(lowered, phrase)
        ]
        penalty = 0.0
        if negated_count and rubric.required_keywords:
            penalty += rubric.contradiction_penalty * (
                negated_count / len(rubric.required_keywords)
            )
        if matched_misconceptions:
            penalty += rubric.contradiction_penalty * len(matched_misconceptions)
        final_ratio = float(np.clip(raw_ratio - penalty, 0.0, 1.0))
        # Round to nearest 0.25 point for clean teacher-facing grading.
        awarded = round((final_ratio * rubric.max_points) * 4.0) / 4.0
        awarded = min(rubric.max_points, max(0.0, awarded))

        feedback_parts: list[str] = []
        if matched_concepts:
            feedback_parts.append(
                f"Demonstrated key concepts: {', '.join(matched_concepts)}."
            )
        if missing_concepts:
            feedback_parts.append(
                f"To earn full credit, address: {', '.join(missing_concepts)}."
            )
        if matched_misconceptions:
            feedback_parts.append(
                f"Misconception detected: {', '.join(matched_misconceptions)}."
            )
        elif negated_count:
            feedback_parts.append(
                "Check for contradicted or negated scientific statements."
            )
        if not feedback_parts:
            feedback_parts.append(
                f"Scored {awarded:g}/{rubric.max_points:g} based on semantic alignment."
            )

        elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
        return GraderResult(
            question_id=rubric.question_id,
            awarded_points=awarded,
            max_points=rubric.max_points,
            semantic_similarity=round(sim, 4),
            keyword_coverage=round(kw_cov, 4),
            contradiction_penalty=round(penalty, 4),
            matched_concepts=matched_concepts,
            missing_concepts=missing_concepts,
            feedback=" ".join(feedback_parts),
            grading_ms=elapsed,
            backend=self._backend,
        )
