"""Handwriting OCR wrapper using TrOCR-small ONNX (onnxruntime + transformers)."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from loguru import logger
from PIL import Image

from app.ml.line_segmenter import segment_lines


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
        self._decoder_tokens: tuple[int, tuple[int, ...]] | None = None
        self._backend = "mock" if mock_mode else "uninitialized"

    @property
    def backend_name(self) -> str:
        return self._backend

    def load(self) -> None:
        """Load ONNX TrOCR encoder/decoder sessions if exported weights exist."""
        if self.mock_mode:
            self._backend = "mock"
            return
        if self._encoder is not None and self._decoder is not None:
            return
        enc_path = self.model_dir / "encoder_model.onnx"
        dec_path = self.model_dir / "decoder_model.onnx"
        if not enc_path.exists() or not dec_path.exists():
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
            self._encoder = ort.InferenceSession(
                str(enc_path), providers=["CPUExecutionProvider"]
            )
            self._decoder = ort.InferenceSession(
                str(dec_path), providers=["CPUExecutionProvider"]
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

        for _ in range(64):
            dec_inputs: dict[str, np.ndarray] = {
                "input_ids": np.array([generated], dtype=np.int64),
                "encoder_hidden_states": encoder_hidden,
            }
            if "encoder_attention_mask" in dec_input_names:
                dec_inputs["encoder_attention_mask"] = np.ones(
                    encoder_hidden.shape[:2], dtype=np.int64
                )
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

        transcribed: list[str] = []
        confidences: list[float] = []
        for line_bgr in lines_bgr:
            decoded, conf = self._greedy_decode_onnx(line_bgr)
            if decoded:
                transcribed.append(decoded)
                confidences.append(conf)

        full_text = " ".join(transcribed).strip()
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
