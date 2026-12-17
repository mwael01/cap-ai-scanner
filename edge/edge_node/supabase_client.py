"""Lightweight httpx client for Supabase PostgREST and Storage APIs."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx


class SupabaseError(RuntimeError):
    """Raised when a Supabase REST or Storage request fails."""


class RevisionConflictError(SupabaseError):
    """Raised when optimistic revision or unique-key checks fail remotely."""

    def __init__(self, message: str, remote_row: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.remote_row = remote_row


class SupabaseClient:
    """Persistent httpx-backed client for Supabase PostgREST and exam-scans."""

    def __init__(
        self,
        url: str,
        anon_key: str,
        *,
        bucket: str = "exam-scans",
        timeout_s: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.anon_key = anon_key
        self.bucket = bucket
        self._client = httpx.Client(
            base_url=self.url,
            timeout=timeout_s,
            headers={
                "apikey": anon_key,
                **(
                    {"Authorization": f"Bearer {anon_key}"}
                    if not anon_key.startswith("sb_")
                    else {}
                ),
            },
            transport=transport,
        )

    def _raise_for_error(self, response: httpx.Response, context: str) -> None:
        if response.status_code == 409:
            if '"23503"' in response.text:
                raise SupabaseError(f"{context}: HTTP 409 {response.text}")
            raise RevisionConflictError(f"{context}: HTTP 409 {response.text}")
        if response.is_error:
            raise SupabaseError(
                f"{context}: HTTP {response.status_code} {response.text}"
            )

    def fetch_all(
        self,
        table: str,
        *,
        order: str | None = None,
        updated_since: str | None = None,
        timestamp_col: str = "updated_at",
    ) -> list[dict[str, Any]]:
        """Fetch rows from a PostgREST table, optionally filtered by timestamp."""
        params: dict[str, str] = {"select": "*"}
        params["order"] = order or (
            "assignment_ref,class_ref"
            if table == "exam_assignment_classes"
            else "submission_id,name"
            if table == "submission_images"
            else "submission_id,question_id"
            if table == "submission_answers"
            else "id"
        )
        if updated_since:
            params[timestamp_col] = f"gt.{updated_since}"
        rows = []
        while True:
            params.update(limit="500", offset=str(len(rows)))
            try:
                response = self._client.get(f"/rest/v1/{table}", params=params)
            except httpx.HTTPError as exc:
                raise SupabaseError(f"GET {table} failed: {exc}") from exc
            self._raise_for_error(response, f"GET {table}")
            page = response.json()
            if not isinstance(page, list):
                raise SupabaseError(f"GET {table}: expected a JSON array")
            rows.extend(page)
            if len(page) < 500:
                return rows

    def fetch_by_field(
        self, table: str, field: str, value: Any
    ) -> list[dict[str, Any]]:
        """Fetch rows matching a single equality filter."""
        try:
            response = self._client.get(
                f"/rest/v1/{table}",
                params={"select": "*", field: f"eq.{value}"},
            )
        except httpx.HTTPError as exc:
            raise SupabaseError(
                f"GET {table}?{field}=eq.{value} failed: {exc}"
            ) from exc
        self._raise_for_error(response, f"GET {table}")
        data = response.json()
        return data if isinstance(data, list) else []

    def upsert_row(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
        """Idempotently insert or merge-duplicate a row via PostgREST."""
        try:
            response = self._client.post(
                f"/rest/v1/{table}",
                json=row,
                headers={"Prefer": "resolution=merge-duplicates,return=representation"},
            )
        except httpx.HTTPError as exc:
            raise SupabaseError(f"UPSERT {table} failed: {exc}") from exc
        self._raise_for_error(response, f"UPSERT {table}")
        rows = response.json()
        if isinstance(rows, list) and rows:
            return rows[0]
        return row

    def insert_row(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
        """Insert without replacing an existing row or concurrent teacher edit."""
        try:
            response = self._client.post(
                f"/rest/v1/{table}",
                json=row,
                headers={"Prefer": "return=representation"},
            )
        except httpx.HTTPError as exc:
            raise SupabaseError(f"INSERT {table} failed: {exc}") from exc
        self._raise_for_error(response, f"INSERT {table}")
        rows = response.json()
        return rows[0] if isinstance(rows, list) and rows else row

    def patch_row(self, table: str, entity_id: str, patch: dict[str, Any]) -> None:
        """Patch references after their dependencies have been inserted."""
        try:
            response = self._client.patch(
                f"/rest/v1/{table}",
                params={"id": f"eq.{entity_id}"},
                json=patch,
            )
        except httpx.HTTPError as exc:
            raise SupabaseError(f"PATCH {table} failed: {exc}") from exc
        self._raise_for_error(response, f"PATCH {table}")

    def update_if_revision(
        self,
        table: str,
        entity_id: str,
        expected_revision: int,
        patch: dict[str, Any],
    ) -> dict[str, Any]:
        """Update row only if remote revision matches expected_revision."""
        try:
            response = self._client.patch(
                f"/rest/v1/{table}",
                params={"id": f"eq.{entity_id}", "revision": f"eq.{expected_revision}"},
                json=patch,
                headers={"Prefer": "return=representation"},
            )
        except httpx.HTTPError as exc:
            raise SupabaseError(f"PATCH {table}/{entity_id} failed: {exc}") from exc
        self._raise_for_error(response, f"PATCH {table}/{entity_id}")
        rows = response.json()
        if isinstance(rows, list) and rows:
            return rows[0]
        existing = self.fetch_by_field(table, "id", entity_id)
        remote_row = existing[0] if existing else None
        raise RevisionConflictError(
            f"Revision mismatch on {table}/{entity_id} (expected {expected_revision})",
            remote_row=remote_row,
        )

    def update_rubric(
        self, exam_id: str, index: int, expected: int, questions: list[dict]
    ) -> None:
        """Only change the JSON definitions if the last rubric version still matches."""
        field = f"active_questions_json->{index}->>rubric_revision"
        try:
            response = self._client.patch(
                "/rest/v1/exams",
                params={
                    "id": f"eq.{exam_id}",
                    field: f"eq.{expected}" if expected else "is.null",
                },
                json={"active_questions_json": questions},
                headers={"Prefer": "return=representation"},
            )
        except httpx.HTTPError as exc:
            raise SupabaseError(f"PATCH rubric {exam_id} failed: {exc}") from exc
        self._raise_for_error(response, "PATCH exam rubric")
        if not response.json():
            raise RevisionConflictError("Concurrent rubric edit")

    def upload_image(self, storage_path: str, jpeg_bytes: bytes) -> str:
        """Idempotently upload a JPEG to the public exam-scans bucket."""
        return self.upload_object(storage_path, jpeg_bytes, "image/jpeg")

    def upload_object(self, storage_path: str, data: bytes, content_type: str) -> str:
        clean_path = storage_path.lstrip("/")
        try:
            response = self._client.post(
                f"/storage/v1/object/{self.bucket}/{quote(clean_path, safe='/')}",
                content=data,
                headers={
                    "Content-Type": content_type,
                    "x-upsert": "true",
                    "Cache-Control": "no-cache, max-age=0",
                },
            )
        except httpx.HTTPError as exc:
            raise SupabaseError(f"Upload {clean_path} failed: {exc}") from exc
        self._raise_for_error(response, f"Upload {clean_path}")
        return clean_path

    def list_objects(
        self, prefix: str, offset: int = 0, search: str = ""
    ) -> list[dict]:
        try:
            response = self._client.post(
                f"/storage/v1/object/list/{self.bucket}",
                json={
                    "prefix": prefix,
                    "limit": 100,
                    "offset": offset,
                    "search": search,
                    "sortBy": {"column": "name", "order": "asc"},
                },
            )
        except httpx.HTTPError as exc:
            raise SupabaseError(f"List storage failed: {exc}") from exc
        self._raise_for_error(response, "List storage")
        return response.json()

    def download_object(self, path: str, max_bytes: int) -> bytes:
        try:
            with self._client.stream(
                "GET", f"/storage/v1/object/{self.bucket}/{quote(path, safe='/')}"
            ) as response:
                if response.is_error:
                    response.read()
                    self._raise_for_error(response, "Download storage object")
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise SupabaseError("Storage object exceeds allowed size")
                    chunks.append(chunk)
                return b"".join(chunks)
        except httpx.HTTPError as exc:
            raise SupabaseError(f"Download storage failed: {exc}") from exc

    def close(self) -> None:
        self._client.close()
