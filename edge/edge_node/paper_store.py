"""Durable page collection; finalize one normal submission per printed attempt."""

import json
import sqlite3

from edge_node.student_models import StudentConflict, StudentError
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

    def paper_attempts(self, exam_id: str | None = None) -> list[dict]:
        with self.connection() as db:
            rows = db.execute(
                "SELECT a.*,s.name,s.student_code,COUNT(p.page) AS scanned_pages, "
                "GROUP_CONCAT(p.page) AS received_page_numbers "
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
        with self.connection() as db, db:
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
                if {a["question_id"] for a in answers} != {
                    q["id"] for q in exam["active_questions"]
                }:
                    raise StudentError("Collected pages do not cover the saved exam")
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
