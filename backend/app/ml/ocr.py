"""Handwriting OCR wrapper using TrOCR-small ONNX (onnxruntime + transformers)."""

from __future__ import annotations

import base64
import json
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np
from loguru import logger
from PIL import Image

from app.ml.line_segmenter import segment_lines


def restore(part: dict, source: bytes) -> bytes:
    view = memoryview(source)
    model = b"".join(
        chunk
        for literal, start, size in part["chunks"]
        for chunk in (base64.b64decode(literal), view[start : start + size])
    )
    if sha256(model).hexdigest() != part["sha256"]:
        raise ValueError("Invalid decoder plan")
    return model


@dataclass(frozen=True)
class OCRResult:
    """Aggregated OCR output for a single handwritten question crop."""

    text: str
    confidence: float
    line_count: int
    lines: list[str]
    ocr_ms: float
    backend: str


class HandwritingOCR:
    """Extracts English text from short-answer and multi-line essay crops."""

    parallel_decode: Callable[[list[np.ndarray]], list[tuple[str, float]]] | None = None

    def _draft_lines(self, lines: list[np.ndarray]) -> list[tuple[str, float]]:
        """Decode every original line once, in reading order, even after fallback."""
        if self.parallel_decode is None or len(lines) < 3:
            return [self._greedy_decode_onnx(line) for line in lines]
        split = (len(lines) + 1) // 2
        with ThreadPoolExecutor(max_workers=1) as pool:
            tail = pool.submit(self.parallel_decode, lines[split:])
            first = [self._greedy_decode_onnx(line) for line in lines[:split]]
            try:
                rest = tail.result()
                if len(rest) != len(lines) - split:
                    raise ValueError("Incomplete transcription")
            except Exception:
                logger.warning("Line worker unavailable, decoding locally")
                rest = [self._greedy_decode_onnx(line) for line in lines[split:]]
            return first + rest

    def __init__(
        self,
        *,
        model_id: str,
        model_dir: Path,
        mock_mode: bool = False,
    ) -> None:
        self.model_id = model_id
        self.model_dir = model_dir
        self.mock_mode = mock_mode
        self._processor = None
        self._encoder = None
        self._decoder = None
        self._projection = None
        self._decoder_tokens: tuple[int, tuple[int, ...]] | None = None
        self._backend = "mock" if mock_mode else "uninitialized"

    @property
    def backend_name(self) -> str:
        return self._backend

    def load(self, *, weights: dict[str, bytes] | None = None) -> None:
        """Load ONNX TrOCR encoder/decoder sessions if exported weights exist."""
        if self.mock_mode:
            self._backend = "mock"
            return
        if self._encoder is not None and self._decoder is not None:
            return
        enc_path = self.model_dir / "encoder_model.onnx"
        dec_path = self.model_dir / "decoder_model.onnx"
        if weights is None and (not enc_path.exists() or not dec_path.exists()):
            logger.warning(
                f"TrOCR ONNX weights not found in {self.model_dir}; "
                "falling back to mock OCR mode."
            )
            self._backend = "mock-fallback"
            self.mock_mode = True
            return
        try:
            import onnxruntime as ort
            from transformers import TrOCRProcessor

            self._processor = TrOCRProcessor.from_pretrained(str(self.model_dir))
            generation_path = self.model_dir / "generation_config.json"
            if generation_path.is_file():
                generation = json.loads(generation_path.read_text(encoding="utf-8"))
                start = generation.get("decoder_start_token_id")
                eos = generation.get("eos_token_id")
                eos_ids = eos if isinstance(eos, list) else [eos]
                if (
                    type(start) is int
                    and eos_ids
                    and all(type(i) is int for i in eos_ids)
                ):
                    self._decoder_tokens = start, tuple(eos_ids)
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1
            encoder = (
                weights.pop(enc_path.name) if weights is not None else str(enc_path)
            )
            enc_plan = self.model_dir / "encoder-plan.json"
            if isinstance(encoder, bytes) and enc_plan.is_file():
                plan = json.loads(enc_plan.read_text())
                if sha256(encoder).hexdigest() != plan["source"]:
                    raise ValueError("Encoder does not match inference plan")
                encoder = restore(plan["encoder"], encoder)
            self._encoder = ort.InferenceSession(
                encoder,
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            decoder = (
                weights.pop(dec_path.name) if weights is not None else str(dec_path)
            )
            plan_path = self.model_dir / "decoder-plan.json"
            if isinstance(decoder, bytes) and plan_path.is_file():
                plan = json.loads(plan_path.read_text())
                if sha256(decoder).hexdigest() != plan["source"]:
                    raise ValueError("Decoder does not match inference plan")
                self._projection = ort.InferenceSession(
                    restore(plan["pre"], decoder),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
                decoder = restore(plan["step"], decoder)
            self._decoder = ort.InferenceSession(
                decoder,
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            self._backend = "trocr-onnx"
            logger.info(f"Loaded TrOCR ONNX sessions from {self.model_dir}")
        except Exception as exc:
            logger.warning(
                f"TrOCR ONNX load failed ({exc}); falling back to mock OCR mode."
            )
            self._backend = "mock-fallback"
            self.mock_mode = True

    def _greedy_decode_onnx(self, line_bgr: np.ndarray) -> tuple[str, float]:
        assert self._processor is not None
        assert self._encoder is not None
        assert self._decoder is not None

        rgb = cv2.cvtColor(line_bgr, cv2.COLOR_BGR2RGB)
        pil_img = Image.fromarray(rgb)
        pixel_values = self._processor(
            images=pil_img, return_tensors="np"
        ).pixel_values.astype(np.float32)

        enc_input_name = self._encoder.get_inputs()[0].name
        encoder_hidden = self._encoder.run(None, {enc_input_name: pixel_values})[0]

        tok = self._processor.tokenizer
        start_id, eos_ids = self._decoder_tokens or (
            tok.cls_token_id if tok.cls_token_id is not None else 0,
            (tok.sep_token_id if tok.sep_token_id is not None else 2,),
        )

        generated: list[int] = [int(start_id)]
        probs: list[float] = []
        dec_input_names = {inp.name for inp in self._decoder.get_inputs()}

        dec_inputs = {"encoder_hidden_states": encoder_hidden}
        if self._projection is not None:
            values = self._projection.run(None, dec_inputs)
            dec_inputs = {
                out.name: value
                for out, value in zip(
                    self._projection.get_outputs(), values, strict=True
                )
            }
        if "encoder_attention_mask" in dec_input_names:
            dec_inputs["encoder_attention_mask"] = np.ones(
                encoder_hidden.shape[:2], dtype=np.int64
            )
        for _ in range(64):
            dec_inputs["input_ids"] = np.array([generated], dtype=np.int64)
            logits = self._decoder.run(None, dec_inputs)[0][0, -1, :]
            shifted = logits - np.max(logits)
            exp_logits = np.exp(shifted)
            softmax = exp_logits / np.sum(exp_logits)
            next_id = int(np.argmax(softmax))
            probs.append(float(softmax[next_id]))
            generated.append(next_id)
            if next_id in eos_ids:
                break

        text = tok.decode(generated, skip_special_tokens=True).strip()
        conf = float(sum(probs) / len(probs)) if probs else 0.0
        return text, min(1.0, max(0.0, conf))

    def transcribe_crop(
        self,
        image_bytes: bytes,
        *,
        mock_text: str | None = None,
        fast_draft: bool = False,
    ) -> OCRResult:
        """Segment a crop into lines and transcribe each line."""
        t0 = time.perf_counter()
        lines_bgr = segment_lines(image_bytes)
        if not lines_bgr:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            return OCRResult(
                text="",
                confidence=1.0,
                line_count=0,
                lines=[],
                ocr_ms=elapsed,
                backend=self._backend,
            )

        if self.mock_mode or self._encoder is None:
            if not self.mock_mode:
                self.load()
            if self.mock_mode or self._encoder is None:
                text = (
                    mock_text.strip()
                    if mock_text is not None
                    else f"[mock ocr: {len(lines_bgr)} line(s) detected]"
                )
                split_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
                elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
                return OCRResult(
                    text=text,
                    confidence=0.92 if text else 1.0,
                    line_count=len(lines_bgr),
                    lines=split_lines or ([text] if text else []),
                    ocr_ms=elapsed,
                    backend=self._backend,
                )

        # A second projection can reveal faint pencil lines. Never replace
        # the primary segmentation with fewer lines.
        faint = segment_lines(image_bytes, threshold_offset=7)
        recovered = len(faint) > len(lines_bgr)
        if recovered:
            lines_bgr = faint
        transcribed: list[str] = []
        confidences: list[float] = []
        draft = self._draft_lines(lines_bgr) if fast_draft else None
        for index, line_bgr in enumerate(lines_bgr):
            decoded, conf = (
                draft[index]
                if draft is not None
                else self._greedy_decode_onnx(line_bgr)
            )
            if not fast_draft and conf < 0.95:
                options = [(decoded, conf)]
                if not recovered:
                    gray = cv2.cvtColor(line_bgr, cv2.COLOR_BGR2GRAY)
                    background = cv2.GaussianBlur(gray, (0, 0), 12)
                    ink = cv2.subtract(background, gray)
                    enhanced = 255 - cv2.convertScaleAbs(
                        ink, alpha=150 / max(20, np.percentile(ink, 99))
                    )
                    options.append(
                        self._greedy_decode_onnx(
                            cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR)
                        )
                    )
                    options.append(
                        self._greedy_decode_onnx(
                            cv2.copyMakeBorder(
                                line_bgr, 8, 8, 0, 0, cv2.BORDER_REPLICATE
                            )
                        )
                    )
                if len(faint) == len(lines_bgr):
                    other = faint[index]
                    alternate = (
                        (decoded, conf)
                        if np.array_equal(other, line_bgr)
                        else self._greedy_decode_onnx(other)
                    )
                    if not recovered and not np.array_equal(other, line_bgr):
                        options.append(alternate)
                    if alternate[1] < 0.92:
                        options.append(
                            self._greedy_decode_onnx(
                                cv2.copyMakeBorder(
                                    other, 5, 5, 0, 0, cv2.BORDER_REPLICATE
                                )
                            )
                        )
                # Prefer visually confident readings close to the consensus
                # length. No model answer or marking key enters OCR.
                median = max(1.0, float(np.median([len(t) for t, _ in options])))
                decoded, conf = max(
                    options,
                    key=lambda item: (
                        item[1] - 0.2 * abs(len(item[0]) - median) / median
                    ),
                )
            if decoded:
                transcribed.append(decoded)
                confidences.append(conf)

        full_text = " ".join(transcribed).strip()
        # Greedy TrOCR can repeat the last word as a line ends.
        full_text = re.sub(r"\b([a-z]{2,})(?:\s+\1)+\b", r"\1", full_text, flags=re.I)
        avg_conf = round(sum(confidences) / len(confidences), 4) if confidences else 0.0
        elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
        return OCRResult(
            text=full_text,
            confidence=avg_conf,
            line_count=len(lines_bgr),
            lines=transcribed,
            ocr_ms=elapsed,
            backend=self._backend,
        )
