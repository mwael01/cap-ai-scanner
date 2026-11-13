"""Lightweight httpx client for Supabase PostgREST and Storage APIs."""

from __future__ import annotations

from typing import Any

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
                "Authorization": f"Bearer {anon_key}",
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
        if order:
            params["order"] = order
        if updated_since:
            params[timestamp_col] = f"gt.{updated_since}"
        try:
            response = self._client.get(f"/rest/v1/{table}", params=params)
        except httpx.HTTPError as exc:
            raise SupabaseError(f"GET {table} failed: {exc}") from exc
        self._raise_for_error(response, f"GET {table}")
        data = response.json()
        return data if isinstance(data, list) else []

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

    def upload_image(self, storage_path: str, jpeg_bytes: bytes) -> str:
        """Idempotently upload a JPEG to the public exam-scans bucket."""
        clean_path = storage_path.lstrip("/")
        try:
            response = self._client.post(
                f"/storage/v1/object/{self.bucket}/{clean_path}",
                content=jpeg_bytes,
                headers={
                    "Content-Type": "image/jpeg",
                    "x-upsert": "true",
                },
            )
        except httpx.HTTPError as exc:
            raise SupabaseError(f"Upload {clean_path} failed: {exc}") from exc
        self._raise_for_error(response, f"Upload {clean_path}")
        return clean_path

    def close(self) -> None:
        self._client.close()
