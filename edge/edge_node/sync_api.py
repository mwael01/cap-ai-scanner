"""HTTP endpoints for Supabase sync status, manual trigger, and conflict resolution."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

sync_router = APIRouter(prefix="/sync", tags=["sync"])


class ConflictResolveRequest(BaseModel):
    choice: Literal["local", "remote", "edited"]
    edited_payload: dict[str, Any] | None = None


@sync_router.get("/status")
def sync_status(request: Request) -> JSONResponse:
    worker = request.app.state.sync_worker
    return JSONResponse(worker.status(), headers={"Cache-Control": "no-store"})


@sync_router.post("/run")
def sync_run(request: Request) -> JSONResponse:
    worker = request.app.state.sync_worker
    result = worker.sync_once()
    status_code = 200 if result.get("ok") else 503
    return JSONResponse(
        result, status_code=status_code, headers={"Cache-Control": "no-store"}
    )


@sync_router.get("/conflicts")
def list_conflicts(
    request: Request,
    status: Literal["open", "resolved", "all"] = Query("open"),
) -> JSONResponse:
    store = request.app.state.store
    filter_status = None if status == "all" else status
    items = store.list_conflicts(status=filter_status)
    return JSONResponse(
        {"items": items, "count": len(items)},
        headers={"Cache-Control": "no-store"},
    )


@sync_router.post("/conflicts/{conflict_id}/resolve")
def resolve_conflict(
    request: Request,
    conflict_id: str,
    body: ConflictResolveRequest,
) -> JSONResponse:
    store = request.app.state.store
    try:
        resolved = store.resolve_conflict(
            conflict_id, body.choice, edited_payload=body.edited_payload
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return JSONResponse(resolved, headers={"Cache-Control": "no-store"})
