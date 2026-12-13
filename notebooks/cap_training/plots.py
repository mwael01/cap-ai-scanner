"""Training figures generated only from recorded, executed trainer measurements."""

import json
import os
from pathlib import Path


def learning_curves(output: Path, *, real: bool = False) -> None:
    # Colab exports its notebook-only inline backend to child processes. The
    # isolated uv environment cannot load that module, so override it BEFORE
    # Matplotlib reads MPLBACKEND during import.
    os.environ["MPLBACKEND"] = "Agg"
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    logs = json.loads((output / "training-log.json").read_text())
    fig, axes = plt.subplots(1, 2, figsize=(11, 4), constrained_layout=True)
    for key, label in (("loss", "Training"), ("eval_loss", "Validation")):
        points = [(r["step"], r[key]) for r in logs if key in r and "step" in r]
        if points:
            axes[0].plot(*zip(*points, strict=True), marker=".", label=label)
    axes[0].set(
        xlabel="Optimizer step", ylabel="Loss", title="Recorded learning curves"
    )
    if axes[0].lines:
        axes[0].legend()
    points = [
        (r["step"], r["eval_cer"]) for r in logs if "eval_cer" in r and "step" in r
    ]
    if points:
        axes[1].plot(*zip(*points, strict=True), marker="o")
        axes[1].set(
            xlabel="Optimizer step", ylabel="CER", title="Synthetic validation OCR"
        )
    elif (output / "essay_eval_metrics.json").exists() or not real:
        predictions = json.loads((output / "test-predictions.json").read_text())
        maximum = max((p.get("max_points", 3) for p in predictions), default=3)
        axes[1].scatter(
            [p["gold"] * p.get("max_points", 3) for p in predictions],
            [p["predicted"] * p.get("max_points", 3) for p in predictions],
            alpha=0.12,
        )
        axes[1].plot([0, maximum], [0, maximum], color="black", linestyle="--")
        axes[1].set(
            xlabel="Teacher rubric points" if real else "Constructed rubric points",
            ylabel="Predicted semantic points",
            title="Held-out students" if real else "Synthetic test diagnostics",
        )
    else:
        axes[1].set_axis_off()
    if (output / "pilot-training-metrics.json").is_file():
        title = "BIO scan pilot training"
    elif real:
        title = "Reviewed scans from one assessment"
    else:
        title = "Synthetic bootstrap training"
    fig.suptitle(title)
    fig.savefig(output / "learning-curves.png", dpi=160)
    plt.close(fig)
