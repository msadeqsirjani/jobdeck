import math
import random
import time
from pathlib import Path

from jobdeck.progress import Progress
from jobdeck.training import TrainingEvents

RUNS = ("resnet seed 0", "resnet seed 1", "resnet seed 2")
BATCHES = 50


def run(directory: Path, epochs: int = 30, speed: float = 1.0) -> None:
    random.seed(0)
    pause = 0.02 / max(speed, 0.01)
    plan = {name: epochs * BATCHES * pause for name in RUNS}
    progress = Progress.in_directory(
        directory, "demo", plan, "Demo training", device="cpu"
    )
    print(f"demo writes to {directory}; watch it with: jobdeck watch {directory}")
    for name in RUNS:
        observer = TrainingEvents(progress, name, interval_s=0.25)
        best = 0.0
        for epoch in range(1, epochs + 1):
            progress.phase(name, f"epoch {epoch}/{epochs}", BATCHES * pause)
            started = time.monotonic()
            for batch in range(1, BATCHES + 1):
                time.sleep(pause)
                observer.batch(epoch - 1, batch, BATCHES)
            loss = 2.0 * math.exp(-epoch / 8) + random.uniform(0, 0.05)
            accuracy = 0.95 - 0.6 * math.exp(-epoch / 6) + random.uniform(-0.01, 0.01)
            best = max(best, accuracy)
            observer.epoch(
                epoch=epoch,
                epochs=epochs,
                train_loss=loss,
                val_accuracy=accuracy,
                learning_rate=1e-3 * 0.5 ** (epoch // 10),
                seconds=time.monotonic() - started,
                batches=BATCHES,
                samples=BATCHES * 64,
            )
        progress.finish_trace(name, {"text": f"val_accuracy={best:.4f}"})
    progress.close()
