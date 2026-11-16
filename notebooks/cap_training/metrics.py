"""Unambiguous score metrics; synthetic diagnostics never become acceptance proof."""

import math


def score_metrics(
    gold: list[float], predicted: list[float], max_points: float = 3
) -> dict:
    if not gold or len(gold) != len(predicted):
        raise ValueError(
            "Metrics require equally sized, nonempty predictions and labels"
        )
    if any(not math.isfinite(v) or not 0 <= v <= 1 for v in gold + predicted):
        raise ValueError("Use finite normalized scores between zero and one")
    errors = [abs(a - b) * max_points for a, b in zip(gold, predicted, strict=True)]
    quarters_gold = [int(round(v * max_points * 4)) for v in gold]
    quarters_pred = [int(round(v * max_points * 4)) for v in predicted]
    return {
        "sample_count": len(gold),
        "max_points": max_points,
        "mae_points": sum(errors) / len(errors),
        "within_half_point_accuracy": sum(v <= 0.5 + 1e-9 for v in errors)
        / len(errors),
        "exact_quarter_point_accuracy": sum(
            a == b for a, b in zip(quarters_gold, quarters_pred, strict=True)
        )
        / len(gold),
        "half_point_tolerance": 0.5,
        "evaluation_scope": "synthetic_unreviewed_diagnostic",
        "eligible_for_real_accuracy_claim": False,
    }
