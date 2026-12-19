import math
import random
import threading
import time
from pathlib import Path

from jobdeck.report.progress import Progress
from jobdeck.report.training import TrainingEvents

RUNS = ("resnet18 seed 0", "resnet18 seed 1", "resnet18 seed 2")
MODELS = ("mobilenet", "efficientnet", "resnet18", "vit-tiny", "convnext")
BATCHES = 50


class Log:
    def __init__(self, path: Path):
        self.handle = path.open("a", buffering=1)

    def __call__(self, text: str) -> None:
        self.handle.write(f"{text}\n")


def train(directory: Path, epochs: int, pause: float) -> None:
    random.seed(0)
    plan = {name: epochs * BATCHES * pause for name in RUNS}
    log = Log(directory / "train.log")
    progress = Progress.in_directory(
        directory, "train", plan, "Image classifier training", device="cuda:0"
    )
    for name in RUNS:
        log(f"start {name}")
        observer = TrainingEvents(progress, name, interval_s=0.25)
        best = 0.0
        for epoch in range(1, epochs + 1):
            progress.phase(name, f"epoch {epoch}/{epochs}", BATCHES * pause)
            started = time.monotonic()
            for batch in range(1, BATCHES + 1):
                time.sleep(pause)
                observer.batch(epoch - 1, batch, BATCHES)
            loss = 2.2 * math.exp(-epoch / 7) + random.uniform(0, 0.06)
            accuracy = 0.94 - 0.62 * math.exp(-epoch / 5) + random.uniform(-0.01, 0.01)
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
            log(
                f"{name} epoch {epoch}: train_loss={loss:.4f} val_accuracy={accuracy:.4f}"
            )
            if epoch % 7 == 0:
                log(f"warning: {name} gradient norm spiked at epoch {epoch}")
        observer.artifact(str(directory / f"{name.replace(' ', '-')}.pt"), 46_800_000)
        progress.finish_trace(name, {"text": f"val_accuracy={best:.4f}"})
        log(f"done {name}: best val_accuracy={best:.4f}")
    progress.close()


def sweep(directory: Path, pause: float) -> None:
    random.seed(1)
    names = [f"{model} batch {size}" for model in MODELS for size in (1, 8, 32)]
    plan = {name: 30 * pause * 20 for name in names}
    log = Log(directory / "sweep.log")
    progress = Progress.in_directory(directory, "sweep", plan, "Latency sweep")
    for index, name in enumerate(names):
        progress.phase(name, "measure", 30 * pause * 20)
        time.sleep(30 * pause * 20)
        latency = 2.0 + index * 0.9 + random.uniform(-0.3, 0.3)
        if index == 7:
            progress.finish_trace(name, {"failed": "out of memory at batch 32"})
            log(f"error: {name} failed: out of memory at batch 32")
            continue
        progress.finish_trace(
            name,
            {"text": f"latency_ms={latency:.2f} throughput={1000 / latency:.0f}"},
        )
        log(f"done {name}: latency_ms={latency:.2f}")
    progress.close()


def sync(directory: Path, stop: threading.Event) -> None:
    progress = Progress.in_directory(
        directory, "sync", {}, "Checkpoint sync", service=True
    )
    count = 0
    while not stop.wait(2.0):
        count += 1
        progress.add(f"pass {count}", 2.0)
        progress.finish_trace(f"pass {count}", {"text": f"uploaded {count} files"})
    progress.close()


def run(directory: Path, epochs: int = 30, speed: float = 1.0) -> None:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    pause = 0.02 / max(speed, 0.01)
    print(f"demo writes to {directory}; watch it with: jobdeck watch {directory}")
    stop = threading.Event()
    workers = [
        threading.Thread(target=train, args=(directory, epochs, pause)),
        threading.Thread(target=sweep, args=(directory, pause)),
    ]
    service = threading.Thread(target=sync, args=(directory, stop), daemon=True)
    service.start()
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    stop.set()
    service.join(timeout=3)
