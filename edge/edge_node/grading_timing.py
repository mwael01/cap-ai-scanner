"""Read measured objective-grading durations from current and archived reports."""

import math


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
