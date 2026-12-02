"""Local roster/assignment/review behavior. All writes share the capture database."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

from edge_node.student_models import (
    AssessmentPatch,
    AssignmentRequest,
    GroupCreate,
    GroupPatch,
    LinkStudentRequest,
    MembershipRequest,
    ReviewRequest,
    StudentConflict,
    StudentCreate,
    StudentError,
    StudentNotFound,
    StudentPatch,
    WithdrawRequest,
    utc_now,
)
from edge_node.student_schema import (
    encode,
    initial_revision,
    objective_definitions,
    paper_question_definitions,
)

TABLES = {
    "students": "local_students",
    "classes": "local_classes",
    "subjects": "local_subjects",
    "assessments": "local_assessments",
    "assignments": "local_exam_assignments",
    "submissions": "local_submissions",
}


def exam_question_definitions(row: sqlite3.Row) -> list[dict]:
    return paper_question_definitions(
        json.loads(row["template_json"]), json.loads(row["active_questions_json"])
    )


def fetch(db: sqlite3.Connection, kind: str, ref: str, *, active: bool = False) -> dict:
    row = db.execute(f"SELECT * FROM {TABLES[kind]} WHERE id=?", (ref,)).fetchone()
    if row is None:
        raise StudentNotFound(f"{kind}: record not found")
    result = dict(row)
    if "archived" in result:
        result["archived"] = bool(result["archived"])
    if active and result.get("archived"):
        raise StudentConflict(f"{kind}: record is archived")
    return result


def checked_revision(row: dict, expected: int) -> None:
    if row["revision"] != expected:
        raise StudentConflict(f"Stale revision: current revision is {row['revision']}")


def update(db: sqlite3.Connection, kind: str, row: dict, values: dict) -> dict:
    values = {k: v for k, v in values.items() if row.get(k) != v}
    if not values:
        return row
    # Field names are selected by typed request models, never raw request JSON.
    fields = list(values)
    extra = ",updated_at=?" if "updated_at" in row else ""
    args = (
        [values[k] for k in fields]
        + ([utc_now()] if extra else [])
        + [row["id"], row["revision"]]
    )
    changed = db.execute(
        f"UPDATE {TABLES[kind]} SET "
        + ",".join(f"{k}=?" for k in fields)
        + f",revision=revision+1,sync_status='pending'{extra} "
        "WHERE id=? AND revision=?",
        args,
    )
    if changed.rowcount != 1:
        raise StudentConflict("Record changed; reload before editing")
    return fetch(db, kind, row["id"])


class StudentStore:
    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        self.require_capacity()
        with self.connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except sqlite3.IntegrityError as exc:
                raise StudentConflict(
                    "Duplicate code or conflicting relationship"
                ) from exc

    def student(self, ref: str, *, active: bool = False) -> dict:
        with self.connection() as db:
            row = fetch(db, "students", ref, active=active)
            row["memberships"] = [
                dict(r)
                for r in db.execute(
                    """
SELECT e.*, c.name class_name, c.code class_code FROM local_enrollments
e
"""
                    "JOIN local_classes c ON c.id=e.class_ref WHERE student_ref=? "
                    "ORDER BY joined_at,id",
                    (ref,),
                )
            ]
        return row

    def students(
        self,
        query: str = "",
        class_ref: str | None = None,
        archived: bool = False,
        limit: int = 20,
        offset: int = 0,
    ) -> dict:
        sql = "SELECT s.* FROM local_students s WHERE s.archived=?"
        args = [int(archived)]
        if query:
            sql += " AND (s.student_code=? OR instr(lower(s.name),lower(?))>0)"
            args.extend([query, query])
        if class_ref:
            sql += """
 AND EXISTS(SELECT 1 FROM local_enrollments e WHERE e.student_ref=s.id
AND e.class_ref=? AND e.left_at IS NULL)
"""
            args.append(class_ref)
        with self.connection() as db:
            rows = db.execute(
                sql + " ORDER BY s.name,s.id LIMIT ? OFFSET ?",
                args + [limit + 1, offset],
            ).fetchall()
        return {
            "items": [dict(r) for r in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None,
        }

    @staticmethod
    def _new_student(
        db: sqlite3.Connection, values: dict, ref: str | None = None
    ) -> dict:
        now = utc_now()
        ref = ref or uuid4().hex
        db.execute(
            """
INSERT INTO local_students(id, student_code, name, email, created_at,
updated_at) VALUES (?, ?, ?, ?, ?, ?)
""",
            (
                ref,
                values["student_code"],
                values["name"],
                values.get("email"),
                now,
                now,
            ),
        )
        return fetch(db, "students", ref)

    def create_student(self, request: StudentCreate) -> dict:
        with self.write() as db:
            return self._new_student(db, request.model_dump())

    def patch_student(self, ref: str, request: StudentPatch) -> dict:
        with self.write() as db:
            row = fetch(db, "students", ref)
            checked_revision(row, request.expected_revision)
            return update(
                db,
                "students",
                row,
                request.model_dump(exclude_unset=True, exclude={"expected_revision"}),
            )

    def groups(self, kind: str, archived: bool = False) -> list[dict]:
        with self.connection() as db:
            return [
                dict(r)
                for r in db.execute(
                    f"SELECT * FROM {TABLES[kind]} WHERE archived=? ORDER BY name,id",
                    (int(archived),),
                )
            ]

    def create_group(self, kind: str, request: GroupCreate) -> dict:
        now = utc_now()
        ref = uuid4().hex
        with self.write() as db:
            db.execute(
                f"INSERT INTO {TABLES[kind]} "
                "(id,code,name,academic_year,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?)",
                (ref, request.code, request.name, request.academic_year, now, now),
            )
            return fetch(db, kind, ref)

    def patch_group(self, kind: str, ref: str, request: GroupPatch) -> dict:
        with self.write() as db:
            row = fetch(db, kind, ref)
            checked_revision(row, request.expected_revision)
            return update(
                db,
                kind,
                row,
                request.model_dump(exclude_unset=True, exclude={"expected_revision"}),
            )

    @staticmethod
    def _enroll(db: sqlite3.Connection, student_ref: str, class_ref: str) -> bool:
        fetch(db, "classes", class_ref, active=True)
        row = db.execute(
            """
SELECT id FROM local_enrollments WHERE student_ref=? AND class_ref=? AND
left_at IS NULL
""",
            (student_ref, class_ref),
        ).fetchone()
        if row:
            return False
        db.execute(
            """
INSERT INTO local_enrollments(id, student_ref, class_ref, joined_at)
VALUES (?, ?, ?, ?)
""",
            (uuid4().hex, student_ref, class_ref, utc_now()),
        )
        return True

    def membership(self, student_ref: str, request: MembershipRequest) -> dict:
        with self.write() as db:
            row = fetch(db, "students", student_ref, active=True)
            checked_revision(row, request.expected_revision)
            fetch(db, "classes", request.class_ref, active=request.active)
            if request.active:
                changed = self._enroll(db, student_ref, request.class_ref)
            else:
                changed = (
                    db.execute(
                        """
UPDATE local_enrollments SET left_at=?, revision=revision+1,
sync_status='pending' WHERE student_ref=? AND class_ref=? AND left_at IS
NULL
""",
                        (utc_now(), student_ref, request.class_ref),
                    ).rowcount
                    > 0
                )
            if changed:
                db.execute(
                    """
UPDATE local_students SET revision=revision+1, updated_at=?,
sync_status='pending' WHERE id=?
""",
                    (utc_now(), student_ref),
                )
        return self.student(student_ref)

    @staticmethod
    def ensure_exam(db: sqlite3.Connection, exam: dict) -> None:
        row = db.execute(
            "SELECT assessment_ref FROM local_exams WHERE id=?", (exam["id"],)
        ).fetchone()
        if row["assessment_ref"] is not None:
            return
        assessment_ref = exam.get("assessment_ref")
        definitions = exam.get("active_questions") or objective_definitions(
            exam["template"]
        )
        if assessment_ref:
            assessment = fetch(db, "assessments", assessment_ref, active=True)
            version = db.execute(
                """
SELECT COALESCE(MAX(version_number), 0)+1 FROM local_exams WHERE
assessment_ref=?
""",
                (assessment_ref,),
            ).fetchone()[0]
            old = db.execute(
                """
SELECT template_json, active_questions_json FROM local_exams WHERE assessment_ref=?
ORDER BY version_number DESC LIMIT 1
""",
                (assessment_ref,),
            ).fetchone()
            old_max = sum(q["max_points"] for q in exam_question_definitions(old))
            new_max = sum(q["max_points"] for q in definitions)
            if abs(old_max - new_max) > 1e-9:
                if not exam.get("allow_points_change"):
                    raise StudentConflict(
                        "Maximum points changed; explicitly allow "
                        "the regrading operation"
                    )
                db.execute(
                    """
UPDATE local_assessments SET points_exam_id=?, revision=revision+1,
updated_at=?, sync_status='pending' WHERE id=?
""",
                    (exam["id"], utc_now(), assessment["id"]),
                )
                db.execute(
                    """
UPDATE local_exam_assignments SET max_points=?, revision=revision+1,
sync_status='pending' WHERE assessment_ref=?
""",
                    (new_max, assessment_ref),
                )
        else:
            assessment_ref = uuid4().hex
            version = 1
            subject = exam.get("subject_ref")
            if subject:
                fetch(db, "subjects", subject, active=True)
            db.execute(
                """
INSERT INTO local_assessments(id, title, subject_ref, due_at,
created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)
""",
                (
                    assessment_ref,
                    exam["title"],
                    subject,
                    exam.get("due_at"),
                    exam["created_at"],
                    exam["created_at"],
                ),
            )
        db.execute(
            """
UPDATE local_exams SET assessment_ref=?, version_number=?,
active_questions_json=? WHERE id=?
""",
            (assessment_ref, version, encode(definitions), exam["id"]),
        )

    def assessments(self, limit: int = 20, offset: int = 0) -> dict:
        with self.connection() as db:
            rows = db.execute(
                """
SELECT a.*, (SELECT id FROM local_exams WHERE assessment_ref=a.id ORDER
BY version_number DESC LIMIT 1) latest_exam_id FROM local_assessments a
ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?
""",
                (limit + 1, offset),
            ).fetchall()
        return {
            "items": [dict(r) for r in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None,
        }

    def patch_assessment(self, ref: str, request: AssessmentPatch) -> dict:
        with self.write() as db:
            row = fetch(db, "assessments", ref)
            checked_revision(row, request.expected_revision)
            values = request.model_dump(
                exclude_unset=True, exclude={"expected_revision"}
            )
            if values.get("subject_ref"):
                fetch(db, "subjects", values["subject_ref"], active=True)
            return update(db, "assessments", row, values)

    @staticmethod
    def _assignment(
        db: sqlite3.Connection,
        student_ref: str,
        assessment_ref: str,
        max_points: float,
        assigned_at: str,
        origin: str = "teacher",
    ) -> str:
        row = db.execute(
            """
SELECT id, withdrawn_at, origin FROM local_exam_assignments WHERE student_ref=?
AND assessment_ref=?
""",
            (student_ref, assessment_ref),
        ).fetchone()
        if row:
            if origin == "teacher" and row["origin"] != "teacher":
                db.execute(
                    "UPDATE local_exam_assignments SET origin='teacher', "
                    "revision=revision+1,sync_status='pending' WHERE id=?",
                    (row["id"],),
                )
            elif (
                origin == "capture"
                and row["origin"] == "capture"
                and row["withdrawn_at"]
            ):
                db.execute(
                    "UPDATE local_exam_assignments SET withdrawn_at=NULL, "
                    "withdrawal_reason=NULL,revision=revision+1,"
                    "sync_status='pending' WHERE id=?",
                    (row["id"],),
                )
            return row["id"]
        ref = uuid4().hex
        db.execute(
            """
INSERT INTO local_exam_assignments(id, assessment_ref, student_ref,
assigned_at, max_points, origin) VALUES (?, ?, ?, ?, ?, ?)
""",
            (ref, assessment_ref, student_ref, assigned_at, max_points, origin),
        )
        return ref

    def assign(self, assessment_ref: str, request: AssignmentRequest) -> list[dict]:
        with self.write() as db:
            assessment = fetch(db, "assessments", assessment_ref, active=True)
            checked_revision(assessment, request.expected_revision)
            latest = db.execute(
                """
SELECT * FROM local_exams WHERE assessment_ref=? ORDER BY version_number
DESC LIMIT 1
""",
                (assessment_ref,),
            ).fetchone()
            maximum = sum(q["max_points"] for q in exam_question_definitions(latest))
            targets = {ref: set() for ref in request.student_refs}
            for group in request.class_refs:
                fetch(db, "classes", group, active=True)
                for row in db.execute(
                    """
SELECT e.student_ref FROM local_enrollments e JOIN local_students s ON
s.id=e.student_ref WHERE class_ref=? AND left_at IS NULL AND
s.archived=0
""",
                    (group,),
                ):
                    targets.setdefault(row[0], set()).add(group)
            result = []
            for ref, groups in targets.items():
                fetch(db, "students", ref, active=True)
                assignment = self._assignment(
                    db, ref, assessment_ref, maximum, utc_now()
                )
                for group in groups:
                    db.execute(
                        """
INSERT OR IGNORE INTO local_exam_assignment_classes VALUES (?, ?)
""",
                        (assignment, group),
                    )
                result.append(fetch(db, "assignments", assignment))
        return result

    def assignments(self, assessment_ref: str) -> list[dict]:
        with self.connection() as db:
            fetch(db, "assessments", assessment_ref)
            return [
                dict(r)
                for r in db.execute(
                    """
SELECT * FROM local_exam_assignments WHERE assessment_ref=? ORDER BY
assigned_at, id
""",
                    (assessment_ref,),
                )
            ]

    def withdraw(self, ref: str, request: WithdrawRequest) -> dict:
        with self.write() as db:
            row = fetch(db, "assignments", ref)
            checked_revision(row, request.expected_revision)
            return update(
                db,
                "assignments",
                row,
                {
                    "withdrawn_at": utc_now() if request.withdrawn else None,
                    "withdrawal_reason": request.reason,
                },
            )

    def resolve_identity(self, qr: dict, manual: str | None) -> dict:
        with self.connection() as db:
            selected = fetch(db, "students", manual, active=True) if manual else None
            candidate = None
            ref = qr.get("student_ref")
            if ref:
                candidate = db.execute(
                    "SELECT * FROM local_students WHERE id=?", (ref,)
                ).fetchone()
            if candidate is not None and not candidate["archived"]:
                if selected and selected["id"] != candidate["id"]:
                    return {
                        **qr,
                        "status": "conflict",
                        "qr_student_ref": ref,
                        "student_ref": None,
                        "manual_student_ref": manual,
                    }
                return {
                    **qr,
                    "status": "linked",
                    "student_ref": candidate["id"],
                    "method": "qr",
                }
            if candidate is not None and candidate["archived"]:
                return {
                    **qr,
                    "status": "archived",
                    "qr_student_ref": ref,
                    "student_ref": None,
                    "manual_student_ref": manual,
                }
            if selected and qr["status"] != "multiple":
                return {
                    **qr,
                    "status": "linked",
                    "student_ref": manual,
                    "method": "manual",
                }
            return {
                **qr,
                "status": "archived"
                if candidate
                else "unknown"
                if ref
                else qr["status"],
                "qr_student_ref": ref,
                "student_ref": None,
            }

    @staticmethod
    def _link(
        db: sqlite3.Connection,
        submission_ref: str,
        student_ref: str,
        reason: str,
        method: str,
    ) -> None:
        submission = fetch(db, "submissions", submission_ref)
        fetch(db, "students", student_ref, active=True)
        exam = db.execute(
            """
SELECT e.assessment_ref, latest.template_json, latest.active_questions_json
FROM local_exams e
JOIN local_exams latest ON latest.id=(SELECT id FROM local_exams
WHERE assessment_ref=e.assessment_ref ORDER BY version_number DESC LIMIT 1)
WHERE e.id=?
""",
            (submission["exam_id"],),
        ).fetchone()
        maximum = sum(q["max_points"] for q in exam_question_definitions(exam))
        assignment = StudentStore._assignment(
            db,
            student_ref,
            exam["assessment_ref"],
            maximum,
            submission["created_at"],
            origin="capture",
        )
        if submission["student_ref"] == student_ref:
            return
        db.execute(
            """
INSERT INTO local_student_link_events(id, submission_ref,
previous_student_ref, student_ref, method, reason, created_at) VALUES
(?, ?, ?, ?, ?, ?, ?)
""",
            (
                uuid4().hex,
                submission_ref,
                submission["student_ref"],
                student_ref,
                method,
                reason,
                utc_now(),
            ),
        )
        db.execute(
            """
UPDATE local_submissions SET student_ref=?, assignment_ref=?,
identity_status='linked', revision=revision+1, sync_status='pending'
WHERE id=?
""",
            (student_ref, assignment, submission_ref),
        )
        if submission["assignment_ref"] and submission["assignment_ref"] != assignment:
            # A mistaken identity must not turn into a fabricated absence for
            # the previous student. Keep an audit trail; explicit teacher
            # assignments still remain due after an identity correction.
            db.execute(
                "UPDATE local_exam_assignments SET withdrawn_at=?, "
                "withdrawal_reason='Identity corrected; no remaining attempt', "
                "revision=revision+1,sync_status='pending' "
                "WHERE id=? AND origin='capture' AND withdrawn_at IS NULL "
                "AND NOT EXISTS(SELECT 1 FROM local_submissions "
                "WHERE assignment_ref=local_exam_assignments.id)",
                (utc_now(), submission["assignment_ref"]),
            )

    def link_student(self, submission_ref: str, request: LinkStudentRequest) -> dict:
        with self.write() as db:
            row = fetch(db, "submissions", submission_ref)
            checked_revision(row, request.expected_revision)
            self._link(
                db, submission_ref, request.student_ref, request.reason, "teacher"
            )
        return self.submission_state(submission_ref)

    def record_student_state(
        self, db: sqlite3.Connection, report: dict, exam: dict
    ) -> None:
        initial_revision(db, report, exam)
        identity = report.get("identity") or {
            "status": "unassigned",
            "student_ref": None,
        }
        db.execute(
            "UPDATE local_submissions SET identity_status=? WHERE id=?",
            (identity["status"], report["capture_id"]),
        )
        if identity.get("student_ref"):
            fetch(db, "students", identity["student_ref"], active=True)
            self._link(
                db,
                report["capture_id"],
                identity["student_ref"],
                "Capture identity confirmed",
                identity.get("method", "manual"),
            )

    def submission_state(self, ref: str) -> dict:
        with self.connection() as db:
            row = fetch(db, "submissions", ref)
            row.pop("report_json")
            revisions = []
            for r in db.execute(
                """
SELECT * FROM local_grading_revisions WHERE submission_ref=? ORDER BY
revision_number
""",
                (ref,),
            ):
                r = dict(r)
                r["answers"] = json.loads(r.pop("answers_json"))
                r["feedback"] = json.loads(r.pop("feedback_json"))
                revisions.append(r)
            row["grading_revisions"] = revisions
            row["identity_events"] = [
                dict(r)
                for r in db.execute(
                    """
SELECT * FROM local_student_link_events WHERE submission_ref=? ORDER BY
created_at, id
""",
                    (ref,),
                )
            ]
        return row

    def review(self, submission_ref: str, request: ReviewRequest) -> dict:
        with self.write() as db:
            submission = fetch(db, "submissions", submission_ref)
            checked_revision(submission, request.expected_revision)
            exam = db.execute(
                "SELECT * FROM local_exams WHERE id=?",
                (request.exam_id or submission["exam_id"],),
            ).fetchone()
            original = db.execute(
                "SELECT assessment_ref FROM local_exams WHERE id=?",
                (submission["exam_id"],),
            ).fetchone()
            if exam is None or exam["assessment_ref"] != original["assessment_ref"]:
                raise StudentError(
                    "Review exam version must belong to the same logical assessment"
                )
            questions = exam_question_definitions(exam)
            ids = {q["id"] for q in questions}
            if set(request.scores) != ids or not set(request.feedback) <= ids:
                raise StudentError(
                    "Supply scores for exactly all active questions; "
                    "feedback IDs must be valid"
                )
            answers = []
            for q in questions:
                score = request.scores[q["id"]]
                if not 0 <= score <= q["max_points"]:
                    raise StudentError(f"Score outside bounds for {q['id']}")
                answers.append(
                    {
                        "question_id": q["id"],
                        "awarded_points": score,
                        "max_points": q["max_points"],
                        "kind": q["kind"],
                        "feedback": request.feedback.get(q["id"], ""),
                    }
                )
            number = db.execute(
                """
SELECT COALESCE(MAX(revision_number), 0)+1 FROM local_grading_revisions
WHERE submission_ref=?
""",
                (submission_ref,),
            ).fetchone()[0]
            ref = uuid4().hex
            now = utc_now()
            db.execute(
                """
INSERT INTO local_grading_revisions(id, submission_ref, exam_id,
revision_number, earned_points, max_points, answers_json, feedback_json,
source, reason, reviewer, created_at, finalized_at) VALUES (?, ?, ?, ?,
?, ?, ?, ?, ?, ?, ?, ?, ?)
""",
                (
                    ref,
                    submission_ref,
                    exam["id"],
                    number,
                    sum(request.scores.values()),
                    sum(q["max_points"] for q in questions),
                    encode(answers),
                    encode(request.feedback),
                    "teacher",
                    request.reason,
                    request.reviewer,
                    now,
                    now if request.finalize else None,
                ),
            )
            db.execute(
                """
UPDATE local_submissions SET active_grading_revision_ref=?,
grading_status=?, revision=revision+1, sync_status='pending' WHERE id=?
""",
                (ref, "final" if request.finalize else "needs_review", submission_ref),
            )
        return self.submission_state(submission_ref)
