"""Outbound-only dashboard relay over the existing public Supabase bucket.

This deliberately accepts only named exam operations, never arbitrary URLs,
filesystem paths, commands or GPIO configuration. A SQLite execution ledger
prevents replaying a capture after a timeout or process restart.
"""

import hashlib
import json
import re
import threading
from datetime import UTC, datetime
from typing import Literal

import httpx
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from edge_node.config import Settings
from edge_node.local_store import LocalStore
from edge_node.supabase_client import SupabaseClient
from edge_node.sync_worker import SyncWorker

HEX_ID = re.compile(r"^[0-9a-f]{32}$")


class RemoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    operation: Literal[
        "prepare_paper",
        "export_pdf",
        "change_paper_key",
        "upload_scan",
        "capture",
        "paper_attempts",
        "sync",
        "sync_conflicts",
        "resolve_conflict",
    ]
    expires_at: datetime
    payload: dict = Field(default_factory=dict)


class CloudBridge:
    def __init__(
        self,
        store: LocalStore,
        settings: Settings,
        worker: SyncWorker,
        *,
        client: SupabaseClient | None = None,
        local_client: httpx.Client | None = None,
    ) -> None:
        self.store, self.settings, self.worker = store, settings, worker
        self.client = client
        self.local = local_client
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_error: str | None = None
        self.prefix = f"remote/{settings.scanner_id}"
        self._offset = 0

    def start(self) -> None:
        if not (
            self.settings.cloud_bridge_enabled
            and self.settings.sync_enabled
            and self.worker.is_configured()
        ):
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="dashboard_cloud_relay"
        )
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        # Do not close a client beneath an in-flight durable request.
        if not self._thread or not self._thread.is_alive():
            if self.client:
                self.client.close()
            if self.local:
                self.local.close()

    def _loop(self) -> None:
        # Uvicorn must finish startup before making local requests.
        while not self._stop.wait(self.settings.cloud_bridge_interval_s):
            try:
                self.tick()
                self.last_error = None
            except Exception as exc:
                self.last_error = str(exc)
                logger.warning("Dashboard relay: {}", exc)

    def tick(self) -> None:
        if self.client is None:
            self.client = SupabaseClient(
                self.settings.supabase_url or "",
                self.settings.supabase_anon_key or "",
                bucket=self.settings.supabase_bucket,
                timeout_s=self.settings.sync_timeout_s,
            )
        if self.local is None:
            self.local = httpx.Client(
                base_url=f"http://127.0.0.1:{self.settings.port}",
                timeout=120,
                trust_env=False,
            )
        health = self.local.get("/health").json()
        heartbeat = {
            "scanner_id": self.settings.scanner_id,
            "updated_at": datetime.now(UTC).isoformat(),
            "camera_available": health.get("camera_available"),
            "sync": self.worker.status(),
            "paper_attempts": self.store.paper_attempts(),
            "relay_error": self.last_error,
        }
        self.client.upload_object(
            f"{self.prefix}/status.json",
            json.dumps(heartbeat).encode(),
            "application/json",
        )
        # Rotate through pages so completed requests never starve older queued work.
        items = self.client.list_objects(f"{self.prefix}/requests", self._offset)
        self._offset = self._offset + len(items) if len(items) == 100 else 0
        executed = 0
        for item in items:
            name = str(item.get("name", ""))
            uid = name.removesuffix(".json")
            if not name.endswith(".json") or not HEX_ID.fullmatch(uid):
                continue
            saved = self.store.remote_request(uid)
            if saved and saved["published"]:
                continue
            if saved is None:
                # A restored/older local DB must also respect completed cloud
                # requests. Never re-execute them when rolling out a release.
                completed = self.client.list_objects(
                    f"{self.prefix}/results", search=name
                )
                if any(entry.get("name") == name for entry in completed):
                    result = json.loads(
                        self.client.download_object(
                            f"{self.prefix}/results/{name}", 1024 * 1024
                        )
                    )
                    if result.get("id") != uid:
                        raise ValueError("Completed request ID does not match")
                    self.store.claim_remote_request(uid, "cloud-completed")
                    self.store.finish_remote_request(uid, result)
                    self.store.publish_remote_request(uid)
                    continue
                if executed >= 3:
                    self._offset = 0
                    break
                raw = self.client.download_object(
                    f"{self.prefix}/requests/{name}", 128 * 1024
                )
                fingerprint = hashlib.sha256(raw).hexdigest()
                if not self.store.claim_remote_request(uid, fingerprint):
                    continue
                executed += 1
                try:
                    request = RemoteRequest.model_validate_json(raw)
                    if request.id != uid:
                        raise ValueError("Request filename does not match its ID")
                    deadline = request.expires_at
                    if (
                        deadline.tzinfo is None
                        or not 0 < (deadline - datetime.now(UTC)).total_seconds() <= 600
                    ):
                        raise ValueError(
                            "Request expired or has an invalid deadline; "
                            "submit a new request"
                        )
                    # Refresh the cloud roster/keys before each teacher action.
                    synced = self.worker.sync_once()
                    if not synced["ok"]:
                        raise ValueError(
                            "Scanner metadata is not synchronized: "
                            + str(synced.get("error"))
                        )
                    if request.expires_at <= datetime.now(UTC):
                        raise ValueError("Request expired while synchronizing metadata")
                    result = {"id": uid, "ok": True, "data": self.execute(request)}
                except Exception as exc:
                    result = {"id": uid, "ok": False, "error": str(exc)}
                self.store.finish_remote_request(uid, result)
                saved = self.store.remote_request(uid)
            if saved["state"] == "running":
                # The previous process may have captured/saved before interruption.
                # Require explicit review/resubmission, never silently scan twice.
                self.store.finish_remote_request(
                    uid,
                    {
                        "id": uid,
                        "ok": False,
                        "error": (
                            "Scanner restarted during this request. "
                            "Check saved exams/submissions before resubmitting."
                        ),
                    },
                )
                saved = self.store.remote_request(uid)
            self.client.upload_object(
                f"{self.prefix}/results/{name}",
                saved["result_json"].encode(),
                "application/json",
            )
            self.store.publish_remote_request(uid)

    def execute(self, request: RemoteRequest) -> dict:
        payload = request.payload
        op = request.operation
        if op == "sync_conflicts":
            return {"items": self.store.list_conflicts()}
        if op == "resolve_conflict":
            uid = str(payload.get("conflict_id", ""))
            if not HEX_ID.fullmatch(uid):
                raise ValueError("Invalid conflict ID")
            response = self.local.post(
                f"/sync/conflicts/{uid}/resolve",
                json={
                    "choice": payload.get("choice"),
                    "edited_payload": payload.get("edited_payload"),
                },
            )
            if response.is_error:
                raise ValueError(response.text[:1500])
            synced = self.worker.sync_once()
            return {"resolved": response.json(), "cloud_synced": synced["ok"]}
        if op == "sync":
            return self.worker.status()
        if op == "paper_attempts":
            return {"items": self.store.paper_attempts()}
        if op == "prepare_paper":
            response = self.local.post("/papers/local", json=payload)
        else:
            exam_id = str(payload.get("exam_id", ""))
            if not HEX_ID.fullmatch(exam_id):
                raise ValueError("Choose a saved exam first")
            if op == "export_pdf":
                response = self.local.post(
                    f"/papers/local/{exam_id}/pdf",
                    json={"student_refs": payload.get("student_refs", [])},
                )
            elif op == "change_paper_key":
                response = self.local.post(
                    f"/papers/local/{exam_id}/answer-key",
                    json={k: v for k, v in payload.items() if k != "exam_id"},
                )
            elif op == "upload_scan":
                # The object path is derived from this request, not a supplied URL.
                data = self.client.download_object(
                    f"{self.prefix}/uploads/{request.id}.jpg", 10 * 1024 * 1024
                )
                response = self.local.post(
                    "/api/scan/upload",
                    params={"exam_id": exam_id},
                    content=data,
                    headers={"Content-Type": "image/jpeg"},
                )
            elif op == "capture":
                response = self.local.post("/grade", json={"exam_id": exam_id})
            else:
                raise ValueError("Unsupported operation")
        if response.is_error:
            raise ValueError(
                f"Scanner HTTP {response.status_code}: {response.text[:1500]}"
            )
        if op == "export_pdf":
            path = response.headers["X-Storage-Path"]
            self.client.upload_object(path, response.content, "application/pdf")
            # The local PDF outbox will safely confirm this same object on sync.
            result = {
                "storage_path": path,
                "pages": int(response.headers["X-Paper-Pages"]),
            }
        else:
            result = response.json()
        synced = self.worker.sync_once()
        # A saved local scan remains successful if uploading its result is queued.
        return {
            **result,
            "cloud_synced": bool(synced.get("ok")),
            "sync_error": synced.get("error"),
        }
