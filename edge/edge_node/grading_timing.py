"""Read measured objective-grading durations from current and archived reports."""

import math


def ai_timing(answers: list[dict]) -> dict:
    written = [a for a in answers if "ocr_text" in a]
    if not written:
        return {}
    if not all(
        a.get("ai_batch_id") and isinstance(a.get("ai_batch_ms"), (int, float))
        for a in written
    ):
        # Historical results did not record request elapsed time. The longest
        # individual inference is a lower bound, never a sum of parallel calls.
        times = [
            a["ocr_ms"] + a["grading_ms"]
            for a in written
            if all(isinstance(a.get(k), (float, int)) for k in ("ocr_ms", "grading_ms"))
        ]
        return {"ai_inference_ms": round(max(times), 2)} if times else {}
    elapsed = round(
        sum({a["ai_batch_id"]: a["ai_batch_ms"] for a in written}.values()), 2
    )
    if written[0].get("first_ai_ms") is not None:
        return {"ai_ms": written[0]["first_ai_ms"], "refinement_ms": elapsed}
    return {"ai_ms": elapsed}


def measured_grading_ms(report: dict, *, page: int | None = None) -> float | None:
    grading = report.get("grading", {})
    pages = grading.get("page_reports")
    if pages is not None:
        sections = [
            item
            for item in pages
            if page is None or item.get("paper", {}).get("page") == page
        ]
    elif (
        page is None
        and (paper := report.get("paper_status"))
        and paper["page_count"] > 1
    ):
        return None  # The report only contains one page's timing.
    else:
        sections = [grading]
    samples = [item.get("grading_ms") for item in sections]
    if not samples or not all(
        type(sample) in (int, float) and math.isfinite(sample) and sample >= 0
        for sample in samples
    ):
        return None
    return round(sum(samples), 2)
