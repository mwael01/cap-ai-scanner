"""Build self-contained Colab entry notebooks for the uploaded training bundle."""

# The multiline values below are authored notebook cell source and Markdown.
# ruff: noqa: E501

import inspect
import json
from pathlib import Path

from cap_training.runner import run_logged

ROOT = Path(__file__).resolve().parents[1]


def markdown(text: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": text.splitlines(True)}


def code(text: str) -> dict:
    return {
        "cell_type": "code",
        "metadata": {},
        "execution_count": None,
        "outputs": [],
        "source": text.splitlines(True),
    }


BOOTSTRAP = """from pathlib import Path
import json, shutil, subprocess, sys, zipfile
from datetime import datetime, timezone
from google.colab import files

# Select Runtime > Change runtime type > T4 GPU first.
# Upload colab-training-bundle.zip from this repository's notebooks/output/.
uploaded = files.upload()
bundle_name = next(name for name in uploaded if name.endswith(".zip"))
destination = Path("/content/cap-training-bundle")
destination.mkdir(exist_ok=True)
with zipfile.ZipFile(bundle_name) as archive:
    for item in archive.infolist():
        if not (destination / item.filename).resolve().is_relative_to(destination.resolve()):
            raise ValueError("Unsafe archive path")
    archive.extractall(destination)
del uploaded
ROOT = destination / "training"
DATA = destination / "data" / "stem-synthetic-v1"
assert (ROOT / "uv.lock").exists() and (DATA / "manifest.json").exists()
UV = shutil.which("uv")
if UV is None:
    installer = "/tmp/cap-install-uv.sh"
    subprocess.run(["curl", "-fsSL", "https://astral.sh/uv/install.sh", "-o", installer], check=True)
    subprocess.run(["sh", installer], check=True)
    UV = str(Path.home() / ".local/bin/uv")
print("Project:", ROOT, "Dataset:", DATA)
"""

INSTALL = (
    inspect.getsource(run_logged)
    + "\n"
    + """# This installs heavy packages only inside this Colab training environment.
# It does not modify edge/ or install neural models on the Raspberry Pi.
LOGS = destination / "logs"
run_logged([UV, "sync", "--locked", "--extra", "train"], ROOT, LOGS)
def run_training_python(*args):
    return run_logged([UV, "run", "--locked", "--no-sync", "python", "-u", *map(str, args)], ROOT, LOGS)
run_training_python("-c", "import torch; print('torch', torch.__version__, 'CUDA', torch.version.cuda); assert torch.cuda.is_available(), 'Enable a Colab T4 GPU runtime'; print(torch.cuda.get_device_name(0))")
"""
)

AUDIT = """run_training_python("-m", "cap_training.audit", DATA)
manifest = json.loads((DATA / "manifest.json").read_text())
assert manifest["eligible_for_real_accuracy_claim"] is False
print(json.dumps({key: manifest[key] for key in ("grading", "ocr", "purpose")}, indent=2))
"""


def build() -> None:
    for filename, task, heading in (
        (
            "03_trocr_handwriting_finetune.ipynb",
            "ocr",
            "TrOCR-small: synthetic handwriting bootstrap",
        ),
        (
            "04_essay_scoring_deberta.ipynb",
            "grader",
            "SBERT/MiniLM: synthetic rubric-grading bootstrap",
        ),
    ):
        metrics = (
            "trocr_eval_metrics.json" if task == "ocr" else "essay_eval_metrics.json"
        )
        cells = [
            markdown(
                f"# {heading}\n\nRun in a **Google Colab T4 GPU** runtime. Upload `colab-training-bundle.zip` when prompted.\n\nThis notebook actually fine-tunes the model, selects checkpoints using validation only, records test diagnostics and exports ONNX with parity checks. The dataset is **synthetic and not teacher-validated**. Its metrics cannot prove the project's >=85% real grading accuracy or physical response-time requirement.\n\nThe grader uses SBERT, an allowed design option, to match the existing backend's mean-pooled encoder. This is short-answer bootstrapping, not validated long-essay grading.\n"
            ),
            markdown(
                "## 1. Upload the prepared bundle and locate uv\nThe bundle includes the dataset, font licenses, reproducible source and locked dependencies. No GitHub repository publication or account token is required.\n"
            ),
            code(BOOTSTRAP),
            markdown(
                "## 2. Install the training environment and check GPU\nThe first installation downloads PyTorch and other training dependencies. Keep this environment separate from the lightweight Pi service.\n"
            ),
            code(INSTALL),
            markdown(
                "## 3. Audit data before training\nQuestion families, rendered transcriptions and font families must not cross the partitions. Review `teacher-review.csv` separately; generated scores are still draft labels.\n"
            ),
            code(AUDIT),
            markdown(
                "## 4. Train\nDefault: three epochs. Use `MAX_STEPS = 4` for a training smoke check, then a fresh run directory for the full run. Test data is excluded from checkpoint selection.\n"
            ),
            code(f'''EPOCHS = 3
MAX_STEPS = -1
RUN = destination / "output" / ("{task}-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))
run_training_python("-m", "cap_training.train_{task}", "--dataset", DATA, "--output", RUN,
                    "--epochs", EPOCHS, "--seed", 2027, "--max-steps", MAX_STEPS)
'''),
            markdown(
                "## 5. Inspect actual measurements\nThese charts come from the executed training log. If ONNX parity failed, retain the checkpoint and error report for inspection; do not deploy the failed export. No accuracy has been prefilled.\n"
            ),
            code(f'''from IPython.display import display, Image
metrics = json.loads((RUN / "{metrics}").read_text())
print(json.dumps(metrics, indent=2))
assert metrics["eligible_for_real_accuracy_claim"] is False
display(Image(filename=str(RUN / "learning-curves.png")))
print((RUN / "onnx-parity.json").read_text())
'''),
            markdown(
                "## 6. Download results\nKeep checkpoints, predictions, logs and metrics. The ONNX model must pass real human-held-out evaluation and service-level latency tests before exhibition claims. Nothing is automatically published or copied into the deployed service.\n"
            ),
            code("""archive = shutil.make_archive(str(RUN), "zip", root_dir=RUN)
files.download(archive)
"""),
        ]
        for index, cell in enumerate(cells):
            cell["id"] = f"{task}-{index:02d}"
        notebook = {
            "cells": cells,
            "metadata": {
                "accelerator": "GPU",
                "colab": {"name": filename, "provenance": []},
                "kernelspec": {
                    "display_name": "Python 3",
                    "language": "python",
                    "name": "python3",
                },
                "language_info": {"name": "python"},
            },
            "nbformat": 4,
            "nbformat_minor": 5,
        }
        (ROOT / filename).write_text(json.dumps(notebook, indent=1) + "\n")
        print("Updated", filename)
    build_real_papers()


def build_real_papers() -> None:
    filename = "05_reviewed_paper_cohort.ipynb"
    setup = """from datetime import datetime, timezone
from pathlib import Path
import json
import os
import shutil
import subprocess
import zipfile

destination = Path("/content/cap-reviewed-papers")
destination.mkdir(exist_ok=True)
code_options = [Path("/content") / name for name in
                ("bio-training-code.zip", "cap-training-code.zip")]
data_options = [Path("/content") / name for name in
                ("reviewed-paper-cohort.zip", "bio-pilot-data-private.zip")]
if (not any(path.is_file() for path in code_options)
        or not any(path.is_file() for path in data_options)):
    if os.environ.get("CAP_COLAB_CLI") == "1":
        raise FileNotFoundError("Upload both ZIPs to /content with the Colab CLI.")
    from google.colab import files
    files.upload()
code_zip = next(path for path in code_options if path.is_file())
data_zip = next(path for path in data_options if path.is_file())
for archive_path, child in ((code_zip, "training"), (data_zip, "data")):
    target = destination / child
    target.mkdir(exist_ok=True)
    with zipfile.ZipFile(archive_path) as archive:
        for item in archive.infolist():
            if not (target / item.filename).resolve().is_relative_to(target.resolve()):
                raise ValueError(f"Unsafe archive path in {archive_path.name}")
        archive.extractall(target)
ROOT = destination / "training"
DATA = destination / "data"
UV = shutil.which("uv")
if UV is None:
    installer = "/tmp/cap-install-uv.sh"
    subprocess.run(["curl", "-fsSL", "https://astral.sh/uv/install.sh", "-o", installer], check=True)
    subprocess.run(["sh", installer], check=True)
    UV = str(Path.home() / ".local/bin/uv")
"""
    cells = [
        markdown(
            "# OCR and rubric grading on reviewed scanner papers\n\n"
            "Use a Google Colab T4 and upload the project code ZIP and the reviewed "
            "cohort ZIP. The cohort has 20 training students and 10 held-out "
            "students. Both models run for three fixed epochs using all 20 "
            "training students. The final checkpoint is evaluated on the held-out "
            "students. Both groups answered the same questions.\n\n"
            "For the BIO pilot, upload `bio-pilot-data-private.zip`. Its training "
            "labels include draft rubric scores, and the notebook reports training "
            "loss and export parity without held-out accuracy.\n"
        ),
        code(setup),
        code(INSTALL),
        markdown(
            "## Check the cohort\n\n"
            "Verify labels and line image checksums, student grouping, and complete "
            "written-answer score coverage before starting either model.\n"
        ),
        code('run_training_python("-m", "cap_training.real_papers", "audit", DATA)\n'),
        markdown(
            "## Train and evaluate\n\n"
            "TrOCR reports character error rate, word error rate and exact line "
            "accuracy on reviewed line crops. MiniLM reports point MAE and "
            "agreement within half a point on human transcriptions. These scores "
            "measure two components under these input conditions.\n"
        ),
        code('''RUN = destination / ("run-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))
for task, report in (("ocr", "trocr_eval_metrics.json"), ("grader", "essay_eval_metrics.json")):
    run_training_python("-m", f"cap_training.train_{task}", "--dataset", DATA,
                        "--output", RUN / task, "--epochs", "3", "--seed", "2027")
    metrics_path = RUN / task / report
    if not metrics_path.exists():
        metrics_path = RUN / task / "pilot-training-metrics.json"
    print(metrics_path.read_text())
    print((RUN / task / "onnx-parity.json").read_text())
archive = shutil.make_archive(str(RUN), "zip", root_dir=RUN)
print(archive)
if os.environ.get("CAP_COLAB_CLI") != "1":
    from google.colab import files
    files.download(archive)
'''),
    ]
    for index, cell in enumerate(cells):
        cell["id"] = f"papers-{index:02d}"
    notebook = {
        "cells": cells,
        "metadata": {
            "accelerator": "GPU",
            "colab": {"name": filename, "provenance": []},
            "kernelspec": {
                "display_name": "Python 3", "language": "python", "name": "python3",
            },
            "language_info": {"name": "python"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    (ROOT / filename).write_text(json.dumps(notebook, indent=1) + "\n")
    print("Updated", filename)


if __name__ == "__main__":
    build()
