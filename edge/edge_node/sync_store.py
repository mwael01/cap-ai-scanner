"""SQLite sync metadata, dependency-ordered push queries, and conflict store."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

SYNC_DDL = """
CREATE TABLE IF NOT EXISTS local_sync_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS local_sync_conflicts (
    id TEXT PRIMARY KEY,
    table_name TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    conflict_type TEXT NOT NULL,
    base_revision INTEGER,
    local_json TEXT NOT NULL,
    remote_json TEXT NOT NULL,
    remote_revision INTEGER,
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'resolved')),
    resolution_choice TEXT,
    resolved_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sync_conflicts_status
    ON local_sync_conflicts(status, table_name, entity_id);
CREATE TABLE IF NOT EXISTS local_sync_pushed (
    table_name TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    synced_at TEXT NOT NULL,
    PRIMARY KEY(table_name, entity_id)
);
"""

SYNC_TABLES_WITH_STATUS = (
    "local_subjects",
    "local_classes",
    "local_students",
    "local_enrollments",
    "local_assessments",
    "local_exam_assignments",
    "local_submissions",
    "local_grading_revisions",
    "local_student_link_events",
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _json_dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class SyncStore:
    """Mixin providing sync state, pending selection, and conflict resolution."""

    def ensure_sync_tables(self, db: sqlite3.Connection) -> None:
        db.executescript(SYNC_DDL)

    def get_sync_meta(self, key: str) -> str | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT value FROM local_sync_state WHERE key=?", (key,)
            ).fetchone()
            return str(row["value"]) if row is not None else None

    def set_sync_meta(self, key: str, value: str) -> None:
        now = _now_iso()
        with self.write() as db:
            db.execute(
                "INSERT INTO local_sync_state(key, value, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
                "updated_at=excluded.updated_at",
                (key, value, now),
            )

    def sync_summary(self) -> dict[str, Any]:
        with self.connection() as db:
            pending_counts: dict[str, int] = {}
            for table in SYNC_TABLES_WITH_STATUS:
                row = db.execute(
                    f"SELECT COUNT(*) AS cnt FROM {table} WHERE sync_status='pending'"
                ).fetchone()
                pending_counts[table.removeprefix("local_")] = int(row["cnt"])
            exams_pending = db.execute(
                "SELECT COUNT(*) AS cnt FROM local_exams e "
                "WHERE NOT EXISTS ("
                "SELECT 1 FROM local_sync_pushed p "
                "WHERE p.table_name='exams' AND p.entity_id=e.id"
                ")"
            ).fetchone()
            pending_counts["exams"] = int(exams_pending["cnt"])
            imgs_pending = db.execute(
                "SELECT COUNT(*) AS cnt FROM local_images i "
                "WHERE NOT EXISTS ("
                "SELECT 1 FROM local_sync_pushed p "
                "WHERE p.table_name='submission_images' "
                "AND p.entity_id=(i.submission_id || ':' || i.name) "
                "AND p.fingerprint=i.sha256"
                ")"
            ).fetchone()
            pending_counts["images"] = int(imgs_pending["cnt"])
            open_conflicts = int(
                db.execute(
                    "SELECT COUNT(*) AS cnt FROM local_sync_conflicts "
                    "WHERE status='open'"
                ).fetchone()["cnt"]
            )
            meta = {
                row["key"]: row["value"]
                for row in db.execute("SELECT key, value FROM local_sync_state")
            }
            return {
                "last_sync_at": meta.get("last_sync_at"),
                "last_error": meta.get("last_error"),
                "pending_counts": pending_counts,
                "total_pending": sum(pending_counts.values()),
                "open_conflicts": open_conflicts,
                "metadata_complete": meta.get("metadata_complete", "false") == "true",
            }

    def pending_for_push(self) -> dict[str, list[dict[str, Any]]]:
        """Return pending records grouped in strict foreign-key dependency order."""
        with self.connection() as db:

            def rows(sql: str) -> list[dict[str, Any]]:
                return [dict(r) for r in db.execute(sql).fetchall()]

            return {
                "subjects": rows(
                    "SELECT * FROM local_subjects WHERE sync_status='pending' "
                    "ORDER BY created_at"
                ),
                "classes": rows(
                    "SELECT * FROM local_classes WHERE sync_status='pending' "
                    "ORDER BY created_at"
                ),
                "students": rows(
                    "SELECT * FROM local_students WHERE sync_status='pending' "
                    "ORDER BY created_at"
                ),
                "enrollments": rows(
                    "SELECT * FROM local_enrollments WHERE sync_status='pending' "
                    "ORDER BY joined_at"
                ),
                "assessments": rows(
                    "SELECT * FROM local_assessments WHERE sync_status='pending' "
                    "ORDER BY created_at"
                ),
                "exams": rows(
                    "SELECT e.* FROM local_exams e "
                    "WHERE NOT EXISTS ("
                    "SELECT 1 FROM local_sync_pushed p "
                    "WHERE p.table_name='exams' AND p.entity_id=e.id"
                    ") ORDER BY e.created_at"
                ),
                "exam_assignments": rows(
                    "SELECT * FROM local_exam_assignments WHERE sync_status='pending' "
                    "ORDER BY assigned_at"
                ),
                "exam_assignment_classes": rows(
                    "SELECT ac.* FROM local_exam_assignment_classes ac "
                    "WHERE NOT EXISTS ("
                    "SELECT 1 FROM local_sync_pushed p "
                    "WHERE p.table_name='exam_assignment_classes' "
                    "AND p.entity_id=(ac.assignment_ref || ':' || ac.class_ref)"
                    ")"
                ),
                "submissions": rows(
                    "SELECT * FROM local_submissions WHERE sync_status='pending' "
                    "ORDER BY sequence"
                ),
                "question_results": rows(
                    "SELECT qr.* FROM local_question_results qr "
                    "JOIN local_submissions s ON s.id = qr.submission_id "
                    "WHERE s.sync_status='pending'"
                ),
                "grading_revisions": rows(
                    "SELECT * FROM local_grading_revisions WHERE sync_status='pending' "
                    "ORDER BY created_at, revision_number"
                ),
                "student_link_events": rows(
                    "SELECT * FROM local_student_link_events "
                    "WHERE sync_status='pending' ORDER BY created_at"
                ),
                "images": rows(
                    "SELECT i.*, s.exam_id FROM local_images i "
                    "JOIN local_submissions s ON s.id = i.submission_id "
                    "WHERE NOT EXISTS ("
                    "SELECT 1 FROM local_sync_pushed p "
                    "WHERE p.table_name='submission_images' "
                    "AND p.entity_id=(i.submission_id || ':' || i.name) "
                    "AND p.fingerprint=i.sha256"
                    ")"
                ),
            }

    def mark_entity_synced(
        self, table_name: str, entity_id: str, fingerprint: str = "synced"
    ) -> None:
        now = _now_iso()
        local_table = f"local_{table_name}"
        with self.write() as db:
            if local_table in SYNC_TABLES_WITH_STATUS:
                db.execute(
                    f"UPDATE {local_table} SET sync_status='synced' WHERE id=?",
                    (entity_id,),
                )
            else:
                db.execute(
                    "INSERT INTO local_sync_pushed"
                    "(table_name, entity_id, fingerprint, synced_at) "
                    "VALUES (?,?,?,?) "
                    "ON CONFLICT(table_name, entity_id) DO UPDATE SET "
                    "fingerprint=excluded.fingerprint, synced_at=excluded.synced_at",
                    (table_name, entity_id, fingerprint, now),
                )

    def has_open_conflict(self, table_name: str, entity_id: str) -> bool:
        with self.connection() as db:
            row = db.execute(
                "SELECT 1 FROM local_sync_conflicts "
                "WHERE table_name=? AND entity_id=? AND status='open'",
                (table_name, entity_id),
            ).fetchone()
            return row is not None

    def record_conflict(
        self,
        *,
        table_name: str,
        entity_id: str,
        conflict_type: str,
        base_revision: int | None,
        local_row: dict[str, Any],
        remote_row: dict[str, Any],
        remote_revision: int | None,
    ) -> dict[str, Any]:
        with self.write() as db:
            return self._record_conflict_db(
                db,
                table_name=table_name,
                entity_id=entity_id,
                conflict_type=conflict_type,
                base_revision=base_revision,
                local_row=local_row,
                remote_row=remote_row,
                remote_revision=remote_revision,
            )

    def _record_conflict_db(
        self,
        db: sqlite3.Connection,
        *,
        table_name: str,
        entity_id: str,
        conflict_type: str,
        base_revision: int | None,
        local_row: dict[str, Any],
        remote_row: dict[str, Any],
        remote_revision: int | None,
    ) -> dict[str, Any]:
        now = _now_iso()
        existing = db.execute(
            "SELECT * FROM local_sync_conflicts "
            "WHERE table_name=? AND entity_id=? AND status='open'",
            (table_name, entity_id),
        ).fetchone()
        if existing is not None:
            db.execute(
                "UPDATE local_sync_conflicts SET local_json=?, remote_json=?, "
                "remote_revision=? WHERE id=?",
                (
                    _json_dumps(local_row),
                    _json_dumps(remote_row),
                    remote_revision,
                    existing["id"],
                ),
            )
            row = db.execute(
                "SELECT * FROM local_sync_conflicts WHERE id=?",
                (existing["id"],),
            ).fetchone()
            return self._decode_conflict(dict(row))
        conflict_id = uuid4().hex
        db.execute(
            "INSERT INTO local_sync_conflicts "
            "(id, table_name, entity_id, conflict_type, base_revision, "
            "local_json, remote_json, remote_revision, status, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,'open',?)",
            (
                conflict_id,
                table_name,
                entity_id,
                conflict_type,
                base_revision,
                _json_dumps(local_row),
                _json_dumps(remote_row),
                remote_revision,
                now,
            ),
        )
        row = db.execute(
            "SELECT * FROM local_sync_conflicts WHERE id=?", (conflict_id,)
        ).fetchone()
        return self._decode_conflict(dict(row))

    @staticmethod
    def _decode_conflict(row: dict[str, Any]) -> dict[str, Any]:
        row["local_data"] = json.loads(row.pop("local_json"))
        row["remote_data"] = json.loads(row.pop("remote_json"))
        return row

    def list_conflicts(self, status: str | None = "open") -> list[dict[str, Any]]:
        with self.connection() as db:
            if status:
                rows = db.execute(
                    "SELECT * FROM local_sync_conflicts WHERE status=? "
                    "ORDER BY created_at DESC",
                    (status,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM local_sync_conflicts ORDER BY created_at DESC"
                ).fetchall()
            return [self._decode_conflict(dict(r)) for r in rows]

    def get_conflict(self, conflict_id: str) -> dict[str, Any] | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT * FROM local_sync_conflicts WHERE id=?", (conflict_id,)
            ).fetchone()
            return self._decode_conflict(dict(row)) if row is not None else None

    def apply_remote_row(self, table_name: str, remote_row: dict[str, Any]) -> str:
        """Apply a pulled remote row or record a conflict if local edits collide.

        Returns one of: 'inserted', 'updated', 'unchanged', 'conflict'.
        """
        entity_id = str(remote_row["id"])
        with self.write() as db:
            if table_name == "students":
                code_match = db.execute(
                    "SELECT * FROM local_students WHERE student_code=? AND id!=?",
                    (remote_row["student_code"], entity_id),
                ).fetchone()
                if code_match is not None:
                    self._record_conflict_db(
                        db,
                        table_name="students",
                        entity_id=entity_id,
                        conflict_type="duplicate_student_code",
                        base_revision=code_match["revision"],
                        local_row=dict(code_match),
                        remote_row=remote_row,
                        remote_revision=remote_row.get("revision"),
                    )
                    return "conflict"

            local_table = f"local_{table_name}"
            existing = db.execute(
                f"SELECT * FROM {local_table} WHERE id=?", (entity_id,)
            ).fetchone()

            if existing is not None and local_table in SYNC_TABLES_WITH_STATUS:
                if existing["sync_status"] == "pending":
                    remote_rev = int(remote_row.get("revision", 1))
                    local_rev = (
                        int(existing["revision"])
                        if "revision" in existing.keys()
                        else 1
                    )
                    if remote_rev < local_rev:
                        return "unchanged"
                    if remote_rev > local_rev or _row_differs(
                        table_name, dict(existing), remote_row
                    ):
                        self._record_conflict_db(
                            db,
                            table_name=table_name,
                            entity_id=entity_id,
                            conflict_type="concurrent_edit",
                            base_revision=local_rev,
                            local_row=dict(existing),
                            remote_row=remote_row,
                            remote_revision=remote_rev,
                        )
                        return "conflict"

            if existing is None:
                self._insert_remote(db, table_name, remote_row)
                return "inserted"
            if self._update_remote(db, table_name, remote_row):
                return "updated"
            return "unchanged"

    def _insert_remote(
        self, db: sqlite3.Connection, table_name: str, r: dict[str, Any]
    ) -> None:
        if table_name == "students":
            db.execute(
                "INSERT INTO local_students "
                "(id,student_code,name,email,archived,created_at,updated_at,"
                "revision,sync_status) VALUES (?,?,?,?,?,?,?,?,'synced')",
                (
                    r["id"],
                    r["student_code"],
                    r["name"],
                    r.get("email"),
                    int(bool(r.get("archived", False))),
                    r["created_at"],
                    r["updated_at"],
                    int(r.get("revision", 1)),
                ),
            )
        elif table_name == "classes":
            db.execute(
                "INSERT INTO local_classes "
                "(id,code,name,academic_year,archived,created_at,updated_at,"
                "revision,sync_status) VALUES (?,?,?,?,?,?,?,?,'synced')",
                (
                    r["id"],
                    r["code"],
                    r["name"],
                    r.get("academic_year"),
                    int(bool(r.get("archived", False))),
                    r["created_at"],
                    r["updated_at"],
                    int(r.get("revision", 1)),
                ),
            )
        elif table_name == "subjects":
            db.execute(
                "INSERT INTO local_subjects "
                "(id,code,name,academic_year,archived,created_at,updated_at,"
                "revision,sync_status) VALUES (?,?,?,?,?,?,?,?,'synced')",
                (
                    r["id"],
                    r["code"],
                    r["name"],
                    r.get("academic_year"),
                    int(bool(r.get("archived", False))),
                    r["created_at"],
                    r["updated_at"],
                    int(r.get("revision", 1)),
                ),
            )
        elif table_name == "enrollments":
            db.execute(
                "INSERT INTO local_enrollments "
                "(id,student_ref,class_ref,joined_at,left_at,revision,sync_status) "
                "VALUES (?,?,?,?,?,?,'synced')",
                (
                    r["id"],
                    r["student_ref"],
                    r["class_ref"],
                    r["joined_at"],
                    r.get("left_at"),
                    int(r.get("revision", 1)),
                ),
            )
        elif table_name == "assessments":
            db.execute(
                "INSERT INTO local_assessments "
                "(id,title,subject_ref,due_at,closed_at,archived,created_at,"
                "updated_at,revision,sync_status,points_exam_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,'synced',?)",
                (
                    r["id"],
                    r["title"],
                    r.get("subject_ref"),
                    r.get("due_at"),
                    r.get("closed_at"),
                    int(bool(r.get("archived", False))),
                    r["created_at"],
                    r["updated_at"],
                    int(r.get("revision", 1)),
                    r.get("points_exam_id"),
                ),
            )
        elif table_name == "exams":
            tpl = r["template_json"]
            key = r["answer_key_json"]
            aq = r.get("active_questions_json", [])
            db.execute(
                "INSERT INTO local_exams "
                "(id,title,template_id,template_json,answer_key_json,created_at,"
                "assessment_ref,version_number,active_questions_json) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    r["id"],
                    r["title"],
                    r["template_id"],
                    tpl if isinstance(tpl, str) else _json_dumps(tpl),
                    key if isinstance(key, str) else _json_dumps(key),
                    r["created_at"],
                    r.get("assessment_ref"),
                    int(r.get("version_number", 1)),
                    aq if isinstance(aq, str) else _json_dumps(aq),
                ),
            )
            self.mark_entity_synced("exams", r["id"])
        elif table_name == "exam_assignments":
            db.execute(
                "INSERT INTO local_exam_assignments "
                "(id,assessment_ref,student_ref,assigned_at,max_points,"
                "withdrawn_at,withdrawal_reason,origin,revision,sync_status) "
                "VALUES (?,?,?,?,?,?,?,?,?,'synced')",
                (
                    r["id"],
                    r["assessment_ref"],
                    r["student_ref"],
                    r["assigned_at"],
                    float(r["max_points"]),
                    r.get("withdrawn_at"),
                    r.get("withdrawal_reason"),
                    r.get("origin", "teacher"),
                    int(r.get("revision", 1)),
                ),
            )

    def _update_remote(
        self, db: sqlite3.Connection, table_name: str, r: dict[str, Any]
    ) -> bool:
        if table_name == "students":
            cur = db.execute(
                "UPDATE local_students SET student_code=?, name=?, email=?, "
                "archived=?, updated_at=?, revision=?, sync_status='synced' "
                "WHERE id=? AND revision<=?",
                (
                    r["student_code"],
                    r["name"],
                    r.get("email"),
                    int(bool(r.get("archived", False))),
                    r["updated_at"],
                    int(r.get("revision", 1)),
                    r["id"],
                    int(r.get("revision", 1)),
                ),
            )
            return cur.rowcount > 0
        if table_name == "classes":
            cur = db.execute(
                "UPDATE local_classes SET code=?, name=?, academic_year=?, "
                "archived=?, updated_at=?, revision=?, sync_status='synced' "
                "WHERE id=? AND revision<=?",
                (
                    r["code"],
                    r["name"],
                    r.get("academic_year"),
                    int(bool(r.get("archived", False))),
                    r["updated_at"],
                    int(r.get("revision", 1)),
                    r["id"],
                    int(r.get("revision", 1)),
                ),
            )
            return cur.rowcount > 0
        if table_name == "subjects":
            cur = db.execute(
                "UPDATE local_subjects SET code=?, name=?, academic_year=?, "
                "archived=?, updated_at=?, revision=?, sync_status='synced' "
                "WHERE id=? AND revision<=?",
                (
                    r["code"],
                    r["name"],
                    r.get("academic_year"),
                    int(bool(r.get("archived", False))),
                    r["updated_at"],
                    int(r.get("revision", 1)),
                    r["id"],
                    int(r.get("revision", 1)),
                ),
            )
            return cur.rowcount > 0
        if table_name == "enrollments":
            cur = db.execute(
                "UPDATE local_enrollments SET left_at=?, revision=?, "
                "sync_status='synced' WHERE id=? AND revision<=?",
                (
                    r.get("left_at"),
                    int(r.get("revision", 1)),
                    r["id"],
                    int(r.get("revision", 1)),
                ),
            )
            return cur.rowcount > 0
        if table_name == "assessments":
            cur = db.execute(
                "UPDATE local_assessments SET title=?, subject_ref=?, due_at=?, "
                "closed_at=?, archived=?, updated_at=?, revision=?, "
                "points_exam_id=?, sync_status='synced' WHERE id=? AND revision<=?",
                (
                    r["title"],
                    r.get("subject_ref"),
                    r.get("due_at"),
                    r.get("closed_at"),
                    int(bool(r.get("archived", False))),
                    r["updated_at"],
                    int(r.get("revision", 1)),
                    r.get("points_exam_id"),
                    r["id"],
                    int(r.get("revision", 1)),
                ),
            )
            return cur.rowcount > 0
        if table_name == "exam_assignments":
            cur = db.execute(
                "UPDATE local_exam_assignments SET withdrawn_at=?, "
                "withdrawal_reason=?, revision=?, sync_status='synced' "
                "WHERE id=? AND revision<=?",
                (
                    r.get("withdrawn_at"),
                    r.get("withdrawal_reason"),
                    int(r.get("revision", 1)),
                    r["id"],
                    int(r.get("revision", 1)),
                ),
            )
            return cur.rowcount > 0
        return False

    def resolve_conflict(
        self,
        conflict_id: str,
        choice: str,
        edited_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Resolve an open conflict using 'local', 'remote', or 'edited'."""
        if choice not in ("local", "remote", "edited"):
            raise ValueError(f"Invalid conflict resolution choice: {choice}")
        conflict = self.get_conflict(conflict_id)
        if conflict is None:
            raise KeyError(f"Unknown conflict: {conflict_id}")
        if conflict["status"] != "open":
            raise ValueError("Conflict is already resolved")

        table_name = conflict["table_name"]
        remote_rev = int(conflict["remote_revision"] or 1)
        now = _now_iso()

        if choice == "remote":
            chosen = dict(conflict["remote_data"])
            sync_status = "synced"
            new_rev = remote_rev
        elif choice == "local":
            chosen = dict(conflict["local_data"])
            sync_status = "pending"
            new_rev = remote_rev + 1
        else:
            if not edited_payload:
                raise ValueError("edited_payload is required when choice='edited'")
            chosen = {**conflict["local_data"], **edited_payload}
            sync_status = "pending"
            new_rev = remote_rev + 1

        chosen["revision"] = new_rev
        chosen["updated_at"] = now

        with self.write() as db:
            if table_name == "students":
                db.execute(
                    "UPDATE local_students SET student_code=?, name=?, email=?, "
                    "archived=?, updated_at=?, revision=?, sync_status=? WHERE id=?",
                    (
                        chosen["student_code"],
                        chosen["name"],
                        chosen.get("email"),
                        int(bool(chosen.get("archived", False))),
                        chosen.get("updated_at", now),
                        new_rev,
                        sync_status,
                        conflict["entity_id"],
                    ),
                )
            elif table_name == "classes":
                db.execute(
                    "UPDATE local_classes SET code=?, name=?, academic_year=?, "
                    "archived=?, updated_at=?, revision=?, sync_status=? WHERE id=?",
                    (
                        chosen["code"],
                        chosen["name"],
                        chosen.get("academic_year"),
                        int(bool(chosen.get("archived", False))),
                        chosen.get("updated_at", now),
                        new_rev,
                        sync_status,
                        conflict["entity_id"],
                    ),
                )
            elif table_name == "subjects":
                db.execute(
                    "UPDATE local_subjects SET code=?, name=?, academic_year=?, "
                    "archived=?, updated_at=?, revision=?, sync_status=? WHERE id=?",
                    (
                        chosen["code"],
                        chosen["name"],
                        chosen.get("academic_year"),
                        int(bool(chosen.get("archived", False))),
                        chosen.get("updated_at", now),
                        new_rev,
                        sync_status,
                        conflict["entity_id"],
                    ),
                )
            elif table_name == "assessments":
                db.execute(
                    "UPDATE local_assessments SET title=?, subject_ref=?, due_at=?, "
                    "closed_at=?, archived=?, updated_at=?, revision=?, "
                    "sync_status=? WHERE id=?",
                    (
                        chosen["title"],
                        chosen.get("subject_ref"),
                        chosen.get("due_at"),
                        chosen.get("closed_at"),
                        int(bool(chosen.get("archived", False))),
                        chosen.get("updated_at", now),
                        new_rev,
                        sync_status,
                        conflict["entity_id"],
                    ),
                )
            elif table_name == "exam_assignments":
                db.execute(
                    "UPDATE local_exam_assignments SET withdrawn_at=?, "
                    "withdrawal_reason=?, revision=?, sync_status=? WHERE id=?",
                    (
                        chosen.get("withdrawn_at"),
                        chosen.get("withdrawal_reason"),
                        new_rev,
                        sync_status,
                        conflict["entity_id"],
                    ),
                )

            db.execute(
                "UPDATE local_sync_conflicts SET status='resolved', "
                "resolution_choice=?, resolved_at=? WHERE id=?",
                (choice, now, conflict_id),
            )
            row = db.execute(
                "SELECT * FROM local_sync_conflicts WHERE id=?", (conflict_id,)
            ).fetchone()
            return self._decode_conflict(dict(row))


def _row_differs(
    table_name: str, local: dict[str, Any], remote: dict[str, Any]
) -> bool:
    keys_by_table = {
        "students": ("student_code", "name", "email", "archived"),
        "classes": ("code", "name", "academic_year", "archived"),
        "subjects": ("code", "name", "academic_year", "archived"),
        "enrollments": ("student_ref", "class_ref", "left_at"),
        "assessments": ("title", "subject_ref", "due_at", "closed_at", "archived"),
        "exam_assignments": ("withdrawn_at", "withdrawal_reason", "max_points"),
    }
    for key in keys_by_table.get(table_name, ()):
        lv = local.get(key)
        rv = remote.get(key)
        if key == "archived":
            if bool(lv) != bool(rv):
                return True
        elif lv != rv:
            return True
    return False
