"""Bounded CSV preview and atomic, revision-checked roster updates."""

import csv
import io
import json
import sqlite3
from uuid import uuid4

from pydantic import ValidationError

from edge_node.student_models import (
    ImportCommitRequest,
    ImportPreviewRequest,
    StudentConflict,
    StudentCreate,
    StudentError,
    StudentNotFound,
    utc_now,
)
from edge_node.student_schema import encode
from edge_node.student_store import StudentStore, checked_revision, fetch, update


class ImportStore:
    @staticmethod
    def _membership_snapshot(
        db: sqlite3.Connection, students: list[str], groups: list[str]
    ) -> str:
        rows = []
        for ref in groups:
            group = fetch(db, "classes", ref, active=True)
            rows.append((ref, group["revision"]))
        for ref in students:
            rows.extend(
                tuple(r)
                for r in db.execute(
                    """
SELECT id, class_ref, joined_at, left_at FROM local_enrollments WHERE
student_ref=? ORDER BY id
""",
                    (ref,),
                )
            )
        return encode(rows)

    def import_preview(self, request: ImportPreviewRequest) -> dict:
        if len(request.csv_text.encode("utf-8")) > 2 * 1024**2:
            raise StudentError("CSV exceeds 2 MiB")
        reader = csv.DictReader(
            io.StringIO(request.csv_text.lstrip("\ufeff"), newline=""), strict=True
        )
        headers = reader.fieldnames or []
        if (
            len(headers) != len(set(headers))
            or not {"student_id", "name"} <= set(headers)
            or set(headers) - {"student_id", "name", "email"}
        ):
            raise StudentError("CSV headers must be student_id,name and optional email")
        errors = []
        records = []
        codes = set()
        groups = sorted(set(request.class_refs))
        try:
            for index, row in enumerate(reader, 2):
                if index > 5001:
                    raise StudentError("CSV exceeds 5000 data rows")
                if None in row:
                    errors.append({"row": index, "detail": "Extra columns"})
                    continue
                if not any(v and v.strip() for v in row.values()):
                    continue
                try:
                    student = StudentCreate(
                        student_code=row.get("student_id") or "",
                        name=row.get("name") or "",
                        email=row.get("email"),
                    )
                    if student.student_code in codes:
                        raise StudentError("Duplicate student ID in CSV")
                    codes.add(student.student_code)
                    records.append({"row": index, "values": student.model_dump()})
                except (ValidationError, StudentError) as exc:
                    errors.append({"row": index, "detail": str(exc)[:500]})
        except csv.Error as exc:
            raise StudentError(f"Invalid CSV: {exc}") from exc
        if not records and not errors:
            raise StudentError("CSV contains no student rows")
        with self.write() as db:
            for ref in groups:
                fetch(db, "classes", ref, active=True)
            rows = []
            for record in records:
                values = record["values"]
                existing = db.execute(
                    "SELECT * FROM local_students WHERE student_code=?",
                    (values["student_code"],),
                ).fetchone()
                if existing and existing["archived"]:
                    errors.append(
                        {
                            "row": record["row"],
                            "detail": (
                                "Existing student is archived; "
                                "review/reactivate the profile first"
                            ),
                        }
                    )
                ref = existing["id"] if existing else uuid4().hex
                legacy = [
                    dict(r)
                    for r in db.execute(
                        """
SELECT id, revision FROM local_submissions WHERE student_ref IS NULL AND
student_id=? ORDER BY sequence DESC LIMIT 20
""",
                        (values["student_code"],),
                    )
                ]
                count = db.execute(
                    """
SELECT COUNT(*) FROM local_submissions WHERE student_ref IS NULL AND
student_id=?
""",
                    (values["student_code"],),
                ).fetchone()[0]
                changes = {
                    k: v
                    for k, v in values.items()
                    if k != "student_code"
                    and (v is not None or k != "email")
                    and (not existing or existing[k] != v)
                }
                added = [
                    g
                    for g in groups
                    if db.execute(
                        """
SELECT 1 FROM local_enrollments WHERE student_ref=? AND class_ref=? AND
left_at IS NULL
""",
                        (ref, g),
                    ).fetchone()
                    is None
                ]
                rows.append(
                    {
                        **record,
                        "student_ref": ref,
                        "expected_revision": existing["revision"] if existing else None,
                        "action": "create"
                        if not existing
                        else "update"
                        if changes or added
                        else "unchanged",
                        "changes": changes,
                        "add_class_refs": added,
                        "legacy_matches": legacy,
                        "legacy_count": count,
                    }
                )
            payload = {
                "rows": rows,
                "class_refs": groups,
                "membership_snapshot": self._membership_snapshot(
                    db,
                    [
                        r["student_ref"]
                        for r in rows
                        if r["expected_revision"] is not None
                    ],
                    groups,
                ),
            }
            preview_id = uuid4().hex if not errors else None
            if preview_id:
                db.execute(
                    """
INSERT INTO local_import_previews(id, payload_json, created_at) VALUES
(?, ?, ?)
""",
                    (preview_id, encode(payload), utc_now()),
                )
        return {
            "preview_id": preview_id,
            "valid": not errors,
            "rows": rows,
            "errors": errors,
        }

    def import_commit(self, request: ImportCommitRequest) -> dict:
        selected = sorted(set(request.link_submission_ids))
        with self.write() as db:
            preview = db.execute(
                "SELECT * FROM local_import_previews WHERE id=?", (request.preview_id,)
            ).fetchone()
            if preview is None:
                raise StudentNotFound("Import preview not found")
            if preview["result_json"]:
                result = json.loads(preview["result_json"])
                if selected != result["linked_submission_ids"]:
                    raise StudentConflict(
                        "Preview was already committed with another link selection"
                    )
                return result
            payload = json.loads(preview["payload_json"])
            rows = payload["rows"]
            expected = self._membership_snapshot(
                db,
                [r["student_ref"] for r in rows if r["expected_revision"] is not None],
                payload["class_refs"],
            )
            if expected != payload["membership_snapshot"]:
                raise StudentConflict(
                    "Roster memberships changed; create a fresh preview"
                )
            allowed = {
                m["id"]: (row, m["revision"])
                for row in rows
                for m in row["legacy_matches"]
            }
            if not set(selected) <= set(allowed):
                raise StudentError("Legacy links must be selected from the preview")
            result = {
                "created": 0,
                "updated": 0,
                "unchanged": 0,
                "linked_submission_ids": selected,
            }
            for row in rows:
                existing = db.execute(
                    "SELECT * FROM local_students WHERE student_code=?",
                    (row["values"]["student_code"],),
                ).fetchone()
                if row["expected_revision"] is None:
                    if existing:
                        raise StudentConflict(
                            "Student code was created after preview; review again"
                        )
                    StudentStore._new_student(db, row["values"], row["student_ref"])
                    result["created"] += 1
                else:
                    if existing is None or existing["id"] != row["student_ref"]:
                        raise StudentConflict("Student code changed; review again")
                    checked_revision(dict(existing), row["expected_revision"])
                    changed = bool(row["changes"] or row["add_class_refs"])
                    values = dict(row["changes"])
                    if row["add_class_refs"] and not values:
                        # Membership changes also invalidate student edit previews.
                        db.execute(
                            """
UPDATE local_students SET revision=revision+1, updated_at=?,
sync_status='pending' WHERE id=?
""",
                            (utc_now(), existing["id"]),
                        )
                    else:
                        update(db, "students", dict(existing), values)
                    result["updated" if changed else "unchanged"] += 1
                for group in row["add_class_refs"]:
                    StudentStore._enroll(db, row["student_ref"], group)
            for ref in selected:
                row, revision = allowed[ref]
                submission = fetch(db, "submissions", ref)
                if (
                    submission["revision"] != revision
                    or submission["student_ref"] is not None
                ):
                    raise StudentConflict("Legacy submission changed since preview")
                StudentStore._link(
                    db,
                    ref,
                    row["student_ref"],
                    "Teacher confirmed exact legacy code in CSV preview",
                    "import",
                )
            db.execute(
                "UPDATE local_import_previews SET result_json=? WHERE id=?",
                (encode(result), request.preview_id),
            )
        return result
