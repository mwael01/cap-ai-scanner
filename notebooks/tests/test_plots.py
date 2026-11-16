"""Exercise Colab backend inheritance with tiny plot fixtures, never model training."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cap_training.generate import write_json


class PlotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.output = Path(self.enterContext(tempfile.TemporaryDirectory()))
        write_json(
            self.output / "training-log.json",
            [{"step": 1, "loss": 0.2}, {"step": 4, "eval_loss": 0.18}],
        )
        write_json(
            self.output / "test-predictions.json",
            [{"gold": 0.0, "predicted": 0.1}, {"gold": 1.0, "predicted": 0.8}],
        )

    def test_invalid_colab_backend_is_overridden_before_matplotlib_import(self) -> None:
        command = (
            "from pathlib import Path; "
            "from cap_training.plots import learning_curves; "
            f"learning_curves(Path({str(self.output)!r})); "
            "import matplotlib; print(matplotlib.get_backend())"
        )
        result = subprocess.run(
            [sys.executable, "-c", command],
            env={
                **os.environ,
                "MPLBACKEND": "module://matplotlib_inline.backend_inline",
            },
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertIn("agg", result.stdout.lower())
        image = self.output / "learning-curves.png"
        self.assertTrue(image.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

    def test_ocr_validation_curve_is_generated_from_recorded_cer(self) -> None:
        write_json(
            self.output / "training-log.json",
            [{"step": 1, "loss": 0.5}, {"step": 2, "eval_cer": 0.2}],
        )
        # OCR prediction records have different fields from rubric predictions.
        write_json(
            self.output / "test-predictions.json",
            [{"reference": "text", "predicted": "text"}],
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from pathlib import Path; "
                "from cap_training.plots import learning_curves; "
                f"learning_curves(Path({json.dumps(str(self.output))}))",
            ],
            env={
                **os.environ,
                "MPLBACKEND": "module://matplotlib_inline.backend_inline",
            },
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.output / "learning-curves.png").exists())


if __name__ == "__main__":
    unittest.main()
