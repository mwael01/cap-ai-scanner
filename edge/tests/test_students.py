"""Student identities, atomic imports, migration and progress policy acceptance."""

import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import cv2
from fastapi.testclient import TestClient
from pydantic import ValidationError

from edge_node.api import create_app
from edge_node.camera import CapturedImage
from edge_node.config import Settings
from edge_node.grading import grade_sheet
from edge_node.layout import CreateExamRequest, Template, load_template, resolve_key
from edge_node.local_store import SCHEMA, LocalStore, StorageError
from edge_node.quality import inspect_quality
from edge_node.sheets import camera_frame, render_sheet
from edge_node.student_identity import PREFIX, read_identity
from edge_node.student_models import (
    AssignmentRequest,
    GroupCreate,
    ImportCommitRequest,
    ImportPreviewRequest,
    LinkStudentRequest,
    MembershipRequest,
    ReviewRequest,
    StudentConflict,
    StudentCreate,
    StudentError,
    StudentPatch,
    WithdrawRequest,
)


class StudentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "scanner_local.db"
        self.store = LocalStore(self.path, min_free_mb=0)
        self.template = load_template("a4-student-v1")
        self.key = resolve_key(self.template, None)

    def student(self, code="0012", name="Demo Student", **extra) -> dict:
        return self.store.create_student(
            StudentCreate(student_code=code, name=name, **extra)
        )

    def exam(self, maximum=10, **extra) -> dict:
        template = self.template.model_copy(deep=True)
        for q in template.questions:
            q.points = maximum / len(template.questions)
        return self.store.create_exam(
            template,
            self.key,
            "Science",
            CreateExamRequest(
                title="Science", template_id=template.id, answer_key=self.key, **extra
            ),
        )

    def assignment(self, exam, student, **extra) -> dict:
        return self.store.assign(
            exam["assessment_ref"],
            AssignmentRequest(
                expected_revision=1, student_refs=[student["id"]], **extra
            ),
        )[0]

    def save(self, exam, student=None, score=10, date="2026-10-01", review=False):
        report = {
            "capture_id": uuid4().hex,
            "captured_at": date + "T12:00:00+00:00",
            "camera_mode": "mock",
            "demo_sample": "synthetic-student-test",
            "exam_id": exam["id"],
            "student_id": "legacy-code",
            "identity": {"status": "linked", "student_ref": student["id"]}
            if student
            else {"status": "missing", "student_ref": None},
            "grading": {
                "objective_score": score,
                "objective_max_score": sum(
                    q["points"] for q in exam["template"]["questions"]
                ),
                "needs_review": review,
                "answers": [
                    {
                        "question_id": q["id"],
                        "status": "correct",
                        "awarded_points": score / 10,
                        "max_points": q["points"],
                    }
                    for q in exam["template"]["questions"]
                ],
            },
        }
        self.store.save(report, {"raw": b"immutable-original"}, exam)
        return report

    def review(self, report, score, **extra):
        state = self.store.submission_state(report["capture_id"])
        return self.store.review(
            report["capture_id"],
            ReviewRequest(
                expected_revision=state["revision"],
                scores={f"q{i}": score / 10 for i in range(1, 11)},
                reason="Teacher verified the sheet",
                **extra,
            ),
        )

    def test_profile_ids_unicode_edits_archive_and_stale_write(self):
        student = self.student(name="نور أحمد", email="teacher@example.org")
        other = self.student("0013", "نور أحمد", email="teacher@example.org")
        self.assertNotEqual(student["id"], other["id"])
        changed = self.store.patch_student(
            student["id"],
            StudentPatch(
                expected_revision=1,
                student_code="00012",
                email=None,
                archived=True,
            ),
        )
        self.assertEqual(changed["student_code"], "00012")
        self.assertIsNone(changed["email"])
        self.assertEqual(len(self.store.students(archived=True)["items"]), 1)
        with self.assertRaises(StudentConflict):
            self.store.patch_student(
                student["id"], StudentPatch(expected_revision=1, name="Stale")
            )
        with self.assertRaises(StudentConflict):
            self.student("0013")
        for values in ({"student_code": " "}, {"email": "bad"}, {"name": ""}):
            with self.assertRaises(ValidationError):
                StudentCreate.model_validate(
                    {"student_code": "001", "name": "Name", **values}
                )

    def test_csv_preview_preserves_email_leading_zero_additive_groups_idempotency(self):
        student = self.student(email="keep@example.org")
        group = self.store.create_group("classes", GroupCreate(code="A", name="12 A"))
        preview = self.store.import_preview(
            ImportPreviewRequest(
                csv_text=(
                    '\ufeffstudent_id,name,email\r\n0012,"New, Name",\r\n0013,نور,\r\n'
                ),
                class_refs=[group["id"]],
            )
        )
        self.assertTrue(preview["valid"])
        self.assertEqual(len(self.store.students()["items"]), 1)
        request = ImportCommitRequest(preview_id=preview["preview_id"])
        result = self.store.import_commit(request)
        self.assertEqual(self.store.import_commit(request), result)
        changed = self.store.student(student["id"])
        self.assertEqual(changed["email"], "keep@example.org")
        self.assertEqual(changed["name"], "New, Name")
        self.assertEqual(len(changed["memberships"]), 1)
        repeated = self.store.import_preview(
            ImportPreviewRequest(
                csv_text='student_id,name,email\n0012,"New, Name",\n0013,نور,\n',
                class_refs=[group["id"]],
            )
        )
        self.store.import_commit(ImportCommitRequest(preview_id=repeated["preview_id"]))
        self.assertEqual(
            self.store.student(student["id"])["revision"], changed["revision"]
        )
        self.assertEqual(len(self.store.students()["items"]), 2)

    def test_csv_invalid_and_stale_batches_are_atomic(self):
        student = self.student()
        for text in (
            "student_id,name\n0012,One\n0012,Two\n",
            "student_id,name,email\n0014,Good,\n0015,Bad,no-email\n",
            "student_id,name\n,Missing ID\n",
            "student_id,name\n0014,Good,extra\n",
        ):
            preview = self.store.import_preview(ImportPreviewRequest(csv_text=text))
            self.assertFalse(preview["valid"])
            self.assertIsNone(preview["preview_id"])
            self.assertEqual(len(self.store.students()["items"]), 1)
        preview = self.store.import_preview(
            ImportPreviewRequest(csv_text="student_id,name\n0012,Changed\n0014,New\n")
        )
        self.store.patch_student(
            student["id"], StudentPatch(expected_revision=1, name="Concurrent")
        )
        with self.assertRaises(StudentConflict):
            self.store.import_commit(
                ImportCommitRequest(preview_id=preview["preview_id"])
            )
        self.assertEqual(len(self.store.students()["items"]), 1)

    def test_legacy_link_requires_explicit_confirmation(self):
        exam = self.exam()
        report = self.save(exam)
        preview = self.store.import_preview(
            ImportPreviewRequest(csv_text="student_id,name\nlegacy-code,Demo\n")
        )
        self.store.import_commit(ImportCommitRequest(preview_id=preview["preview_id"]))
        self.assertIsNone(
            self.store.submission_state(report["capture_id"])["student_ref"]
        )
        preview = self.store.import_preview(
            ImportPreviewRequest(csv_text="student_id,name\nlegacy-code,Demo\n")
        )
        self.store.import_commit(
            ImportCommitRequest(
                preview_id=preview["preview_id"],
                link_submission_ids=[report["capture_id"]],
            )
        )
        state = self.store.submission_state(report["capture_id"])
        self.assertIsNotNone(state["student_ref"])
        self.assertEqual(len(state["identity_events"]), 1)
        self.assertEqual(self.store.get_submission(report["capture_id"]), report)
        self.assertEqual(
            self.store.image(report["capture_id"], "raw"), b"immutable-original"
        )

    def test_group_snapshot_deduplicates_and_transfer_does_not_create_absences(self):
        a = self.student()
        groups = [
            self.store.create_group("classes", GroupCreate(code=x, name=x))
            for x in ("A", "B")
        ]
        for group in groups:
            current = self.store.student(a["id"])
            self.store.membership(
                a["id"],
                MembershipRequest(
                    expected_revision=current["revision"], class_ref=group["id"]
                ),
            )
        exam = self.exam()
        assigned = self.store.assign(
            exam["assessment_ref"],
            AssignmentRequest(
                expected_revision=1, class_refs=[g["id"] for g in groups]
            ),
        )
        self.assertEqual(len(assigned), 1)
        b = self.student("0013")
        self.store.membership(
            b["id"], MembershipRequest(expected_revision=1, class_ref=groups[0]["id"])
        )
        self.assertEqual(self.store.progress(b["id"])["exams"], [])
        current = self.store.student(a["id"])
        self.store.membership(
            a["id"],
            MembershipRequest(
                expected_revision=current["revision"],
                class_ref=groups[0]["id"],
                active=False,
            ),
        )
        self.assertEqual(
            len(self.store.progress(a["id"], class_ref=groups[0]["id"])["exams"]), 1
        )
        self.assertEqual(len(self.store.student(a["id"])["memberships"]), 2)

    def test_weighted_missing_pending_open_withdrawn_and_filters(self):
        student = self.student()
        subject = self.store.create_group(
            "subjects", GroupCreate(code="BIO", name="Biology")
        )
        first = self.exam(
            100, subject_ref=subject["id"], question_topics={"q1": ["Energy"]}
        )
        second = self.exam(20)
        missing = self.exam(10, due_at="2020-01-01T00:00:00+00:00")
        for exam, score in ((first, 80), (second, 10)):
            self.save(exam, student, score)
        self.assignment(missing, student)
        opened = self.exam()
        self.assignment(opened, student)
        pending = self.exam()
        self.save(pending, student, 7, review=True)
        withdrawn = self.assignment(self.exam(), student)
        self.store.withdraw(
            withdrawn["id"], WithdrawRequest(expected_revision=1, reason="Exempt")
        )
        progress = self.store.progress(student["id"])
        self.assertEqual(progress["average_percentage"], 69.23)
        self.assertEqual(progress["possible_points"], 130)
        self.assertEqual(
            progress["counts"],
            {"graded": 2, "missing": 1, "open": 1, "pending": 1, "withdrawn": 1},
        )
        self.assertTrue(progress["provisional"])
        filtered = self.store.progress(student["id"], subject_ref=subject["id"])
        self.assertEqual(filtered["average_percentage"], 80)
        self.assertEqual(len(filtered["attempts"]), 1)
        self.assertEqual(filtered["topics"][0]["percentage"], 80)
        self.assertEqual(
            filtered["exams"][0]["class_comparison"]["mean_percentage"], 80
        )
        with self.assertRaises(StudentError):
            self.store.progress(student["id"], from_time="2026-01-01")

    def test_retakes_reviews_and_originals_are_distinct(self):
        student = self.student()
        exam = self.exam()
        older = self.save(exam, student, 2, date="2026-01-01")
        latest = self.save(exam, student, 8, date="2026-02-01")
        self.review(older, 10)
        self.assertEqual(self.store.progress(student["id"])["average_percentage"], 80)
        state = self.review(latest, 9)
        self.assertEqual(len(state["grading_revisions"]), 2)
        self.assertEqual(self.store.progress(student["id"])["average_percentage"], 90)
        self.assertEqual(self.store.get_submission(latest["capture_id"]), latest)
        self.save(exam, student, 5, date="2026-03-01", review=True)
        self.assertEqual(self.store.progress(student["id"])["average_percentage"], 90)
        with self.assertRaises(StudentError):
            self.review(latest, 20)
        with self.assertRaises(ValidationError):
            ReviewRequest(
                expected_revision=1, scores={"q1": float("nan")}, reason="Reason"
            )

    def test_mixed_exams_and_changed_points_wait_for_final_revision(self):
        student = self.student()
        mixed = self.exam(written_questions=[{"id": "q11", "max_points": 5}])
        report = self.save(mixed, student)
        progress = self.store.progress(student["id"])
        self.assertIsNone(progress["average_percentage"])
        self.assertEqual(progress["counts"]["pending"], 1)
        state = self.store.submission_state(report["capture_id"])
        self.store.review(
            report["capture_id"],
            ReviewRequest(
                expected_revision=state["revision"],
                scores={**{f"q{i}": 1 for i in range(1, 11)}, "q11": 3},
                reason="Manual written grading",
            ),
        )
        self.assertEqual(
            self.store.progress(student["id"])["average_percentage"], 86.67
        )
        original = self.exam()
        old = self.save(original, student, 8)
        with self.assertRaises(StudentConflict):
            self.exam(20, assessment_ref=original["assessment_ref"])
        changed = self.exam(
            20, assessment_ref=original["assessment_ref"], allow_points_change=True
        )
        self.assertEqual(self.store.progress(student["id"])["counts"]["pending"], 1)
        self.review(old, 18, exam_id=changed["id"])
        self.assertEqual(self.store.progress(student["id"])["counts"]["pending"], 0)
        self.assertEqual(len(self.store.progress(student["id"])["exams"]), 2)
        later = self.exam(20, assessment_ref=original["assessment_ref"])
        self.save(later, student, 16, date="2026-10-02")
        progress = self.store.progress(student["id"])
        result = next(
            x
            for x in progress["exams"]
            if x["assessment_ref"] == original["assessment_ref"]
        )
        self.assertEqual(result["earned_points"], 16)
        self.assertEqual(result["pending_attempts"], 0)

    def test_identity_correction_does_not_invent_missing_assignment(self):
        first, second = self.student(), self.student("0020")
        exam = self.exam(due_at="2020-01-01T00:00:00Z")
        report = self.save(exam, first)
        state = self.store.submission_state(report["capture_id"])
        self.store.link_student(
            report["capture_id"],
            LinkStudentRequest(
                expected_revision=state["revision"],
                student_ref=second["id"],
                reason="Wrong selected student",
            ),
        )
        self.assertIsNone(self.store.progress(first["id"])["average_percentage"])
        self.assertEqual(self.store.progress(first["id"])["counts"]["withdrawn"], 1)
        self.assertEqual(self.store.progress(second["id"])["average_percentage"], 100)

    def test_qr_resolution_unknown_conflict_archive_and_legacy(self):
        student = self.student()
        other = self.student("0013")
        for code, status in ((student["id"], "linked"), (uuid4().hex, "unknown")):
            pixels = render_sheet(self.template, student={"id": code})
            qr = read_identity(pixels, self.template)
            self.assertEqual(qr["student_ref"], code)
            self.assertEqual(self.store.resolve_identity(qr, None)["status"], status)
        qr = {"status": "candidate", "student_ref": student["id"]}
        self.assertEqual(
            self.store.resolve_identity(qr, other["id"])["status"], "conflict"
        )
        self.assertEqual(
            self.store.resolve_identity({"status": "missing"}, other["id"])["status"],
            "linked",
        )
        self.assertIsNone(
            self.store.resolve_identity({"status": "multiple"}, other["id"])[
                "student_ref"
            ]
        )
        self.store.patch_student(
            student["id"], StudentPatch(expected_revision=1, archived=True)
        )
        self.assertEqual(self.store.resolve_identity(qr, None)["status"], "archived")
        self.assertEqual(
            self.store.resolve_identity(qr, other["id"])["status"], "archived"
        )
        self.assertEqual(
            read_identity(render_sheet(load_template("a4-v1")), load_template("a4-v1"))[
                "status"
            ],
            "missing",
        )
        pixels = render_sheet(self.template)
        bad = cv2.QRCodeEncoder_create().encode(PREFIX + "INVALID")
        pixels[self.template.qr_zone.slices()] = cv2.resize(
            bad, (204, 204), interpolation=cv2.INTER_NEAREST
        )
        self.assertEqual(read_identity(pixels, self.template)["status"], "malformed")

    def test_schema_migration_preserves_bytes_backup_and_rolls_back_failure(self):
        exam = self.exam()
        report = self.save(exam)
        # Build a real v1 database, copying only v1 columns, including JPEGs.
        legacy = self.root / "legacy.db"
        with (
            closing(sqlite3.connect(legacy)) as target,
            target,
            self.store.connection() as source,
        ):
            target.executescript(SCHEMA + "PRAGMA user_version=1;")
            for table in (
                "local_exams",
                "local_submissions",
                "local_question_results",
                "local_images",
            ):
                columns = [r[1] for r in target.execute(f"PRAGMA table_info({table})")]
                names = ",".join(columns)
                for row in source.execute(f"SELECT {names} FROM {table}"):
                    target.execute(
                        f"INSERT INTO {table} ({names}) "
                        f"VALUES ({','.join('?' for _ in columns)})",
                        tuple(row),
                    )
        migrated = LocalStore(legacy, min_free_mb=0)
        migrated.initialize()
        self.assertEqual(migrated.get_submission(report["capture_id"]), report)
        self.assertEqual(
            migrated.image(report["capture_id"], "raw"), b"immutable-original"
        )
        backup = Path(migrated.status()["migration_backup"])
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        failing = self.root / "failing.db"
        failing.write_bytes(backup.read_bytes())
        with patch(
            "edge_node.student_schema.initial_revision",
            side_effect=sqlite3.OperationalError("injected migration failure"),
        ):
            with self.assertRaises(StorageError):
                LocalStore(failing, min_free_mb=0).initialize()
        with closing(sqlite3.connect(failing)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertIsNone(
                db.execute(
                    "SELECT name FROM sqlite_master WHERE name='local_students'"
                ).fetchone()
            )
        recovered = LocalStore(failing, min_free_mb=0)
        self.assertEqual(recovered.get_submission(report["capture_id"]), report)

    def test_http_offline_qr_capture_print_and_reopen(self):
        settings = Settings(
            _env_file=None,
            mock_camera=True,
            local_db_path=self.path,
            local_min_free_mb=0,
        )
        with TestClient(create_app(settings)) as client:
            student = client.post(
                "/students/local", json={"student_code": "0012", "name": "نور <Demo>"}
            ).json()
            marks = {q: [a] for q, a in self.key.items()}
            for skewed in (False, True):
                image = camera_frame(
                    render_sheet(self.template, marks, student), skewed=skewed
                )
                captured = CapturedImage(
                    cv2.imencode(".jpg", image)[1].tobytes(),
                    2592,
                    1944,
                    0,
                    False,
                    "mock",
                    "demo-perfect",
                )
                with patch(
                    "edge_node.camera.MockCamera.capture", return_value=captured
                ):
                    response = client.post(
                        "/grade", json={"template_id": "a4-student-v1"}
                    )
                self.assertEqual(response.status_code, 200, response.text[:500])
                data = response.json()
                self.assertEqual(data["student_ref"], student["id"])
                self.assertEqual(data["grading"]["objective_score"], 10)
                self.assertIn("qr_ms", data["grading"])
            page = client.get(f"/students/local/{student['id']}/sheet")
            self.assertEqual(page.status_code, 200)
            self.assertIn("نور &lt;Demo&gt;", page.text)
            self.assertNotIn("https://", page.text)
            self.assertEqual(
                client.get(
                    f"/students/local/{student['id']}/progress?from_time=bad"
                ).status_code,
                422,
            )
        with patch(
            "socket.socket.connect",
            side_effect=AssertionError("Offline test must not connect"),
        ):
            reopened = LocalStore(self.path, min_free_mb=0)
            self.assertEqual(
                reopened.progress(student["id"])["average_percentage"], 100
            )
            self.assertEqual(len(reopened.progress(student["id"])["attempts"]), 2)

    def test_template_qr_does_not_intersect_answers_or_markers(self):
        values = self.template.model_dump()
        values["qr_zone"] = values["markers"]["1"]
        with self.assertRaises(ValidationError):
            Template.model_validate(values)

    def test_exam_model_normalizes_topic_labels(self):
        request = CreateExamRequest(
            title="Science",
            template_id="a4-student-v1",
            answer_key=self.key,
            question_topics={"q1": [" Energy ", "Energy"]},
        )
        self.assertEqual(request.question_topics["q1"], ["Energy"])

    def test_qr_payload_sweep_survives_jpeg_projective_resampling(self):
        settings = Settings(_env_file=None, mock_camera=True)
        for index in range(18):
            ref = hashlib.sha256(f"qr-sweep-{index}".encode()).hexdigest()[:32]
            if index == 16:
                ref = "0d92ba0a990c2af6039478805b011aa3"
            if index == 17:
                ref = "2165a1a80bd04f829882d918ffaf4a77"
            image = camera_frame(
                render_sheet(self.template, student={"id": ref}), skewed=bool(index % 2)
            )
            jpeg = cv2.imencode(".jpg", image)[1].tobytes()
            result = grade_sheet(
                jpeg, self.template, self.key, inspect_quality(jpeg, settings)
            )
            self.assertEqual(result.identity["student_ref"], ref, f"payload {index}")
