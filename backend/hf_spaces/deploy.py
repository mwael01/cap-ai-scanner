"""Deploy only approved BIO inference assets from local archives."""

import sys
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

from huggingface_hub import CommitOperationAdd, HfApi

root = Path(__file__).resolve().parent
api = HfApi()
dist = "onnxruntime-web@1.22.0/dist/"
assets = {
    "ort.mjs": dist + "ort.wasm.min.mjs",
    "ort-wasm-simd-threaded.mjs": dist + "ort-wasm-simd-threaded.mjs",
    "ort-wasm-simd-threaded.wasm": dist + "ort-wasm-simd-threaded.wasm",
    "tokenizers.mjs": "@huggingface/tokenizers@0.2.0/dist/tokenizers.mjs",
}
vendor = {
    k: urlopen("https://cdn.jsdelivr.net/npm/" + v, timeout=90).read()
    for k, v in assets.items()
}
for kind, folder, prefix, models in [
    ("grader", "grade", "grader-onnx", ["model.onnx"]),
    ("ocr", "ocr", "trocr-onnx", ["encoder_model.onnx", "decoder_model.onnx"]),
]:
    repo = f"mo2007/cap-bio-{kind}"
    assert api.space_info(repo).sdk == "static"
    files = dict(vendor)
    archive = root.parents[1] / f"output/bio-{folder}13/bio-{kind}.zip"
    with ZipFile(archive) as z:
        for name in models + ["tokenizer.json", "tokenizer_config.json"]:
            files[name] = z.read(prefix + "/" + name)
    if "--assets-only" not in sys.argv:
        files.update({p.name: p.read_bytes() for p in root.glob("*.mjs")})
        files["index.html"] = (
            (root / "index.html")
            .read_text(encoding="utf8")
            .replace("KIND", kind)
            .encode()
        )
        files["README.md"] = f"""---
title: BIO {kind.upper()}
emoji: 🧬
colorFrom: blue
colorTo: green
sdk: static
app_file: index.html
---
BIO pilot. Runs locally with ONNX Runtime Web 1.22 and Hugging Face Tokenizers 0.2.
Training labels await teacher review. No independent validation yet.
""".encode()
    print(
        api.create_commit(
            repo_id=repo,
            repo_type="space",
            operations=[CommitOperationAdd(k, v) for k, v in files.items()],
            commit_message="Install BIO inference assets"
            if "--assets-only" in sys.argv
            else "Deploy browser inference",
        ),
        flush=True,
    )
