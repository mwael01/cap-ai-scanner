"""One latest final attempt per logical exam, with explicit missing/pending state."""

import json
import sqlite3

from edge_node.student_models import StudentError, timestamp, utc_now
from edge_node.student_store import fetch


class ProgressStore:
    @staticmethod
    def _outcome(db: sqlite3.Connection, assignment: dict, now: str) -> dict:
        # Revisions belong to attempts. Correcting an old attempt never makes its
        # capture date newer, and key revisions never add another denominator.
        final = db.execute(
            "SELECT s.created_at AS captured_at,r.* FROM local_submissions s "
            """
JOIN local_grading_revisions r ON r.id=s.active_grading_revision_ref
"""
            """
WHERE s.student_ref=? AND s.assignment_ref=? AND r.finalized_at IS NOT
NULL
"""
            """
AND (? IS NULL OR
(SELECT version_number FROM local_exams WHERE id=r.exam_id) >=
(SELECT version_number FROM local_exams WHERE id=?))
ORDER BY s.created_at DESC, s.id DESC
LIMIT 1
""",
            (
                assignment["student_ref"],
                assignment["id"],
                assignment["points_exam_id"],
                assignment["points_exam_id"],
            ),
        ).fetchone()
        pending = db.execute(
            """
SELECT COUNT(*) FROM local_submissions s JOIN local_grading_revisions r
ON r.id=s.active_grading_revision_ref WHERE student_ref=? AND
assignment_ref=? AND (grading_status!='final' OR (? IS NOT NULL AND
(SELECT version_number FROM local_exams WHERE id=r.exam_id) <
(SELECT version_number FROM local_exams WHERE id=?)))
AND (? IS NULL OR (s.created_at,s.id) > (?,?))
""",
            (
                assignment["student_ref"],
                assignment["id"],
                assignment["points_exam_id"],
                assignment["points_exam_id"],
                final["captured_at"] if final else None,
                final["captured_at"] if final else None,
                final["submission_ref"] if final else None,
            ),
        ).fetchone()[0]
        any_submission = db.execute(
            """
SELECT COUNT(*) FROM local_submissions WHERE student_ref=? AND
assignment_ref=?
""",
            (assignment["student_ref"], assignment["id"]),
        ).fetchone()[0]
        collecting = db.execute(
            "SELECT COUNT(*) FROM local_paper_attempts WHERE assignment_ref=? "
            "AND submission_ref IS NULL AND (? IS NULL OR captured_at>=?)",
            (
                assignment["id"],
                final["captured_at"] if final else None,
                final["captured_at"] if final else None,
            ),
        ).fetchone()[0]
        any_submission += collecting
        pending += collecting
        unassigned = db.execute(
            """
SELECT COUNT(*) FROM local_submissions s JOIN local_exams e ON
e.id=s.exam_id WHERE e.assessment_ref=? AND s.student_ref IS NULL
""",
            (assignment["assessment_ref"],),
        ).fetchone()[0]
        expired = bool(
            assignment["closed_at"]
            or assignment["due_at"]
            and assignment["due_at"] <= now
        )
        state = (
            "withdrawn"
            if assignment["withdrawn_at"]
            else "graded"
            if final
            else "pending"
            if any_submission
            else "missing"
            if expired
            else "open"
        )
        score = (
            final["earned_points"]
            if state == "graded"
            else 0
            if state == "missing"
            else None
        )
        maximum = final["max_points"] if state == "graded" else assignment["max_points"]
        return {
            "assignment_id": assignment["id"],
            "assessment_ref": assignment["assessment_ref"],
            "title": assignment["title"],
            "subject_ref": assignment["subject_ref"],
            "state": state,
            "earned_points": score,
            "max_points": maximum,
            "percentage": round(100 * score / maximum, 2)
            if score is not None
            else None,
            "pending_attempts": pending,
            "unassigned_count": unassigned,
            "submission_id": final["submission_ref"] if state == "graded" else None,
            "captured_at": final["captured_at"] if state == "graded" else None,
            "_final": dict(final) if final and state == "graded" else None,
        }

    @staticmethod
    def _assignments_query() -> str:
        return """
SELECT a.*, x.title, x.subject_ref, x.due_at, x.closed_at,
x.points_exam_id, x.created_at assessment_created_at FROM
local_exam_assignments a JOIN local_assessments x ON
x.id=a.assessment_ref
"""

    def progress(
        self,
        student_ref: str,
        subject_ref: str | None = None,
        class_ref: str | None = None,
        from_time: str | None = None,
        to_time: str | None = None,
    ) -> dict:
        try:
            from_time = timestamp(from_time)
            to_time = timestamp(to_time)
        except ValueError as exc:
            raise StudentError(str(exc)) from exc
        if from_time and to_time and from_time > to_time:
            raise StudentError("from_time must not be later than to_time")
        with self.connection() as db:
            student = fetch(db, "students", student_ref)
            sql = self._assignments_query() + " WHERE a.student_ref=?"
            args = [student_ref]
            if subject_ref:
                sql += " AND x.subject_ref=?"
                args.append(subject_ref)
            if class_ref:
                sql += """
 AND EXISTS(SELECT 1 FROM local_exam_assignment_classes c WHERE
c.assignment_ref=a.id AND c.class_ref=?)
"""
                args.append(class_ref)
            if from_time:
                sql += " AND COALESCE(x.due_at,x.created_at)>=?"
                args.append(from_time)
            if to_time:
                sql += " AND COALESCE(x.due_at,x.created_at)<=?"
                args.append(to_time)
            assignments = db.execute(
                sql + " ORDER BY COALESCE(x.due_at,x.created_at),a.id", args
            ).fetchall()
            now = utc_now()
            items = [self._outcome(db, dict(a), now) for a in assignments]
            topics = {}
            for item in items:
                final = item.pop("_final")
                if final:
                    questions = json.loads(
                        db.execute(
                            "SELECT active_questions_json FROM local_exams WHERE id=?",
                            (final["exam_id"],),
                        ).fetchone()[0]
                    )
                    labels = {q["id"]: q.get("topics", []) for q in questions}
                    for answer in json.loads(final["answers_json"]):
                        for label in labels.get(answer["question_id"], []):
                            key = (item["subject_ref"], label)
                            entry = topics.setdefault(
                                key,
                                {
                                    "subject_ref": key[0],
                                    "topic": label,
                                    "earned_points": 0,
                                    "max_points": 0,
                                },
                            )
                            entry["earned_points"] += answer["awarded_points"]
                            entry["max_points"] += answer["max_points"]
                # Compare only the same assigned logical exam/cohort. Class
                # membership is the assignment snapshot, not today's enrollment.
                cohort_sql = self._assignments_query() + " WHERE a.assessment_ref=?"
                cohort_args = [item["assessment_ref"]]
                if class_ref:
                    cohort_sql += """
 AND EXISTS(SELECT 1 FROM local_exam_assignment_classes c WHERE
c.assignment_ref=a.id AND c.class_ref=?)
"""
                    cohort_args.append(class_ref)
                cohort = [
                    self._outcome(db, dict(a), now)
                    for a in db.execute(cohort_sql, cohort_args)
                ]
                scored = [
                    a["percentage"]
                    for a in cohort
                    if a["state"] in ("graded", "missing")
                ]
                item["class_comparison"] = {
                    "mean_percentage": round(sum(scored) / len(scored), 2)
                    if scored
                    else None,
                    "counted_students": len(scored),
                    "assigned_students": sum(a["state"] != "withdrawn" for a in cohort),
                }
            selected = {a["assessment_ref"] for a in assignments}
            # Use the same filtered assignment query as the score totals.
            history = (
                db.execute(
                    "SELECT s.sequence,s.id,s.exam_id,s.created_at,s.grading_status,"
                    "s.identity_status,e.assessment_ref FROM local_submissions s "
                    "JOIN local_exams e ON e.id=s.exam_id "
                    "WHERE s.student_ref=? AND e.assessment_ref IN ("
                    "SELECT assessment_ref FROM (" + sql + ")) "
                    "ORDER BY s.sequence DESC LIMIT 100",
                    [student_ref] + args,
                ).fetchall()
                if selected
                else []
            )

        counts = {
            state: sum(i["state"] == state for i in items)
            for state in ("graded", "missing", "pending", "open", "withdrawn")
        }
        earned = sum(
            i["earned_points"] for i in items if i["state"] in ("graded", "missing")
        )
        maximum = sum(
            i["max_points"] for i in items if i["state"] in ("graded", "missing")
        )
        assigned = len(items) - counts["withdrawn"]
        return {
            "student": student,
            "as_of": now,
            "data_scope": "local_records",
            "cloud_sync": "not_implemented",
            "average_percentage": round(100 * earned / maximum, 2) if maximum else None,
            "earned_points": earned,
            "possible_points": maximum,
            "counts": counts,
            "completion_percentage": round(100 * counts["graded"] / assigned, 2)
            if assigned
            else None,
            "provisional": any(
                i["pending_attempts"] or i["unassigned_count"]
                for i in items
                if i["state"] != "withdrawn"
            ),
            "exams": items,
            "topics": [
                {
                    **v,
                    "percentage": round(100 * v["earned_points"] / v["max_points"], 2),
                }
                for v in topics.values()
            ],
            "attempts": [dict(r) for r in history],
            "history_next_before": history[-1]["sequence"]
            if len(history) == 100
            else None,
        }
