"""Collect one physical packet per linked student from the scanner's Supabase."""

import argparse
import csv
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


def collect(
    exam: str,
    config: Path,
    output: Path,
    rubrics_path: Path,
    student_code_contains: str | None = None,
) -> dict:
    settings = {}
    for line in config.read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() in {
            "SUPABASE_URL",
            "SUPABASE_ANON_KEY",
            "SUPABASE_BUCKET",
        }:
            settings[key.strip()] = value.strip().strip("'\x22")
    root = settings["SUPABASE_URL"].rstrip("/")
    key = settings["SUPABASE_ANON_KEY"]
    bucket = quote(settings.get("SUPABASE_BUCKET", "exam-scans"), safe="")

    def get(path: str) -> bytes:
        headers = {"apikey": key}
        if key.startswith("ey"):
            headers["Authorization"] = f"Bearer {key}"
        with urlopen(Request(root + path, headers=headers), timeout=30) as response:
            return response.read()

    def rows(table: str, **filters: str) -> list:
        return json.loads(get(f"/rest/v1/{table}?{urlencode(filters)}"))

    (saved_exam,) = rows("exams", id=f"eq.{exam}", select="title,template_json")
    layout = saved_exam["template_json"]
    written = [q for q in layout["crops"] if q["kind"] in {"short_answer", "essay"}]
    rubrics = json.loads(rubrics_path.read_text(encoding="utf-8"))["written_questions"]
    question_spec = {}
    for question in written:
        (rubric,) = (
            rule
            for rule in rubrics
            if rule["prompt"] == question["prompt"]
            and rule["max_points"] == question["points"]
        )
        question_spec[question["id"]] = {
            "prompt": rubric["prompt"],
            "reference_answer": rubric["model_answer"],
            "max_points": rubric["max_points"],
            "rubric_id": rubric["question_id"],
        }
    if not question_spec:
        raise ValueError("This exam has no written questions")
    submissions = rows(
        "submissions",
        exam_id=f"eq.{exam}",
        camera_mode="in.(usb,rpicam,picamera2)",
        student_ref="not.is.null",
        demo_sample="is.null",
        order="created_at.desc,id.asc",
        select="id,student_ref,active_grading_revision_ref",
    )
    matching = None
    if student_code_contains:
        matching = {
            student["id"]
            for student in rows(
                "students", student_code=f"ilike.*{student_code_contains}*", select="id"
            )
        }
    latest = {}
    for row in submissions:
        if matching is None or row["student_ref"] in matching:
            latest.setdefault(row["student_ref"], row)
    if not latest:
        raise ValueError("No linked physical scan submissions found")
    if output.exists():
        raise ValueError(
            "Choose a new output directory to preserve previous collection"
        )
    output.mkdir(parents=True)

    items = []
    labels = []
    written_teacher_labels = 0
    for index, row in enumerate(latest.values(), 1):
        paper = f"paper-{index:03d}"
        images = {
            image["name"]: image
            for image in rows(
                "submission_images",
                submission_id=f"eq.{row['id']}",
                select="name,storage_path,sha256",
            )
        }
        for page in range(1, layout["page_count"] + 1):
            name = f"page{page}_warped"
            items.append((f"pages/{paper}/{name}.jpg", images[name]))
        for question in written:
            qid = question["id"]
            image = images[f"page{question['page']}_{qid}"]
            filename = f"crops/{paper}/{qid}.jpg"
            items.append((filename, image))
            labels.append(
                {
                    "paper": paper,
                    "question": qid,
                    "crop": filename,
                    "status": "",
                    "human_score": "",
                    "reviewer": "",
                }
            )
        if revision := row["active_grading_revision_ref"]:
            approved = rows(
                "grading_revisions",
                id=f"eq.{revision}",
                source="eq.teacher",
                finalized_at="not.is.null",
                select="answers_json",
            )
            for grade in approved:
                answers = grade["answers_json"]
                if isinstance(answers, list):
                    written_teacher_labels += sum(
                        answer.get("question_id") in question_spec for answer in answers
                    )

    def download(item: tuple[str, dict]) -> tuple[str, str]:
        filename, image = item
        path = quote(image["storage_path"], safe="/")
        payload = get(f"/storage/v1/object/public/{bucket}/{path}")
        digest = hashlib.sha256(payload).hexdigest()
        if digest != image["sha256"]:
            raise ValueError(f"{filename} did not match the recorded SHA-256")
        target = output / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        return filename, digest

    with ThreadPoolExecutor(max_workers=8) as pool:
        hashes = dict(pool.map(download, items))
    with (output / "answer-review.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(labels[0]))
        writer.writeheader()
        writer.writerows(labels)
    report = {
        "exam_id": exam,
        "exam_title": saved_exam["title"],
        "student_code_contains": student_code_contains,
        "students": len(latest),
        "scan_pages": len(latest) * layout["page_count"],
        "written_answer_crops": len(labels),
        "active_teacher_written_scores_found": written_teacher_labels,
        "questions": question_spec,
        "files": hashes,
    }
    (output / "collection.json").write_text(json.dumps(report, indent=2) + "\n")
    return {
        key: value for key, value in report.items() if key not in {"files", "questions"}
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exam", required=True)
    parser.add_argument("--config", type=Path, default=Path("edge/.env"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--rubrics", type=Path, default=Path("rubrics/stem_rubrics.json")
    )
    parser.add_argument("--student-code-contains")
    args = parser.parse_args()
    result = collect(
        args.exam, args.config, args.out, args.rubrics, args.student_code_contains
    )
    print(json.dumps(result, indent=2))
