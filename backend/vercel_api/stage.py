"""Stage verified graph plans with uv run --no-sync --with onnx vercel_api/stage.py."""

import json
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from zipfile import ZipFile

from decoder_plan import build_decoder, build_encoder

here = Path(__file__).resolve().parent
repo = here.parents[1]
stage = repo / "output/vercel-bio"
(stage / "api").mkdir(parents=True, exist_ok=True)
for path in (here.parent / "app").rglob("*.py"):
    dest = stage / path.relative_to(here.parent)
    dest.parent.mkdir(parents=True, exist_ok=True)
    copyfile(path, dest)
workers = ("index", "ocr1", "ocr2", *(f"lines{i}" for i in range(9)))
for worker in workers:
    copyfile(here / "index.py", stage / f"api/{worker}.py")
copyfile(here / "requirements.txt", stage / "requirements.txt")
(stage / "vercel.json").write_text(
    json.dumps(
        {
            "regions": ["fra1"],
            "rewrites": [
                *[
                    {"source": f"/{name}/(.*)", "destination": f"/api/{name}"}
                    for name in workers[1:]
                ],
                {"source": "/(.*)", "destination": "/api/index"},
            ],
            "functions": {
                "api/*.py": {"includeFiles": "models/**", "maxDuration": 120}
            },
        }
    )
)
(stage / ".python-version").write_text("3.12")
manifest = {}
for name, folder, prefix, commit in [
    ("ocr", "ocr", "trocr-onnx", "35c38c0f8757b251269bf49b2a2319ccd93655c7"),
    ("grader", "grade", "grader-onnx", "7bffd3291070acc5db7fb138c1d4a787cded388e"),
]:
    dest = stage / "models" / name
    dest.mkdir(parents=True, exist_ok=True)
    with ZipFile(repo / f"output/bio-{folder}13/bio-{name}.zip") as z:
        for path in z.namelist():
            if not path.startswith(prefix + "/"):
                continue
            file = Path(path).name
            if file.endswith(".onnx"):
                if file == "decoder_model.onnx":
                    build_decoder(z.read(path), dest)
                if file == "encoder_model.onnx":
                    build_encoder(z.read(path), dest)
                manifest[file] = [
                    f"https://huggingface.co/spaces/mo2007/cap-bio-{name}/resolve/{commit}/{file}",
                    sha256(z.read(path)).hexdigest(),
                ]
            elif file != "training-provenance.json":
                (dest / file).write_bytes(z.read(path))
(stage / "models/manifest.json").write_text(json.dumps(manifest))
