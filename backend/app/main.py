"""FastAPI application factory and lifespan for Hugging Face Spaces."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.scoring import router as scoring_router
from app.config import Settings
from app.db.supabase import SupabaseBackendClient
from app.ml.grader import SemanticRubricGrader
from app.ml.ocr import HandwritingOCR


def create_app(
    settings: Settings | None = None,
    *,
    supabase_client: SupabaseBackendClient | None = None,
) -> FastAPI:
    cfg = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        ocr = HandwritingOCR(
            model_id=cfg.ocr_model_id,
            model_dir=cfg.ocr_model_dir,
            mock_mode=cfg.mock_models,
        )
        grader = SemanticRubricGrader(
            model_id=cfg.grader_model_id,
            model_dir=cfg.grader_model_dir,
            fuzzy_threshold=cfg.fuzzy_keyword_threshold,
            mock_mode=cfg.mock_models,
        )
        supa = supabase_client
        if supa is None and cfg.supabase_url and cfg.supabase_anon_key:
            supa = SupabaseBackendClient(
                cfg.supabase_url,
                cfg.supabase_anon_key,
                bucket=cfg.supabase_bucket,
                timeout_s=cfg.supabase_timeout_s,
            )

        app.state.settings = cfg
        app.state.ocr = ocr
        app.state.grader = grader
        app.state.supabase = supa
        try:
            yield
        finally:
            if supa is not None:
                supa.close()

    app = FastAPI(
        title="cap-ai-scanner Heavy AI Microservice",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(scoring_router)
    return app


app = create_app()
