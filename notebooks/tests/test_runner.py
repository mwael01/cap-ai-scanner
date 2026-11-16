"""Logging checks use tiny standard-library child processes, never model training."""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cap_training.runner import run_logged


class RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.stdout = io.StringIO()
        self.enterContext(contextlib.redirect_stdout(self.stdout))

    def test_stdout_and_stderr_are_visible_and_saved(self) -> None:
        result = run_logged(
            [
                sys.executable,
                "-u",
                "-c",
                "import sys; print('progress'); print('warning', file=sys.stderr)",
            ],
            self.root,
            self.root / "logs",
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("progress", self.stdout.getvalue())
        self.assertIn("warning", self.stdout.getvalue())
        saved = next((self.root / "logs").glob("*.log")).read_text()
        self.assertIn("progress", saved)
        self.assertIn("warning", saved)

    def test_actual_child_error_is_in_exception_and_log(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "specific failure") as error:
            run_logged(
                [sys.executable, "-u", "-c", "raise ValueError('specific failure')"],
                self.root,
                self.root / "logs",
            )
        self.assertIn("ValueError", str(error.exception))
        self.assertIn("exit code 1", str(error.exception))
        saved = next((self.root / "logs").glob("*.log")).read_text()
        self.assertIn("Traceback", saved)
        self.assertIn("specific failure", saved)

    def test_child_backend_does_not_inherit_colab_inline_setting(self) -> None:
        with patch.dict(
            os.environ, {"MPLBACKEND": "module://matplotlib_inline.backend_inline"}
        ):
            run_logged(
                [sys.executable, "-c", "import os; print(os.environ['MPLBACKEND'])"],
                self.root,
                self.root / "logs",
            )
            self.assertEqual(
                os.environ["MPLBACKEND"], "module://matplotlib_inline.backend_inline"
            )
        saved = next((self.root / "logs").glob("*.log")).read_text()
        self.assertEqual(saved.strip(), "Agg")


if __name__ == "__main__":
    unittest.main()
