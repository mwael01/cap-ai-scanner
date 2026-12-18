"""Publish automatic grades and refine only the matching automated revision."""

import json
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException
from loguru import logger

from edge_node.config import Settings
from edge_node.grading_timing import ai_timing
from edge_node.heavy import WrittenReference, inference_routes, score_batch
from edge_node.local_store import LocalStore
from edge_node.student_models import utc_now
from edge_node.student_schema import encode
from edge_node.sync_worker import SyncWorker

FIRST_PASS = "AI grade · Checking handwriting"


class WrittenWorker:
    def __init__(self, store: LocalStore, settings: Settings, sync: SyncWorker) -> None:
        self.store, self.settings, self.sync = store, settings, sync
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.refine_wake = threading.Event()
        self.refiner = threading.Thread(
            target=self.refine_loop, name="ocr-review", daemon=True
        )
        self.client: httpx.Client | None = None
        self.last_prepare = -60.0
        self.grade_changed: Callable[[], None] | None = None
        self.preparation = "idle"
        self.prepare_lock = threading.Lock()
        self.pipeline = ThreadPoolExecutor(max_workers=1)
        self.pending: dict[tuple[str, str], tuple[dict[str, bytes], Future]] = {}
        self.pending_lock = threading.Lock()
        # Only the scoring thread accesses this cache. Stored packet pages are
        # immutable. A changed rubric or a different attempt always misses.
        self.early: deque[tuple[dict, list[dict]]] = deque(maxlen=8)
        self.scored: dict[tuple[str, str, str], dict] = {}
        self.thread = threading.Thread(
            target=self.run, name="written-scoring", daemon=True
        )

    def start(self) -> None:
        if self.settings.heavy_api_key:
            self.client = httpx.Client(
                limits=httpx.Limits(max_connections=12, keepalive_expiry=60)
            )
            self.thread.start()
            self.refiner.start()

    def prepare(self, exam_id: str) -> None:
        if self.client is None:
            return
        with self.prepare_lock:
            if (
                self.preparation == "loading"
                or time.monotonic() - self.last_prepare < 45
            ):
                return
            self.preparation = "loading"
            self.last_prepare = time.monotonic()
        threading.Thread(target=self._prepare, args=(exam_id,), daemon=True).start()

    def prefetch(
        self, paper: dict, crops: list[dict], images: dict[str, bytes]
    ) -> None:
        """Overlap inference with annotation and storage for the last missing page."""
        if self.client is None or len(crops) > 3:
            return
        try:
            sid = paper["attempt_id"]
            with self.store.connection() as db:
                row = db.execute(
                    """SELECT w.refs FROM local_paper_attempts a
                    JOIN enabled_rubrics w ON w.exam_id=a.exam_id
                    WHERE a.id=? AND a.exam_id=? AND a.page_count=? AND
                    (SELECT count(*) FROM local_paper_pages
                     WHERE attempt_ref=a.id)=a.page_count-1
                    AND NOT EXISTS(SELECT 1 FROM local_paper_pages
                     WHERE attempt_ref=a.id AND page=?)""",
                    (sid, paper["exam_id"], paper["page_count"], paper["page"]),
                ).fetchone()
            if not row:
                return
            refs = json.loads(row["refs"])
            batch = {c["id"]: WrittenReference(**refs[c["id"]]) for c in crops}
            with self.pending_lock:
                if len(self.pending) >= 4:
                    return
                future = self.pipeline.submit(
                    score_batch,
                    self.store,
                    self.settings,
                    sid,
                    batch,
                    client=self.client,
                    page=paper["page"],
                    page_crops=crops,
                    fast_draft=False,
                    images=images,
                )
                self.pending[(sid, row["refs"])] = (
                    {k: sha256(v).digest() for k, v in images.items()},
                    future,
                )
        except Exception:
            logger.warning("Early inference unavailable, using saved page")

    def page_saved(self, report: dict) -> None:
        paper = report["paper_status"]
        if paper["complete"] or paper["duplicate"] or self.client is None:
            return
        crops = [
            c
            for c in report["grading"]["crops"]
            if c["kind"] in ("essay", "short_answer")
        ]
        if crops:
            self.early.append((paper, crops))
        else:
            self.prepare(paper["exam_id"])

    def score_page(self, paper: dict, crops: list[dict]) -> None:
        with self.store.connection() as db:
            row = db.execute(
                "SELECT refs FROM enabled_rubrics WHERE exam_id=?", (paper["exam_id"],)
            ).fetchone()
        if not row:
            return
        refs = json.loads(row["refs"])
        sid = paper["attempt_id"]
        for offset in range(0, len(crops), 4):
            batch = {
                c["id"]: WrittenReference(**refs[c["id"]])
                for c in crops[offset : offset + 4]
            }
            result = score_batch(
                self.store,
                self.settings,
                sid,
                batch,
                client=self.client,
                page=paper["page"],
                page_crops=crops,
                fast_draft=False,
            )
            for q in result["questions"]:
                if len(self.scored) >= 64:
                    self.scored.pop(next(iter(self.scored)))
                self.scored[(sid, row["refs"], q["question_id"])] = q

    def _prepare(self, exam_id: str) -> None:
        try:
            with self.store.connection() as db:
                if not db.execute(
                    "SELECT 1 FROM enabled_rubrics WHERE exam_id=?", (exam_id,)
                ).fetchone():
                    self.last_prepare = -60.0
                    self.preparation = "idle"
                    return
            if self.client and self.settings.heavy_api_key:
                routes = inference_routes(self.settings)
                if len(routes) == 3:
                    routes += tuple(f"/lines{i}" for i in range(9))
                urls = [
                    self.settings.heavy_api_url.rstrip("/") + route + "/prepare"
                    for route in routes
                ]
                headers = {
                    "Authorization": "Bearer "
                    + self.settings.heavy_api_key.get_secret_value()
                }
                client = self.client

                def prepare_route(url: str) -> None:
                    for attempt in range(2):
                        try:
                            client.post(
                                url,
                                headers=headers,
                                timeout=httpx.Timeout(30, connect=2.0),
                            ).raise_for_status()
                            return
                        except (httpx.ConnectError, httpx.ConnectTimeout):
                            if attempt:
                                raise

                with ThreadPoolExecutor(max_workers=len(urls)) as pool:
                    list(pool.map(prepare_route, urls))
                self.preparation = "ready"
        except Exception:
            self.preparation = "unavailable"
            logger.warning("AI preparation skipped. Saved scans will retry normally.")

    def close(self) -> None:
        self.stop.set()
        self.pipeline.shutdown(wait=False, cancel_futures=True)
        self.wake.set()
        self.refine_wake.set()
        if self.thread.is_alive():
            self.thread.join(1)
        if self.refiner.is_alive():
            self.refiner.join(1)
        if self.client and not self.thread.is_alive() and not self.refiner.is_alive():
            self.client.close()

    def refine_loop(self) -> None:
        while not self.stop.is_set():
            self.refine_wake.clear()
            try:
                if self.process_one(refine=True):
                    continue
            except Exception:
                logger.warning("OCR refinement deferred")
            self.refine_wake.wait(15)

    def run(self) -> None:
        while not self.stop.is_set():
            self.wake.clear()
            try:
                if self.process_one():
                    continue
                if self.early:
                    self.score_page(*self.early.popleft())
                    continue
            except Exception:
                logger.warning("Written queue unavailable. Retrying shortly.")
            self.wake.wait(15)

    def process_one(self, *, refine: bool = False) -> bool:
        with self.store.connection() as db:
            job = db.execute(
                """
                SELECT j.*, r.submission_ref,r.exam_id,r.answers_json,r.max_points,
                       s.grading_status
                FROM written_jobs j JOIN local_grading_revisions r ON r.id=j.base
                JOIN local_submissions s ON s.active_grading_revision_ref=r.id
                AND s.id=r.submission_ref WHERE j.retry_at<=?
                AND ((?=0 AND s.grading_status='pending_heavy_ai'
                      AND r.finalized_at IS NULL)
                  OR (?=1 AND ((s.grading_status='final' AND r.reason=?)
                      OR (s.grading_status='needs_review' AND r.finalized_at IS NULL))))
                AND r.source='automated' ORDER BY j.rowid LIMIT 1
            """,
                (time.time(), int(refine), int(refine), FIRST_PASS),
            ).fetchone()
        if not job:
            return False
        sid = job["submission_ref"]
        try:
            previous = json.loads(job["answers_json"])
            first = ai_timing(previous).get("ai_ms") if refine else None
            answers = [a for a in previous if a["kind"] in ("mcq", "true_false")]
            refs = json.loads(job["refs"])
            report = self.store.get_submission(sid)
            crops = {
                c["id"]: c
                for c in report["grading"]["crops"]
                if c["kind"] in ("essay", "short_answer")
            }
            if set(refs) != set(crops):
                raise ValueError("Written rubric mismatch")
            if not refine:
                with self.pending_lock:
                    pending = self.pending.pop((sid, job["refs"]), None)
                if pending:
                    digests, future = pending
                    if all(
                        sha256(self.store.image(sid, k) or b"").digest() == v
                        for k, v in digests.items()
                    ):
                        try:
                            for q in future.result()["questions"]:
                                self.scored[(sid, job["refs"], q["question_id"])] = q
                        except Exception:
                            logger.warning("Retrying early inference with saved crops")
            questions = []
            ids = []
            for qid in crops:
                cached = (
                    None if refine else self.scored.pop((sid, job["refs"], qid), None)
                )
                if cached is None:
                    ids.append(qid)
                else:
                    questions.append(cached)
            for offset in range(0, len(ids), 4):
                if self.stop.is_set():
                    return False
                draft = score_batch(
                    self.store,
                    self.settings,
                    sid,
                    {k: WrittenReference(**refs[k]) for k in ids[offset : offset + 4]},
                    client=self.client,
                    fast_draft=False,
                )
                questions.extend(draft["questions"])
            for q in questions:
                qid = q["question_id"]
                ref = WrittenReference(**refs[qid]).model_dump()
                if (
                    q["max_points"] != crops[qid]["points"]
                    or not 0 <= q["awarded_points"] <= q["max_points"]
                    or not isinstance(q["ocr_text"], str)
                    or not 0 <= q["ocr_confidence"] <= 1
                ):
                    raise ValueError("Invalid draft score")
                answers.append(
                    {
                        **q,
                        **({"first_ai_ms": first} if first is not None else {}),
                        "kind": crops[qid]["kind"],
                        "status": "graded",
                        "needs_review": False,
                        "reference": ref,
                    }
                )
            if (
                len({a["question_id"] for a in answers}) != len(answers)
                or abs(sum(a["max_points"] for a in answers) - job["max_points"]) > 1e-6
            ):
                raise ValueError("Incomplete grading revision")
            if self.stop.is_set():
                return False
            with self.store.write() as db:
                current = db.execute(
                    """SELECT 1 FROM local_submissions s
                    JOIN written_jobs j ON j.base=s.active_grading_revision_ref
                    WHERE s.id=? AND j.base=?
                    AND s.grading_status=?""",
                    (sid, job["base"], job["grading_status"]),
                ).fetchone()
                if current:
                    rid = uuid4().hex
                    now = utc_now()
                    # Preserve independent OMR flags for ambiguous bubbles.
                    flagged = any(a.get("needs_review") for a in answers)
                    db.execute(
                        """INSERT INTO local_grading_revisions
                    (id,submission_ref,exam_id,revision_number,earned_points,max_points,
                    answers_json,feedback_json,source,reason,created_at,finalized_at)
                    VALUES (?,?,?,(SELECT MAX(revision_number)+1
                    FROM local_grading_revisions
                    WHERE submission_ref=?),?,?,?,?,'automated',
                    ?,?,?)""",
                        (
                            rid,
                            sid,
                            job["exam_id"],
                            sid,
                            round(sum(a["awarded_points"] for a in answers), 8),
                            job["max_points"],
                            encode(answers),
                            encode(
                                {
                                    a["question_id"]: a.get("feedback", "")
                                    for a in answers
                                }
                            ),
                            "AI grade",
                            now,
                            None if flagged else now,
                        ),
                    )
                    db.execute(
                        """UPDATE local_submissions SET grading_status=?,
                    needs_review=?, active_grading_revision_ref=?, revision=revision+1,
                    sync_status='pending' WHERE id=?""",
                        (
                            "needs_review" if flagged else "final",
                            int(flagged),
                            rid,
                            sid,
                        ),
                    )
                db.execute("DELETE FROM written_jobs WHERE base=?", (job["base"],))
        except Exception as exc:
            logger.warning(
                "Written scoring deferred for {} ({})", sid, type(exc).__name__
            )
            delay = min(900, 15 * 2 ** min(6, job["attempts"]))
            with self.store.write() as db:
                db.execute(
                    "UPDATE written_jobs SET retry_at=?, attempts=attempts+1 "
                    "WHERE base=?",
                    (time.time() + delay, job["base"]),
                )
            return True
        # Sample only after the final revision commits. A timing-write failure
        # must never retry or replace the already committed grade.
        if current and not refine and report.get("grading_started_at"):
            finished = datetime.now(UTC)
            try:
                start = datetime.fromisoformat(report["grading_started_at"])
                elapsed = round((finished - start).total_seconds() * 1000, 2)
                if elapsed >= 0:
                    with self.store.write() as db:
                        db.execute(
                            "INSERT INTO local_grade_timings VALUES (?,?)",
                            (rid, elapsed),
                        )
            except Exception:
                logger.warning("Unable to record elapsed grading time for {}", sid)
        if self.grade_changed:
            self.grade_changed()
        self.sync.request_sync()
        return True

    def routes(self, app: FastAPI) -> None:
        @app.get("/submissions/local/{sid}/score")
        def score(sid: str) -> dict:
            value = self.store.active_scores([sid]).get(sid)
            if not value:
                raise HTTPException(404, "Unknown submission")
            return value

        @app.post("/exams/local/{eid}/written/prepare")
        def warm(eid: str) -> dict:
            with self.store.connection() as db:
                if (
                    not self.client
                    or not db.execute(
                        "SELECT 1 FROM enabled_rubrics WHERE exam_id=?", (eid,)
                    ).fetchone()
                ):
                    return {"state": "idle"}
            self.prepare(eid)
            return {"state": self.preparation}

        @app.get("/exams/local/{eid}/written")
        def rubric(eid: str) -> dict:
            exam = self.store.get_exam(eid)
            if not exam:
                raise HTTPException(404, "Unknown exam")
            with self.store.connection() as db:
                row = db.execute(
                    "SELECT refs FROM enabled_rubrics WHERE exam_id=?", (eid,)
                ).fetchone()
                pending = db.execute(
                    """SELECT COUNT(*), COUNT(CASE WHEN j.attempts>0 THEN 1 END)
                    FROM written_jobs j JOIN local_submissions s
                    ON s.active_grading_revision_ref=j.base
                    JOIN local_grading_revisions r ON r.id=j.base WHERE r.exam_id=?""",
                    (eid,),
                ).fetchone()
            return dict(
                questions=[
                    c
                    for c in exam["template"]["crops"]
                    if c["kind"] in ("essay", "short_answer")
                ],
                references={
                    k: WrittenReference(**v).model_dump()
                    for k, v in json.loads(row[0]).items()
                }
                if row
                else {},
                pending=pending[0],
                retrying=pending[1],
            )

        @app.post("/exams/local/{eid}/written")
        def configure(eid: str, refs: dict[str, WrittenReference]) -> dict:
            questions = rubric(eid)["questions"]
            if refs and not self.settings.heavy_api_key:
                raise HTTPException(503, "Configure HEAVY_API_KEY on the scanner.")
            if refs and (
                set(refs) != {q["id"] for q in questions}
                or any(not r.model_answer.strip() for r in refs.values())
            ):
                raise HTTPException(
                    422, "Supply a reference for every written question."
                )
            with self.store.write() as db:
                if questions:
                    db.execute(
                        """INSERT INTO local_rubrics(id,refs_json) VALUES (?,?)
                        ON CONFLICT(id) DO UPDATE SET refs_json=excluded.refs_json,
                        revision=revision+1,sync_status='pending'
                        WHERE refs_json!=excluded.refs_json""",
                        (eid, encode({k: v.model_dump() for k, v in refs.items()})),
                    )
            self.sync.request_sync()
            return rubric(eid)

        @app.post("/submissions/local/{sid}/queue-written")
        def enqueue(sid: str, expected_revision: int | None = None) -> dict:
            # Explicitly re-score the original immutable images without resetting
            # the visible draft or creating a second attempt for this student.
            with self.store.write() as db:
                result = db.execute(
                    """INSERT INTO written_jobs(base,refs)
                SELECT r.id,w.refs FROM local_submissions s
                JOIN local_grading_revisions r
                ON r.id=s.active_grading_revision_ref
                JOIN enabled_rubrics w ON w.exam_id=r.exam_id
                WHERE s.id=? AND (
                    (? IS NULL AND s.grading_status='pending_heavy_ai') OR
                    (s.revision=? AND s.grading_status='needs_review'
                     AND s.sync_status='synced')
                ) AND
                r.source='automated' AND r.finalized_at IS NULL
                ON CONFLICT(base) DO UPDATE SET retry_at=0""",
                    (sid, expected_revision, expected_revision),
                )
                if not result.rowcount:
                    raise HTTPException(
                        409, "Check the current revision, grading status and rubric."
                    )
            if expected_revision is None:
                self.wake.set()
            else:
                self.refine_wake.set()
            return {"queued": True}
