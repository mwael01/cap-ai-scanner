"""Training figures generated only from recorded, executed trainer measurements."""

import json
import os
from pathlib import Path


def learning_curves(output: Path) -> None:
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
    else:
        predictions = json.loads((output / "test-predictions.json").read_text())
        axes[1].scatter(
            [p["gold"] * 3 for p in predictions],
            [p["predicted"] * 3 for p in predictions],
            alpha=0.12,
        )
        axes[1].plot([0, 3], [0, 3], color="black", linestyle="--")
        axes[1].set(
            xlabel="Constructed rubric points",
            ylabel="Predicted semantic points",
            title="Synthetic test diagnostics",
        )
    fig.suptitle("Synthetic bootstrap data - not real-world accuracy evidence")
    fig.savefig(output / "learning-curves.png", dpi=160)
    plt.close(fig)
