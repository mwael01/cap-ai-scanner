"""Supabase PostgREST & Storage helper respecting revision history."""

from __future__ import annotations

from typing import Any

import httpx


class SupabaseBackendError(RuntimeError):
    """Raised on Supabase transport or optimistic-revision errors."""


class SupabaseBackendClient:
    """Persistent httpx client for reading crops and appending grading revisions."""

    def __init__(
        self,
        url: str,
        anon_key: str,
        *,
        bucket: str = "exam-scans",
        timeout_s: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.bucket = bucket
        self._client = httpx.Client(
            base_url=self.url,
            timeout=timeout_s,
            transport=transport,
            headers={
                "apikey": anon_key,
                "Authorization": f"Bearer {anon_key}",
            },
        )

    def close(self) -> None:
        self._client.close()

    def _get_one(self, table: str, filters: dict[str, str]) -> dict[str, Any] | None:
        res = self._client.get(
            f"/rest/v1/{table}",
            params={**filters, "select": "*", "limit": "1"},
        )
        if res.status_code >= 400:
            raise SupabaseBackendError(
                f"GET {table} failed ({res.status_code}): {res.text}"
            )
        rows = res.json()
        return rows[0] if rows else None

    def get_submission(self, submission_id: str) -> dict[str, Any]:
        row = self._get_one("submissions", {"id": f"eq.{submission_id}"})
        if row is None:
            raise KeyError(f"Submission {submission_id} not found in Supabase.")
        return row

    def get_exam(self, exam_id: str) -> dict[str, Any]:
        row = self._get_one("exams", {"id": f"eq.{exam_id}"})
        if row is None:
            raise KeyError(f"Exam {exam_id} not found in Supabase.")
        return row

    def get_grading_revisions(self, submission_id: str) -> list[dict[str, Any]]:
        res = self._client.get(
            "/rest/v1/grading_revisions",
            params={
                "submission_ref": f"eq.{submission_id}",
                "select": "*",
                "order": "revision_number.asc",
            },
        )
        if res.status_code >= 400:
            raise SupabaseBackendError(
                f"GET grading_revisions failed ({res.status_code}): {res.text}"
            )
        return list(res.json())

    def get_submission_images(self, submission_id: str) -> list[dict[str, Any]]:
        res = self._client.get(
            "/rest/v1/submission_images",
            params={"submission_id": f"eq.{submission_id}", "select": "*"},
        )
        if res.status_code >= 400:
            raise SupabaseBackendError(
                f"GET submission_images failed ({res.status_code}): {res.text}"
            )
        return list(res.json())

    def download_image(self, storage_path: str) -> bytes:
        clean = storage_path.lstrip("/")
        res = self._client.get(f"/storage/v1/object/public/{self.bucket}/{clean}")
        if res.status_code >= 400:
            raise SupabaseBackendError(
                f"Download crop {clean} failed ({res.status_code}): {res.text}"
            )
        return res.content

    def insert_grading_revision(self, row: dict[str, Any]) -> dict[str, Any]:
        res = self._client.post(
            "/rest/v1/grading_revisions",
            json=row,
            headers={"Prefer": "return=representation"},
        )
        if res.status_code >= 400:
            raise SupabaseBackendError(
                f"Insert grading_revision failed ({res.status_code}): {res.text}"
            )
        data = res.json()
        return data[0] if isinstance(data, list) and data else row

    def update_submission_revision(
        self,
        submission_id: str,
        *,
        expected_revision: int,
        active_grading_revision_ref: str,
        grading_status: str,
        needs_review: bool,
    ) -> dict[str, Any]:
        res = self._client.patch(
            "/rest/v1/submissions",
            params={
                "id": f"eq.{submission_id}",
                "revision": f"eq.{expected_revision}",
            },
            json={
                "active_grading_revision_ref": active_grading_revision_ref,
                "grading_status": grading_status,
                "needs_review": needs_review,
                "revision": expected_revision + 1,
            },
            headers={"Prefer": "return=representation"},
        )
        if res.status_code >= 400:
            raise SupabaseBackendError(
                f"Update submission failed ({res.status_code}): {res.text}"
            )
        rows = res.json()
        if not rows:
            raise SupabaseBackendError(
                f"Optimistic revision conflict on submission {submission_id} "
                f"(expected revision {expected_revision})."
            )
        return rows[0]
