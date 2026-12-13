import csv
import json
import tempfile
import unittest
from pathlib import Path

from cap_training.generate import sha, write_json
from cap_training.real_papers import audit, build


class ReviewedPapersTests(unittest.TestCase):
    def test_build_freezes_student_split_and_detects_changed_labels(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "collection"
            source.mkdir()
            write_json(
                source / "collection.json",
                {
                    "students": 30,
                    "questions": {
                        "q9": {"reference_answer": "reference", "max_points": 4},
                    },
                },
            )
            answers = []
            lines = []
            for index in range(30):
                paper = f"paper-{index:03}"
                image = f"{paper}.png"
                payload = paper.encode()
                (source / image).write_bytes(payload)
                answers.append(
                    {
                        "paper": paper,
                        "question": "q9",
                        "status": "answered",
                        "human_score": "3",
                        "reviewer": "teacher",
                    }
                )
                lines.append(
                    {
                        "paper": paper,
                        "question": "q9",
                        "line": 1,
                        "image": image,
                        "sha256": sha(payload),
                        "status": "text",
                        "text": "Test answer",
                    }
                )
            for name, rows in (
                ("answer-review.csv", answers),
                ("line-review.csv", lines),
            ):
                with (source / name).open("w", newline="") as file:
                    writer = csv.DictWriter(file, fieldnames=list(rows[0]))
                    writer.writeheader()
                    writer.writerows(rows)
            target = root / "reviewed"
            result = build(source, target, 2027)
            self.assertEqual(result["records"]["ocr"], {"train": 20, "test": 10})
            self.assertEqual(result["records"]["grading"], {"train": 20, "test": 10})
            self.assertEqual(result, audit(target))
            label = target / "grading/test.jsonl"
            first = json.loads(label.read_text().splitlines()[0])
            self.assertEqual(first["score"], 0.75)
            label.write_text("{}\n")
            with self.assertRaisesRegex(ValueError, "checksum"):
                audit(target)
