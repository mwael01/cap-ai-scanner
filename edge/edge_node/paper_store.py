"""Durable page collection; finalize one normal submission per printed attempt."""

import json
import sqlite3
from uuid import uuid4

from edge_node.student_models import (
    StudentConflict,
    StudentError,
    StudentNotFound,
    utc_now,
)
from edge_node.student_store import StudentStore, fetch

PAPER_SCHEMA = """
CREATE TABLE IF NOT EXISTS local_paper_attempts (
 id TEXT PRIMARY KEY, exam_id TEXT NOT NULL REFERENCES local_exams(id),
 student_ref TEXT NOT NULL REFERENCES local_students(id),
 assignment_ref TEXT NOT NULL REFERENCES local_exam_assignments(id),
 page_count INTEGER NOT NULL, captured_at TEXT NOT NULL,
 submission_ref TEXT REFERENCES local_submissions(id)
);
CREATE TABLE IF NOT EXISTS local_paper_pages (
 attempt_ref TEXT NOT NULL REFERENCES local_paper_attempts(id),
 page INTEGER NOT NULL, capture_id TEXT NOT NULL UNIQUE, report_json TEXT NOT NULL,
 PRIMARY KEY(attempt_ref,page)
);
CREATE TABLE IF NOT EXISTS local_paper_images (
 attempt_ref TEXT NOT NULL, page INTEGER NOT NULL, name TEXT NOT NULL,
 jpeg BLOB NOT NULL, PRIMARY KEY(attempt_ref,page,name),
 FOREIGN KEY(attempt_ref,page) REFERENCES local_paper_pages(attempt_ref,page)
);
CREATE INDEX IF NOT EXISTS paper_pending_assignment
 ON local_paper_attempts(assignment_ref,submission_ref);
"""


class PaperStore:
    @staticmethod
    def ensure_paper_tables(db: sqlite3.Connection) -> None:
        # Additive extension, like sync bookkeeping; schema-v2 rows are untouched.
        db.executescript(PAPER_SCHEMA)

    @staticmethod
    def require_current_paper(db: sqlite3.Connection, exam: dict) -> None:
        if db.execute(
            "SELECT 1 FROM local_exams WHERE assessment_ref=? AND version_number>? "
            "AND template_id='a4-packet-v1'",
            (exam["assessment_ref"], exam["version_number"]),
        ).fetchone():
            raise StudentConflict(
                "This paper version was replaced. Download a fresh PDF."
            )

    def change_paper_key(self, exam_id: str, key: dict[str, str], reason: str) -> dict:
        counts = dict(regraded=0, review_required=0, skipped=0)
        with self.write() as db:
            row = db.execute(
                "SELECT * FROM local_exams WHERE id=?", (exam_id,)
            ).fetchone()
            if row is None:
                raise StudentNotFound("Saved exam does not exist")
            exam = self._exam(row)
            if exam["template_id"] != "a4-packet-v1":
                raise StudentError("Choose a saved personalized paper")
            self.require_current_paper(db, exam)
            choices = {
                q["id"]: {o["label"] for o in q["options"]}
                for q in exam["template"]["questions"]
            }
            if key.keys() != choices.keys() or any(
                v not in choices[k] for k, v in key.items()
            ):
                raise StudentError("Supply one valid answer for every saved question")
            if key == exam["answer_key"]:
                raise StudentError("The answer key has not changed")
            now = utc_now()
            updated = {**exam, "id": uuid4().hex, "answer_key": key, "created_at": now}
            self._insert_exam(db, updated)
            db.execute(
                "INSERT INTO local_rubrics(id,refs_json) "
                "SELECT ?,refs FROM enabled_rubrics WHERE exam_id=?",
                (updated["id"], exam["id"]),
            )
            rows = db.execute(
                "SELECT s.id FROM local_submissions s "
                "JOIN local_exams e ON e.id=s.exam_id "
                "WHERE e.assessment_ref=? AND e.template_id='a4-packet-v1'",
                (exam["assessment_ref"],),
            ).fetchall()
            for submission in rows:
                row = db.execute(
                    "SELECT s.id,s.report_json,r.source,r.reviewer "
                    "FROM local_submissions s "
                    "LEFT JOIN local_grading_revisions r "
                    "ON r.id=s.active_grading_revision_ref WHERE s.id=?",
                    (submission["id"],),
                ).fetchone()
                answers = json.loads(row["report_json"])["grading"]["answers"]
                if (
                    row["source"] != "automated"
                    or row["reviewer"] is not None
                    or {a["question_id"] for a in answers} != key.keys()
                ):
                    counts["skipped"] += 1
                    continue
                for answer in answers:
                    expected = key[answer["question_id"]]
                    answer["expected"] = expected
                    if answer["status"] in ("correct", "incorrect"):
                        correct = answer["selected"] == expected
                        answer.update(
                            status="correct" if correct else "incorrect",
                            awarded_points=answer["max_points"] if correct else 0,
                            feedback="Correct answer."
                            if correct
                            else f"Review this question. Expected {expected}.",
                        )
                review = any(a["needs_review"] for a in answers)
                pending_written = any(
                    q["kind"] in ("essay", "short_answer")
                    for q in exam["active_questions"]
                )
                final = not pending_written and not review
                revision = uuid4().hex
                db.execute(
                    "INSERT INTO local_grading_revisions "
                    "(id,submission_ref,exam_id,revision_number,earned_points,max_points,"
                    "answers_json,feedback_json,source,reason,created_at,finalized_at) "
                    "VALUES (?,?,?,(SELECT MAX(revision_number)+1 "
                    "FROM local_grading_revisions "
                    "WHERE submission_ref=?),?,?,?,?,'automated',?,?,?)",
                    (
                        revision,
                        row["id"],
                        updated["id"],
                        row["id"],
                        sum(a["awarded_points"] for a in answers),
                        sum(q["max_points"] for q in exam["active_questions"]),
                        json.dumps(answers),
                        json.dumps({a["question_id"]: a["feedback"] for a in answers}),
                        reason,
                        now,
                        now if final else None,
                    ),
                )
                db.execute(
                    "UPDATE local_submissions SET active_grading_revision_ref=?,"
                    "grading_status=?,"
                    "revision=revision+1,sync_status='pending' WHERE id=?",
                    (
                        revision,
                        "final"
                        if final
                        else "pending_heavy_ai"
                        if pending_written
                        else "needs_review",
                        row["id"],
                    ),
                )
                counts[
                    "review_required" if review and not pending_written else "regraded"
                ] += 1
        return {"exam": self.get_exam(updated["id"]), **counts}

    def paper_attempts(self, exam_id: str | None = None) -> list[dict]:
        with self.connection() as db:
            rows = db.execute(
                "SELECT a.*,s.name,s.student_code,COUNT(p.page) AS scanned_pages, "
                "GROUP_CONCAT(p.page) AS received_page_numbers, "
                "EXISTS(SELECT 1 FROM local_exams n JOIN local_exams e "
                "ON e.id=a.exam_id "
                "WHERE n.assessment_ref=e.assessment_ref "
                "AND n.template_id=e.template_id "
                "AND n.version_number>e.version_number) AS superseded "
                "FROM local_paper_attempts a JOIN local_students s "
                "ON s.id=a.student_ref LEFT JOIN local_paper_pages p "
                "ON p.attempt_ref=a.id WHERE (? IS NULL OR a.exam_id=?) "
                "GROUP BY a.id ORDER BY a.captured_at DESC LIMIT 100",
                (exam_id, exam_id),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            numbers = item.pop("received_page_numbers")
            item["received_pages"] = (
                sorted(int(n) for n in numbers.split(",")) if numbers else []
            )
            item["page_images"] = {
                str(page): (
                    f"papers/scans/{item['exam_id']}/{item['id']}/"
                    f"page{page}/annotated.jpg"
                )
                for page in item["received_pages"]
            }
            items.append(item)
        return items

    def paper_image(self, attempt: str, page: int, name: str) -> bytes | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT jpeg FROM local_paper_images WHERE attempt_ref=? "
                "AND page=? AND name=?",
                (attempt, page, name),
            ).fetchone()
        return bytes(row[0]) if row else None

    def save_paper_page(
        self, report: dict, images: dict[str, bytes], exam: dict
    ) -> dict:
        self.require_capacity(sum(map(len, images.values())) * 2)
        paper = report["grading"]["paper"]
        attempt_id, page = paper["attempt_id"], paper["page"]
        identity = report["identity"]
        if identity.get("status") != "linked" or identity.get("method") != "qr":
            raise StudentError(
                "Paper student QR must match an active roster student and any "
                "manual selection; resolve the roster/selection before rescanning"
            )
        with self.write() as db:
            self.require_current_paper(db, exam)
            fetch(db, "students", identity["student_ref"], active=True)
            attempt = db.execute(
                "SELECT * FROM local_paper_attempts WHERE id=?", (attempt_id,)
            ).fetchone()
            if attempt is None:
                # Match the existing capture-created assignment policy.
                assignment = StudentStore._assignment(
                    db,
                    identity["student_ref"],
                    exam["assessment_ref"],
                    sum(q["max_points"] for q in exam["active_questions"]),
                    report["captured_at"],
                    origin="capture",
                )
                db.execute(
                    "INSERT INTO local_paper_attempts VALUES (?,?,?,?,?,?,NULL)",
                    (
                        attempt_id,
                        exam["id"],
                        identity["student_ref"],
                        assignment,
                        paper["page_count"],
                        report["captured_at"],
                    ),
                )
            elif (
                attempt["exam_id"] != exam["id"]
                or attempt["student_ref"] != identity["student_ref"]
                or attempt["page_count"] != paper["page_count"]
            ):
                raise StudentConflict("Printed attempt belongs to another exam/student")
            existing = db.execute(
                "SELECT report_json FROM local_paper_pages "
                "WHERE attempt_ref=? AND page=?",
                (attempt_id, page),
            ).fetchone()
            duplicate = existing is not None
            if duplicate:
                # Keep the first scan immutable, including all image bytes.
                report = json.loads(existing[0])
            else:
                db.execute(
                    "INSERT INTO local_paper_pages VALUES (?,?,?,?)",
                    (attempt_id, page, report["capture_id"], json.dumps(report)),
                )
                db.executemany(
                    "INSERT INTO local_paper_images VALUES (?,?,?,?)",
                    [(attempt_id, page, name, data) for name, data in images.items()],
                )
            rows = db.execute(
                "SELECT page,report_json FROM local_paper_pages "
                "WHERE attempt_ref=? ORDER BY page",
                (attempt_id,),
            ).fetchall()
            received = [r["page"] for r in rows]
            complete = received == list(range(1, paper["page_count"] + 1))
            status = {
                **paper,
                "received_pages": received,
                "missing_pages": [
                    p for p in range(1, paper["page_count"] + 1) if p not in received
                ],
                "complete": complete,
                "duplicate": duplicate,
                "submission_id": attempt_id if complete else None,
            }
            if complete:
                saved = db.execute(
                    "SELECT report_json FROM local_submissions WHERE id=?",
                    (attempt_id,),
                ).fetchone()
                if saved:
                    return {**json.loads(saved[0]), "paper_status": status}
                pages = [json.loads(row["report_json"]) for row in rows]
                answers = [
                    {**answer, "page": row["grading"]["paper"]["page"]}
                    for row in pages
                    for answer in row["grading"]["answers"]
                ]
                total = sum(a["awarded_points"] for a in answers)
                maximum = sum(a["max_points"] for a in answers)
                all_images = {
                    f"page{r['page']}_{r['name']}": bytes(r["jpeg"])
                    for r in db.execute(
                        "SELECT page,name,jpeg FROM local_paper_images "
                        "WHERE attempt_ref=?",
                        (attempt_id,),
                    )
                }
                crops = [
                    {**crop, "page": p["grading"]["paper"]["page"]}
                    for p in pages
                    for crop in p["grading"].get("crops", [])
                ]
                if {a["question_id"] for a in answers} != {
                    q["id"]
                    for q in exam["active_questions"]
                    if q["kind"] in ("mcq", "true_false")
                } or {c["id"] for c in crops if c["status"] == "pending_heavy_ai"} != {
                    q["id"]
                    for q in exam["active_questions"]
                    if q["kind"] in ("essay", "short_answer")
                }:
                    raise StudentError("Collected pages do not cover the saved exam")
                for crop in crops:
                    key = f"page{crop['page']}_{crop['id']}"
                    if key in all_images and crop["id"] not in all_images:
                        all_images[crop["id"]] = all_images[key]
                # Existing viewers retain their default first-page preview.
                all_images.update(
                    {
                        name: all_images[f"page1_{name}"]
                        for name in ("raw", "warped", "annotated")
                    }
                )
                grading = {
                    **report["grading"],
                    "answers": answers,
                    "crops": crops,
                    "objective_score": total,
                    "objective_max_score": maximum,
                    "objective_percentage": round(100 * total / maximum, 2),
                    "needs_review": any(a["needs_review"] for a in answers),
                    "page_reports": [p["grading"] for p in pages],
                }
                report = {
                    **report,
                    "capture_id": attempt_id,
                    "grading": grading,
                    "captured_at": min(p["captured_at"] for p in pages),
                    "paper_status": status,
                    "images": {
                        name: f"/grade/{attempt_id}/images/{name}"
                        for name in all_images
                    },
                    "image_rotations": {
                        **{
                            f"page{p['grading']['paper']['page']}_raw": p.get(
                                "preview_rotation", 0
                            )
                            for p in pages
                        },
                        "raw": pages[0].get("preview_rotation", 0),
                    },
                }
                self.require_capacity(sum(map(len, all_images.values())))
                self._save(db, report, all_images, exam)
                db.execute(
                    "UPDATE local_paper_attempts SET submission_ref=? WHERE id=?",
                    (attempt_id, attempt_id),
                )
                return report
            return {
                **report,
                "paper_status": status,
                "storage": {"saved": True, "sync_status": "awaiting_pages"},
                "images": {
                    name: (
                        f"/papers/local/attempts/{attempt_id}/pages/{page}"
                        f"/images/{name}"
                    )
                    for name in images
                },
            }
