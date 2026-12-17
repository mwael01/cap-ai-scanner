"""SQLite sync metadata, dependency-ordered push queries, and conflict store."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from edge_node.rubric_sync import split_exam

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
CREATE TABLE IF NOT EXISTS local_sync_bases (
    table_name TEXT NOT NULL, entity_id TEXT NOT NULL, payload_json TEXT NOT NULL,
    PRIMARY KEY(table_name, entity_id)
);
"""

MUTABLE_FIELDS = {
    "rubrics": ("refs_json",),
    "students": ("student_code", "name", "email", "archived"),
    "classes": ("code", "name", "academic_year", "archived"),
    "subjects": ("code", "name", "academic_year", "archived"),
    "enrollments": ("student_ref", "class_ref", "left_at"),
    "assessments": (
        "title",
        "subject_ref",
        "due_at",
        "closed_at",
        "archived",
        "points_exam_id",
    ),
    "exam_assignments": ("withdrawn_at", "withdrawal_reason", "max_points"),
    "submissions": (
        "student_ref",
        "assignment_ref",
        "identity_status",
        "grading_status",
        "active_grading_revision_ref",
        "needs_review",
    ),
}


def equivalent(table: str, local: dict, remote: dict) -> bool:
    return not _row_differs(table, local, remote)


SYNC_TABLES_WITH_STATUS = (
    "local_rubrics",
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

    def sync_base(self, table: str, entity_id: str) -> dict | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT payload_json FROM local_sync_bases "
                "WHERE table_name=? AND entity_id=?",
                (table, entity_id),
            ).fetchone()
            return json.loads(row[0]) if row else None

    def remember_base(self, table: str, row: dict) -> None:
        with self.write() as db:
            self._remember_base(db, table, row)

    @staticmethod
    def _remember_base(db: sqlite3.Connection, table: str, row: dict) -> None:
        db.execute(
            "INSERT INTO local_sync_bases VALUES (?,?,?) ON "
            "CONFLICT(table_name,entity_id) "
            "DO UPDATE SET payload_json=excluded.payload_json",
            (table, row["id"], _json_dumps(row)),
        )

    def acknowledge(self, table: str, snapshot: dict) -> bool:
        """Only acknowledge the version sent; edits made during HTTP stay pending."""
        with self.write() as db:
            self._remember_base(db, table, snapshot)
            current = db.execute(
                f"SELECT * FROM local_{table} WHERE id=?", (snapshot["id"],)
            ).fetchone()
            if (
                current is None
                or int(current["revision"]) != int(snapshot["revision"])
                or not equivalent(table, dict(current), snapshot)
            ):
                return False
            db.execute(
                f"UPDATE local_{table} SET sync_status='synced' WHERE id=?",
                (snapshot["id"],),
            )
            return True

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
            pending_counts["pdfs"] = int(
                db.execute(
                    "SELECT COUNT(*) FROM local_file_exports WHERE "
                    "sync_status='pending'"
                ).fetchone()[0]
            )
            pending_counts["paper_images"] = int(
                db.execute(
                    "SELECT COUNT(*) FROM local_paper_images i WHERE NOT EXISTS "
                    "(SELECT 1 FROM local_sync_pushed p "
                    "WHERE p.table_name='paper_images' "
                    "AND p.entity_id=i.attempt_ref || ':' || i.page || ':' || i.name)"
                ).fetchone()[0]
            )
            pending_counts["assignment_classes"] = int(
                db.execute(
                    "SELECT COUNT(*) FROM local_exam_assignment_classes c "
                    "WHERE NOT EXISTS "
                    "(SELECT 1 FROM local_sync_pushed p "
                    "WHERE p.table_name='exam_assignment_classes' "
                    "AND p.entity_id=c.assignment_ref || ':' || c.class_ref)"
                ).fetchone()[0]
            )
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
                "rubrics": rows(
                    "SELECT * FROM local_rubrics WHERE sync_status='pending'"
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
                    "SELECT i.submission_id,i.name,i.sha256,s.exam_id FROM "
                    "local_images i "
                    "JOIN local_submissions s ON s.id = i.submission_id "
                    "WHERE NOT EXISTS ("
                    "SELECT 1 FROM local_sync_pushed p "
                    "WHERE p.table_name='submission_images' "
                    "AND p.entity_id=(i.submission_id || ':' || i.name) "
                    "AND p.fingerprint=i.sha256"
                    ")"
                ),
            }

    def pending_paper_images(self) -> list[dict]:
        with self.connection() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT i.attempt_ref,i.page,i.name,a.exam_id "
                    "FROM local_paper_images i "
                    "JOIN local_paper_attempts a ON a.id=i.attempt_ref "
                    "WHERE NOT EXISTS "
                    "(SELECT 1 FROM local_sync_pushed p "
                    "WHERE p.table_name='paper_images' "
                    "AND p.entity_id=i.attempt_ref || ':' || i.page || ':' || i.name)"
                )
            ]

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

    def apply_remote_bundle(self, tables: dict[str, list[dict]]) -> dict[str, int]:
        """One deferred-FK transaction handles assessment/exam and grade cycles."""
        counts = {"inserted": 0, "updated": 0, "unchanged": 0, "conflicts": 0}
        with self.write() as db:
            db.execute("PRAGMA defer_foreign_keys=ON")
            blocked_grades = set()
            for row in tables.get("grading_revisions", []):
                collision = db.execute(
                    "SELECT id FROM local_grading_revisions "
                    "WHERE submission_ref=? AND revision_number=? AND id!=?",
                    (row["submission_ref"], row["revision_number"], row["id"]),
                ).fetchone()
                if collision:
                    blocked_grades.add(row["id"])
            for table, rows in tables.items():
                for row in rows:
                    if (
                        table == "submissions"
                        and row.get("active_grading_revision_ref") in blocked_grades
                    ):
                        local = dict(
                            db.execute(
                                "SELECT * FROM local_submissions WHERE id=?",
                                (row["id"],),
                            ).fetchone()
                        )
                        self._record_conflict_db(
                            db,
                            table_name=table,
                            entity_id=row["id"],
                            conflict_type="grading_revision_collision",
                            base_revision=local["revision"],
                            local_row=local,
                            remote_row=row,
                            remote_revision=row["revision"],
                        )
                        counts["conflicts"] += 1
                        continue
                    if table == "exams":
                        row, rubric = split_exam(row)
                    else:
                        rubric = None
                    outcome = self._apply_remote_db(db, table, row)
                    counts["conflicts" if outcome == "conflict" else outcome] += 1
                    if rubric and outcome != "conflict":
                        result = self._apply_remote_db(db, "rubrics", rubric)
                        counts["conflicts" if result == "conflict" else result] += 1
        return counts

    def apply_remote_row(self, table_name: str, remote_row: dict[str, Any]) -> str:
        with self.write() as db:
            if table_name == "exams":
                remote_row, rubric = split_exam(remote_row)
                result = self._apply_remote_db(db, table_name, remote_row)
                if rubric and result != "conflict":
                    return self._apply_remote_db(db, "rubrics", rubric)
                return result
            return self._apply_remote_db(db, table_name, remote_row)

    def _apply_remote_db(self, db: sqlite3.Connection, table: str, row: dict) -> str:
        allowed = set(MUTABLE_FIELDS) | {
            "exams",
            "grading_revisions",
            "student_link_events",
            "exam_assignment_classes",
            "submission_answers",
        }
        if table not in allowed:
            raise ValueError("Unsupported sync table")
        local_table = (
            "local_question_results"
            if table == "submission_answers"
            else f"local_{table}"
        )
        keys = (
            ("assignment_ref", "class_ref")
            if table == "exam_assignment_classes"
            else ("submission_id", "question_id")
            if table == "submission_answers"
            else ("id",)
        )
        where = " AND ".join(f"{key}=?" for key in keys)
        values = tuple(row[key] for key in keys)
        entity_id = ":".join(map(str, values))
        existing = db.execute(
            f"SELECT * FROM {local_table} WHERE {where}", values
        ).fetchone()
        local = dict(existing) if existing is not None else None
        # Never guess or merge identities when a school ID maps to another UUID.
        unique = {
            "students": ("student_code",),
            "classes": ("code",),
            "subjects": ("code",),
            "enrollments": ("student_ref", "class_ref"),
            "exam_assignments": ("student_ref", "assessment_ref"),
            "grading_revisions": ("submission_ref", "revision_number"),
            "exams": ("assessment_ref", "version_number"),
        }.get(table)
        if unique and all(row.get(k) is not None for k in unique):
            clause = " AND ".join(f"{k}=?" for k in unique)
            if table == "enrollments":
                clause += " AND left_at IS NULL"
                if row.get("left_at") is not None:
                    clause += " AND 0"
            collision = db.execute(
                f"SELECT * FROM {local_table} WHERE {clause} AND id!=?",
                (*[row[k] for k in unique], row["id"]),
            ).fetchone()
            if collision:
                self._record_conflict_db(
                    db,
                    table_name=table,
                    entity_id=entity_id,
                    conflict_type="duplicate_student_code"
                    if table == "students"
                    else "duplicate_key",
                    base_revision=collision["revision"]
                    if "revision" in collision.keys()
                    else None,
                    local_row=dict(collision),
                    remote_row=row,
                    remote_revision=row.get("revision"),
                )
                return "conflict"
        if local is not None and table in MUTABLE_FIELDS:
            remote_rev, local_rev = int(row["revision"]), int(local["revision"])
            base = db.execute(
                "SELECT payload_json FROM local_sync_bases "
                "WHERE table_name=? AND entity_id=?",
                (table, entity_id),
            ).fetchone()
            base = json.loads(base[0]) if base else None
            if local["sync_status"] == "pending":
                if equivalent(table, local, row) and local_rev == remote_rev:
                    pass  # A previous HTTP write succeeded before its acknowledgement.
                elif (
                    base
                    and int(base["revision"]) == remote_rev
                    and equivalent(table, base, row)
                ):
                    # Only the local side changed, possibly several times.
                    return "unchanged"
                elif not base and remote_rev < local_rev:
                    return "unchanged"  # Upgrade from the original sync implementation.
                else:
                    self._record_conflict_db(
                        db,
                        table_name=table,
                        entity_id=entity_id,
                        conflict_type="concurrent_edit",
                        base_revision=base["revision"] if base else local_rev,
                        local_row=local,
                        remote_row=row,
                        remote_revision=remote_rev,
                    )
                    return "conflict"
            elif remote_rev < local_rev:
                return "unchanged"
            elif remote_rev == local_rev and equivalent(table, local, row):
                self._remember_base(db, table, row)
                return "unchanged"
        elif local is not None:
            return "unchanged"  # Original exam/report/revision bytes are immutable.

        columns = {r["name"] for r in db.execute(f"PRAGMA table_info({local_table})")}
        data = {
            k: _sqlite_value(k, v)
            for k, v in row.items()
            if k in columns and k != "sequence"
        }
        if table in MUTABLE_FIELDS:
            data["sync_status"] = "synced"
        elif "sync_status" in columns:
            data["sync_status"] = "synced"
        if local is not None:
            # Teacher decisions update linkage and selected revision, not capture eviden
            # ce.
            changes = {
                k: data[k]
                for k in (
                    *MUTABLE_FIELDS[table],
                    "revision",
                    "sync_status",
                    "updated_at",
                )
                if k in data
            }
            assignments = ",".join(f"{k}=?" for k in changes)
            db.execute(
                f"UPDATE {local_table} SET {assignments} WHERE {where}",
                (*changes.values(), *values),
            )
        else:
            names = ",".join(data)
            slots = ",".join("?" for _ in data)
            db.execute(
                f"INSERT INTO {local_table} ({names}) VALUES ({slots})",
                tuple(data.values()),
            )
        if table in MUTABLE_FIELDS:
            self._remember_base(db, table, row)
        else:
            db.execute(
                "INSERT OR REPLACE INTO local_sync_pushed VALUES (?,?,?,?)",
                (table, entity_id, "synced", _now_iso()),
            )
        return "updated" if local is not None else "inserted"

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
        if (
            table_name == "grading_revisions"
            and conflict["conflict_type"] == "duplicate_key"
        ):
            return self._resolve_grade_collision(conflict, choice)
        if conflict["conflict_type"] == "grading_revision_collision":
            raise ValueError("Resolve the linked grading_revisions conflict first.")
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
            if table_name not in MUTABLE_FIELDS or conflict["conflict_type"] in (
                "duplicate_student_code",
                "duplicate_key",
            ):
                raise ValueError(
                    "Resolve the duplicate ID/code or revision number in its "
                    "owning record; identities and immutable grading history "
                    "cannot be merged."
                )
            fields = [k for k in MUTABLE_FIELDS[table_name] if k in chosen]
            fields += [
                k
                for k in ("updated_at",)
                if k in chosen
                and k
                in {
                    r["name"]
                    for r in db.execute(f"PRAGMA table_info(local_{table_name})")
                }
            ]
            data = {k: _sqlite_value(k, chosen[k]) for k in fields}
            data.update(revision=new_rev, sync_status=sync_status)
            db.execute(
                f"UPDATE local_{table_name} SET "
                + ",".join(f"{k}=?" for k in data)
                + " WHERE id=?",
                (*data.values(), conflict["entity_id"]),
            )
            self._remember_base(db, table_name, conflict["remote_data"])

            db.execute(
                "UPDATE local_sync_conflicts SET status='resolved', "
                "resolution_choice=?, resolved_at=? WHERE id=?",
                (choice, now, conflict_id),
            )
            row = db.execute(
                "SELECT * FROM local_sync_conflicts WHERE id=?", (conflict_id,)
            ).fetchone()
            return self._decode_conflict(dict(row))

    def _resolve_grade_collision(self, conflict: dict, choice: str) -> dict:
        """Keep both decisions and their audit snapshots; select one explicitly.

        Only the unconfirmed local revision receives a new sequence number. Its
        UUID, scores, feedback, reviewer, reason and timestamp remain unchanged.
        The pre-reconciliation sequence remains in the retained conflict payload.
        """
        if choice not in ("local", "remote"):
            raise ValueError(
                "Choose local or remote, then append a teacher correction if needed."
            )
        local, remote = conflict["local_data"], conflict["remote_data"]
        sid = remote["submission_ref"]
        with self.write() as db:
            current = db.execute(
                "SELECT * FROM local_grading_revisions WHERE id=?", (local["id"],)
            ).fetchone()
            if current is None or current["sync_status"] != "pending":
                raise ValueError(
                    "Only an unconfirmed local grade can be reconciled automatically."
                )
            parent = db.execute(
                "SELECT * FROM local_sync_conflicts "
                "WHERE table_name='submissions' AND entity_id=? "
                "AND status='open' AND conflict_type='grading_revision_collision'",
                (sid,),
            ).fetchone()
            if parent is None:
                raise ValueError(
                    "Refresh synchronization to fetch the conflicting submission first."
                )
            remote_sub = json.loads(parent["remote_json"])
            next_number = db.execute(
                "SELECT MAX(revision_number)+1 FROM local_grading_revisions "
                "WHERE submission_ref=?",
                (sid,),
            ).fetchone()[0]
            db.execute(
                "UPDATE local_grading_revisions SET revision_number=? WHERE id=?",
                (next_number, local["id"]),
            )
            self._apply_remote_db(db, "grading_revisions", remote)
            chosen = local if choice == "local" else remote
            local_sub = db.execute(
                "SELECT revision FROM local_submissions WHERE id=?", (sid,)
            ).fetchone()
            revision = max(int(local_sub[0]), int(remote_sub["revision"])) + 1
            db.execute(
                "UPDATE local_submissions SET active_grading_revision_ref=?,"
                "grading_status=?,revision=?,sync_status='pending' WHERE id=?",
                (
                    chosen["id"],
                    "final" if chosen.get("finalized_at") else "needs_review",
                    revision,
                    sid,
                ),
            )
            self._remember_base(db, "submissions", remote_sub)
            db.execute(
                "UPDATE local_sync_conflicts SET status='resolved',"
                "resolution_choice=?,resolved_at=? WHERE id IN (?,?)",
                (choice, _now_iso(), conflict["id"], parent["id"]),
            )
            result = dict(
                db.execute(
                    "SELECT * FROM local_sync_conflicts WHERE id=?", (conflict["id"],)
                ).fetchone()
            )
            return self._decode_conflict(result)


def _sqlite_value(key: str, value: Any) -> Any:
    if key.endswith("_json") and not isinstance(value, str):
        return _json_dumps(value)
    return int(value) if isinstance(value, bool) else value


def _row_differs(
    table_name: str, local: dict[str, Any], remote: dict[str, Any]
) -> bool:
    for key in MUTABLE_FIELDS.get(table_name, ()):
        lv, rv = local.get(key), remote.get(key)
        if key.endswith("_at"):
            lv = datetime.fromisoformat(lv.replace("Z", "+00:00")) if lv else None
            rv = datetime.fromisoformat(rv.replace("Z", "+00:00")) if rv else None
        if key in ("archived", "needs_review"):
            lv, rv = bool(lv), bool(rv)
        if lv != rv:
            return True
    return False
