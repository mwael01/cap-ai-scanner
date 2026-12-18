"""Private, inline-only scoring on Vercel Hobby."""

import base64
import hashlib
import json
import os
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import httpx
import numpy as np
from fastapi import FastAPI, HTTPException, Request

from app.api.schemas import ScoreHeavyRequest, ScoreHeavyResponse
from app.api.scoring import score_heavy
from app.config import Settings
from app.ml.grader import SemanticRubricGrader
from app.ml.ocr import HandwritingOCR

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
assets = Path(__file__).resolve().parents[1] / "models"
lock = threading.Lock()
ready = False
line_client = httpx.Client(
    timeout=httpx.Timeout(4.0, connect=1.0), limits=httpx.Limits(keepalive_expiry=45)
)


def decode_remote(lines: list[np.ndarray]) -> list[tuple[str, float]]:
    # Use a fixed trusted origin, never an incoming Host header. Send only
    # lossless handwriting pixels, without the student's identity or rubric.
    worker = Path(__file__).stem
    shard = {"index": 0, "ocr1": 1, "ocr2": 2}[worker]
    payload = [
        base64.b64encode(cv2.imencode(".png", line)[1]).decode("ascii")
        for line in lines
    ]
    response = httpx.post(
        f"https://cap-bio-inference.vercel.app/lines{shard}/decode",
        headers={"Authorization": "Bearer " + os.environ["SCANNER_KEY"]},
        json=payload,
        timeout=3.0,
    )
    response.raise_for_status()
    return [(str(t), float(c)) for t, c in response.json()]


def check_remote(
    lane: int, line: np.ndarray, other: np.ndarray | None, recovered: bool
) -> tuple[str, float]:
    shard = {"index": 0, "ocr1": 1, "ocr2": 2}[Path(__file__).stem] + 3 * lane

    def encode(image: np.ndarray) -> str:
        return base64.b64encode(cv2.imencode(".png", image)[1]).decode("ascii")

    response = line_client.post(
        f"https://cap-bio-inference.vercel.app/lines{shard}/check",
        headers={"Authorization": "Bearer " + os.environ["SCANNER_KEY"]},
        json={
            "line": encode(line),
            "other": None
            if other is None
            else "same"
            if np.array_equal(line, other)
            else encode(other),
            "recovered": recovered,
        },
    )
    response.raise_for_status()
    text, confidence = response.json()
    if not isinstance(text, str) or not 0 <= confidence <= 1:
        raise ValueError("Invalid line response")
    return text, confidence


def load() -> None:
    global ready
    if ready:
        return

    def download(item: tuple[str, list[str]]) -> tuple[str, bytes]:
        filename, (url, digest) = item
        response = httpx.get(url, follow_redirects=True, timeout=60)
        response.raise_for_status()
        if hashlib.sha256(response.content).hexdigest() != digest:
            raise RuntimeError("Unexpected ONNX weights")
        return filename, response.content

    line_only = Path(__file__).stem.startswith("lines")
    manifest = json.loads((assets / "manifest.json").read_text())
    if line_only:
        manifest.pop("model.onnx", None)
    with ThreadPoolExecutor(3) as pool:
        weights = dict(pool.map(download, manifest.items()))
    root = assets
    cfg = Settings(_env_file=None)
    ocr = HandwritingOCR(model_id=cfg.ocr_model_id, model_dir=root / "ocr")
    grader = SemanticRubricGrader(
        model_id=cfg.grader_model_id, model_dir=root / "grader"
    )
    ocr.load(weights=weights)
    if (
        Path(__file__).stem in ("index", "ocr1", "ocr2")
        and os.getenv("VERCEL_ENV") == "production"
    ):
        ocr.parallel_decode = decode_remote
        ocr.parallel_line = check_remote
    if not line_only:
        grader.load(weights=weights)
    if ocr.mock_mode or (not line_only and grader.mock_mode):
        raise RuntimeError("Model load failed")
    app.state.settings = cfg
    app.state.ocr = ocr
    app.state.grader = grader
    ready = True


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "models_loaded": ready}


def authorize(request: Request) -> None:
    key = os.environ.get("SCANNER_KEY")
    if not key or not secrets.compare_digest(
        request.headers.get("authorization", ""), "Bearer " + key
    ):
        raise HTTPException(401, "Scanner key required")


@app.post("/prepare")
@app.post("/lines{shard}/prepare")
@app.post("/ocr1/prepare")
@app.post("/ocr2/prepare")
def prepare(request: Request) -> dict:
    authorize(request)
    with lock:
        load()
    return health()


@app.post("/lines{shard}/check")
def check_line(request: Request, body: dict) -> tuple[str, float]:
    authorize(request)

    def image(value: str) -> np.ndarray:
        raw = base64.b64decode(value, validate=True)
        pixels = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if pixels is None:
            raise HTTPException(422, "Invalid line")
        return pixels

    line = image(body["line"])
    alt = body["other"]
    other = None if alt is None else line if alt == "same" else image(alt)
    with lock:
        load()
    return app.state.ocr.read_line(line, other, body["recovered"])


@app.post("/lines0/decode")
@app.post("/lines1/decode")
@app.post("/lines2/decode")
def decode_lines(request: Request, body: list[str]) -> list[tuple[str, float]]:
    authorize(request)
    if not 1 <= len(body) <= 16:
        raise HTTPException(422, "Invalid line count")
    with lock:
        load()
    results = []
    for encoded in body:
        raw = base64.b64decode(encoded, validate=True)
        line = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if line is None:
            raise HTTPException(422, "Invalid handwriting line")
        results.append(app.state.ocr._greedy_decode_onnx(line))
    return results


@app.post("/score-heavy")
@app.post("/ocr1/score-heavy")
@app.post("/ocr2/score-heavy")
def score(request: Request, body: ScoreHeavyRequest) -> ScoreHeavyResponse:
    authorize(request)
    if body.submission_id or any(
        not r.image_base64 or r.mock_ocr_text for r in body.rubrics
    ):
        raise HTTPException(422, "Inline crops only")
    body.finalize = False
    with lock:
        load()
    return score_heavy(request, body)
