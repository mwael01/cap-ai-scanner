"""Submit only teacher-selected written crops for draft scoring."""

import base64
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
from fastapi import HTTPException

from edge_node.config import Settings
from edge_node.local_store import LocalStore
from edge_node.paper_models import WrittenReference as WrittenReference


def inference_routes(settings: Settings) -> tuple[str, ...]:
    if settings.heavy_api_url.rstrip("/") == "https://cap-bio-inference.vercel.app":
        return ("", "/ocr1", "/ocr2")
    return ("",)


def score_written(
    store: LocalStore,
    settings: Settings,
    submission_id: str,
    question_id: str,
    reference: WrittenReference,
) -> dict:
    return score_batch(store, settings, submission_id, {question_id: reference})


def score_batch(
    store: LocalStore,
    settings: Settings,
    submission_id: str,
    references: dict[str, WrittenReference],
    client: httpx.Client | None = None,
    page: int | None = None,
    page_crops: list[dict] | None = None,
    fast_draft: bool = False,
    images: dict[str, bytes] | None = None,
) -> dict:
    if page is None:
        report = store.get_submission(submission_id)
        if report is None:
            raise HTTPException(404, "Unknown submission")
        page_crops = report["grading"]["crops"]
    crops = {
        c["id"]: c for c in page_crops or [] if c["kind"] in ("short_answer", "essay")
    }
    if not references or any(
        q not in crops or not r.model_answer.strip() for q, r in references.items()
    ):
        raise HTTPException(
            422, "Select a written question and supply a reference answer"
        )
    if not settings.heavy_api_key:
        raise HTTPException(503, "Remote scoring disabled. Configure HEAVY_API_KEY.")
    rubrics = []
    for qid, reference in references.items():
        image = (
            images[qid]
            if images is not None
            else store.paper_image(submission_id, page, qid)
            if page is not None
            else store.image(submission_id, qid)
        )
        if not image:
            raise HTTPException(404, "Missing written crop")
        rubrics.append(
            dict(
                question_id=qid,
                fast_draft=fast_draft,
                max_points=crops[qid]["points"],
                image_base64=base64.b64encode(image).decode("ascii"),
                **reference.model_dump(),
            )
        )

    def submit(items: list[dict], route: str = "") -> dict:
        post = client.post if client is not None else httpx.post
        for attempt in range(2):
            try:
                response = post(
                    settings.heavy_api_url.rstrip("/") + route + "/score-heavy",
                    json={"finalize": False, "rubrics": items},
                    headers={
                        "Authorization": "Bearer "
                        + settings.heavy_api_key.get_secret_value()
                    },
                    timeout=httpx.Timeout(35 if fast_draft else 130, connect=2.0),
                )
                break
            except (httpx.ConnectTimeout, httpx.ConnectError):
                if attempt:
                    raise
        response.raise_for_status()
        result = response.json()
        if (
            [q["question_id"] for q in result["questions"]]
            != [i["question_id"] for i in items]
            or result["grading_status"] != "needs_review"
            or result["persisted"]
        ):
            raise ValueError("Invalid draft")
        return result

    def timed(result: dict) -> dict:
        # Parallel requests overlap. Count each batch once, including transport.
        duration = round((time.perf_counter() - started) * 1000, 2)
        batch = uuid4().hex
        for answer in result["questions"]:
            answer.update(ai_batch_id=batch, ai_batch_ms=duration)
        return result

    started = time.perf_counter()
    try:
        if client is None or len(rubrics) <= 1:
            return timed(submit(rubrics))
        # Bound simultaneous requests and preserve the original question order.
        with ThreadPoolExecutor(max_workers=3) as pool:
            routes = inference_routes(settings)
            results = pool.map(
                submit,
                ([r] for r in rubrics),
                (routes[i % len(routes)] for i in range(len(rubrics))),
            )
            return timed(
                {
                    "questions": [r["questions"][0] for r in results],
                    "persisted": False,
                    "grading_status": "needs_review",
                }
            )
    except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError) as exc:
        raise HTTPException(
            503, "AI unavailable. The scan is unchanged. Retry later."
        ) from exc
