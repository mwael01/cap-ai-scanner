"""Acceptance checks for label provenance, corrupted payloads and split leakage."""

import ast
import json
import tempfile
import unittest
from pathlib import Path

from cap_training.audit import audit
from cap_training.generate import (
    generate,
    grading_rows,
    read_jsonl,
    sha,
    write_json,
    write_jsonl,
)
from cap_training.metrics import score_metrics

ROOT = Path(__file__).resolve().parents[1]


class DatasetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def dataset(self) -> Path:
        root = self.root / "dataset"
        generate(root, per_topic=10, ocr_images=30)
        return root

    def resign(self, root: Path, relative: str) -> None:
        manifest = json.loads((root / "manifest.json").read_text())
        manifest["files"][relative] = sha((root / relative).read_bytes())
        write_json(root / "manifest.json", manifest)

    def test_complete_generation_and_same_seed_are_reproducible(self) -> None:
        first = generate(self.root / "a", per_topic=10, ocr_images=30)
        second = generate(self.root / "b", per_topic=10, ocr_images=30)
        self.assertEqual(first, second)
        self.assertEqual(first["files"], second["files"])
        self.assertEqual(audit(self.root / "a")["cross_split_leaks"], 0)

    def test_scoring_categories_have_auditable_partial_credit(self) -> None:
        rows, _ = grading_rows(10, 2027)
        all_rows = [row for batch in rows.values() for row in batch]
        self.assertEqual(len(all_rows), 300)
        self.assertEqual({r["awarded_points"] for r in all_rows}, {0, 1, 2, 3})
        for row in all_rows:
            self.assertEqual(
                row["awarded_points"], sum(c["awarded_points"] for c in row["criteria"])
            )
            self.assertFalse(row["human_reviewed"])

    def test_checksum_change_is_detected(self) -> None:
        root = self.dataset()
        with (root / "grading/train.jsonl").open("a") as handle:
            handle.write("{}\n")
        with self.assertRaisesRegex(ValueError, "checksum"):
            audit(root)

    def test_invalid_criterion_label_is_detected_even_with_updated_checksum(
        self,
    ) -> None:
        root = self.dataset()
        rows = read_jsonl(root / "grading/train.jsonl")
        rows[0]["criteria"][0]["awarded_points"] = 0
        write_jsonl(root / "grading/train.jsonl", rows)
        self.resign(root, "grading/train.jsonl")
        with self.assertRaisesRegex(ValueError, "Criterion score"):
            audit(root)

    def test_ocr_parent_cannot_cross_splits(self) -> None:
        root = self.dataset()
        rows = read_jsonl(root / "ocr/validation.jsonl")
        rows[0]["source_answer_id"] = read_jsonl(root / "grading/train.jsonl")[0]["id"]
        write_jsonl(root / "ocr/validation.jsonl", rows)
        self.resign(root, "ocr/validation.jsonl")
        with self.assertRaisesRegex(ValueError, "different partition"):
            audit(root)

    def test_font_style_cannot_cross_splits(self) -> None:
        root = self.dataset()
        rows = read_jsonl(root / "ocr/validation.jsonl")
        train = read_jsonl(root / "ocr/train.jsonl")[0]
        rows[0]["font_family"], rows[0]["font_sha256"] = (
            train["font_family"],
            train["font_sha256"],
        )
        write_jsonl(root / "ocr/validation.jsonl", rows)
        self.resign(root, "ocr/validation.jsonl")
        with self.assertRaisesRegex(ValueError, "Font family crosses"):
            audit(root)

    def test_false_real_accuracy_eligibility_is_rejected(self) -> None:
        root = self.dataset()
        manifest = json.loads((root / "manifest.json").read_text())
        manifest["eligible_for_real_accuracy_claim"] = True
        write_json(root / "manifest.json", manifest)
        with self.assertRaisesRegex(ValueError, "real grading accuracy"):
            audit(root)

    def test_generation_preserves_existing_artifacts(self) -> None:
        root = self.dataset()
        with self.assertRaisesRegex(ValueError, "empty"):
            generate(root, per_topic=10, ocr_images=30)

    def test_half_point_band_is_not_a_one_point_band(self) -> None:
        values = score_metrics([1.0, 1.0], [5 / 6, 0.8])
        self.assertEqual(values["within_half_point_accuracy"], 0.5)
        self.assertFalse(values["eligible_for_real_accuracy_claim"])
        with self.assertRaises(ValueError):
            score_metrics([1.0], [float("nan")])

    def test_colab_notebooks_contain_valid_python_and_no_claimed_outputs(self) -> None:
        for name in (
            "03_trocr_handwriting_finetune.ipynb",
            "04_essay_scoring_deberta.ipynb",
            "05_reviewed_paper_cohort.ipynb",
        ):
            notebook = json.loads((ROOT / name).read_text())
            for cell in notebook["cells"]:
                if cell["cell_type"] == "code":
                    ast.parse("".join(cell["source"]))
                    self.assertIsNone(cell["execution_count"])
                    self.assertEqual(cell["outputs"], [])


if __name__ == "__main__":
    unittest.main()
