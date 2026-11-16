"""Verify downloaded multi-page PDFs through virtual camera JPEGs and HTTP grading.

Creates clearly labeled verification students/exam; never edits existing records.
Use an isolated service/database for repeatable acceptance and timing evidence.
"""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import zlib
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
from fastapi import FastAPI

try:
    import httpx
except ModuleNotFoundError:
    # Older Pi releases carry the Starlette test client's compatible successor.
    import httpx2 as httpx

from edge_node.grading import jpeg
from edge_node.layout import Template
from edge_node.sheets import usb_camera_frame
from edge_node.student_identity import read_identity

ROOT = Path(__file__).resolve().parents[2]


def verification_app() -> FastAPI:
    """Uvicorn factory for an isolated virtual camera with no GPIO/SPI access."""
    from edge_node.api import create_app
    from edge_node.config import Settings

    return create_app(
        Settings(
            _env_file=None,
            mock_camera=True,
            sync_enabled=False,
            auto_capture_enabled=False,
            display_enabled=False,
        ),
        hardware_outputs=False,
    )


def downloaded_pages(pdf: Path, template: Template) -> tuple[list[np.ndarray], str]:
    if shutil.which("pdftoppm"):
        prefix = pdf.with_suffix("")
        subprocess.run(
            [
                "pdftoppm",
                "-gray",
                "-scale-to-x",
                str(template.width),
                "-scale-to-y",
                str(template.height),
                "-png",
                str(pdf),
                str(prefix),
            ],
            check=True,
            capture_output=True,
        )
        return [
            cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            for path in sorted(pdf.parent.glob(f"{prefix.name}-*.png"))
        ], "poppler_rendered_pdf"
    # Pi fallback: extract our PDF's lossless page image streams without a PDF
    # rendering dependency. This does NOT verify a third-party printer/renderer.
    data = pdf.read_bytes()
    pages = []
    for match in re.finditer(rb"/Subtype /Image[^>]+/Length (\d+)>>\nstream\n", data):
        count = int(match.group(1))
        pixels = zlib.decompress(data[match.end() : match.end() + count])
        pages.append(
            np.frombuffer(pixels, np.uint8)
            .reshape(template.height, template.width)
            .copy()
        )
    return pages, "lossless_pdf_image_extraction"


def verify(url: str, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    run = uuid4().hex[:10]
    with httpx.Client(base_url=url.rstrip("/"), timeout=120) as client:

        def get(path: str) -> dict:
            response = client.get(path)
            response.raise_for_status()
            return response.json()

        def post(path: str, body: dict) -> dict:
            response = client.post(path, json=body)
            response.raise_for_status()
            return response.json()

        students = [
            post(
                "/students/local",
                {
                    "student_code": f"VIRTUAL-{run}-{i}",
                    "name": name,
                },
            )
            for i, name in enumerate(
                ("VIRTUAL أحمد محمد / Ahmed", "VIRTUAL Student Two")
            )
        ]
        definition = json.loads(
            (ROOT / "templates/exams/virtual-science.json").read_text()
        )
        definition["title"] = f"VIRTUAL PDF acceptance {run}"
        exam = post("/papers/local", definition)
        template = Template.model_validate(exam["template"])
        response = client.post(
            f"/papers/local/{exam['id']}/pdf",
            json={
                "student_refs": [s["id"] for s in students],
            },
        )
        response.raise_for_status()
        pdf = output / "virtual-student-exams.pdf"
        pdf.write_bytes(response.content)
        pages, rasterizer = downloaded_pages(pdf, template)
        assert len(pages) == 4, f"Expected four PDF pages, got {len(pages)}"
        fixtures, attempts = [], []
        for index, pixels in enumerate(pages):
            identity = read_identity(pixels, template)
            assert identity["status"] == "candidate", identity
            student_index = index // template.page_count
            assert identity["student_ref"] == students[student_index]["id"]
            metadata = identity["paper"]
            assert metadata["exam_id"] == exam["id"]
            if index % template.page_count == 0:
                attempts.append(metadata["attempt_id"])
            assert metadata["attempt_id"] == attempts[student_index]
            page = index % template.page_count + 1
            assert metadata["page"] == page
            for question in template.questions:
                if question.page != page:
                    continue
                answer = exam["answer_key"][question.id]
                if student_index == 0 and question.id in ("q4", "q6"):
                    answer = "A" if question.id == "q4" else "T"
                option = next(o for o in question.options if o.label == answer)
                b = option.outline
                cv2.circle(pixels, (b.x + 21, b.y + 21), 15, 20, -1, cv2.LINE_AA)
            frame = jpeg(usb_camera_frame(pixels, skewed=bool(index % 2)))
            path = output / f"virtual-student{student_index + 1}-page{page}.jpg"
            path.write_bytes(frame)
            fixtures.append(frame)
        scans = []
        # Interleaved students, reversed first student's pages, plus a repeat.
        for index in (1, 2, 1, 0, 3):
            response = client.post(
                "/api/scan/upload",
                params={"exam_id": exam["id"]},
                content=fixtures[index],
                headers={"Content-Type": "image/jpeg"},
            )
            response.raise_for_status()
            result = response.json()
            scans.append(
                {
                    "fixture": index,
                    "total_ms": result["total_ms"],
                    "grading_ms": result["grading"]["grading_ms"],
                    "qr_ms": result["grading"]["qr_ms"],
                    "paper_status": result["paper_status"],
                }
            )
            if len(scans) <= 3:
                assert not result["paper_status"]["complete"]
                progress = get(f"/students/local/{students[index // 2]['id']}/progress")
                assert progress["counts"]["pending"] == 1, progress
                assert progress["counts"]["missing"] == 0
        assert scans[2]["paper_status"]["duplicate"]
        verification = []
        for index, (student, attempt) in enumerate(
            zip(students, attempts, strict=True)
        ):
            progress = get(f"/students/local/{student['id']}/progress")
            expected = 62.5 if index == 0 else 100.0
            assert progress["average_percentage"] == expected, progress
            assert progress["counts"]["graded"] == 1
            assert progress["counts"]["pending"] == 0
            report = get(f"/submissions/local/{attempt}")
            assert report["grading"]["objective_score"] == (5 if index == 0 else 8)
            assert report["grading"]["objective_max_score"] == 8
            hashes = {}
            for name in (
                "page1_raw",
                "page2_raw",
                "page1_annotated",
                "page2_annotated",
            ):
                image_response = client.get(report["images"][name])
                image_response.raise_for_status()
                hashes[name] = hashlib.sha256(image_response.content).hexdigest()
                if name.endswith("annotated"):
                    (output / f"student{index + 1}-{name}.jpg").write_bytes(
                        image_response.content
                    )
            verification.append(
                {
                    "student_ref": student["id"],
                    "attempt_id": attempt,
                    "percentage": expected,
                    "image_hashes": hashes,
                }
            )
        summary = {
            "url": url,
            "exam_id": exam["id"],
            "kind": "synthetic_not_physical_accuracy",
            "rasterizer": rasterizer,
            "virtual_camera": "1920x1080 USB portrait mount, alternating perspective",
            "pdf_pages": len(pages),
            "pdf_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
            "verified_students": verification,
            "scans": scans,
            "timing_scope": (
                "uploaded virtual JPEG processing; "
                "excludes camera capture/HTTP transfer"
            ),
            "processing_p95_ms": round(
                float(np.percentile([s["total_ms"] for s in scans], 95)), 2
            ),
        }
        (output / "verification.json").write_text(json.dumps(summary, indent=2) + "\n")
        return summary


def recheck(url: str, output: Path) -> dict:
    saved = json.loads((output / "verification.json").read_text())
    with httpx.Client(base_url=url.rstrip("/"), timeout=60) as client:
        for student in saved["verified_students"]:
            response = client.get(f"/students/local/{student['student_ref']}/progress")
            response.raise_for_status()
            assert response.json()["average_percentage"] == student["percentage"]
            for name, expected in student["image_hashes"].items():
                response = client.get(f"/grade/{student['attempt_id']}/images/{name}")
                response.raise_for_status()
                assert hashlib.sha256(response.content).hexdigest() == expected
    return {"recheck": "passed", "students": len(saved["verified_students"])}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8001")
    parser.add_argument(
        "--output", type=Path, default=ROOT / "output/pdf/paper-verification"
    )
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    result = (
        recheck(args.url, args.output)
        if args.verify_only
        else verify(args.url, args.output)
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
