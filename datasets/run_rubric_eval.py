"""Evaluate rubrics/stem_rubrics.json against datasets/stem_essay_benchmark.csv.

Supports running either against a live backend URL (POST /score-heavy) on a VPS
or Codespaces, or locally in-process when backend dependencies are installed.
"""

from __future__ import annotations

import argparse
import base64
import csv
import json
from pathlib import Path
from typing import Any

import cv2
import httpx
import numpy as np

DEFAULT_RUBRICS = Path("rubrics/stem_rubrics.json")
DEFAULT_BENCHMARK = Path("datasets/stem_essay_benchmark.csv")


def _blank_crop_b64() -> str:
    img = np.full((80, 320, 3), 255, dtype=np.uint8)
    cv2.putText(img, "Sample", (10, 45), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (20, 20, 20), 2)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return base64.b64encode(buf.tobytes()).decode("ascii")


def evaluate_remote(
    *,
    backend_url: str,
    rubrics_path: Path,
    benchmark_path: Path,
    out_path: Path | None = None,
) -> dict[str, Any]:
    rubric_doc = json.loads(rubrics_path.read_text(encoding="utf-8"))
    qmap = {q["question_id"]: q for q in rubric_doc["written_questions"]}
    weights = rubric_doc.get("scoring_formula", {})
    sem_w = float(weights.get("semantic_weight", 0.60))
    kw_w = float(weights.get("keyword_weight", 0.40))

    with benchmark_path.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    crop_b64 = _blank_crop_b64()
    results: list[dict[str, Any]] = []
    within_half = 0
    within_one = 0
    abs_errors: list[float] = []

    with httpx.Client(base_url=backend_url.rstrip("/"), timeout=30.0) as client:
        for row in rows:
            qid = row["question_id"]
            q_rubric = qmap[qid]
            human_score = float(row["human_score"])
            max_pts = float(q_rubric["max_points"])
            payload = {
                "rubrics": [
                    {
                        "question_id": qid,
                        "max_points": max_pts,
                        "model_answer": q_rubric["model_answer"],
                        "required_keywords": q_rubric["required_keywords"],
                        "synonyms": q_rubric.get("synonyms", {}),
                        "misconceptions": q_rubric.get("misconceptions", []),
                        "semantic_weight": sem_w,
                        "keyword_weight": kw_w,
                        "image_base64": crop_b64,
                        "mock_ocr_text": row["student_answer"],
                    }
                ]
            }
            res = client.post("/score-heavy", json=payload)
            res.raise_for_status()
            body = res.json()
            pred_score = float(body["questions"][0]["awarded_points"])
            err = abs(pred_score - human_score)
            abs_errors.append(err)
            if err <= 0.5:
                within_half += 1
            if err <= 1.0:
                within_one += 1
            results.append(
                {
                    "sample_id": row["sample_id"],
                    "question_id": qid,
                    "human_score": human_score,
                    "predicted_score": pred_score,
                    "abs_error": round(err, 3),
                    "feedback": body["questions"][0]["feedback"],
                    "total_ms": body["total_ms"],
                }
            )

    n = len(rows)
    summary = {
        "total_samples": n,
        "within_0_5_accuracy_pct": round(100.0 * within_half / n, 2) if n else 0.0,
        "within_1_0_accuracy_pct": round(100.0 * within_one / n, 2) if n else 0.0,
        "mae_points": round(sum(abs_errors) / n, 3) if n else 0.0,
        "results": results,
    }
    if out_path is not None:
        out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--backend-url",
        default="http://localhost:7860",
        help="Running Milestone 9 backend URL",
    )
    parser.add_argument("--rubrics", type=Path, default=DEFAULT_RUBRICS)
    parser.add_argument("--benchmark", type=Path, default=DEFAULT_BENCHMARK)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    summary = evaluate_remote(
        backend_url=args.backend_url,
        rubrics_path=args.rubrics,
        benchmark_path=args.benchmark,
        out_path=args.out,
    )
    print(
        json.dumps(
            {k: v for k, v in summary.items() if k != "results"},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
