import time


class TrainingEvents:
    def __init__(self, progress, trace: str, interval_s: float = 1.0):
        self.progress = progress
        self.trace = trace
        self.interval_s = interval_s
        self.last = 0.0

    def batch(self, epoch: int, index: int, count: int) -> None:
        now = time.monotonic()
        if now - self.last < self.interval_s and index != count:
            return
        self.last = now
        self.progress.event(
            "batch", trace=self.trace, epoch=epoch + 1, batch=index, batches=count
        )

    def epoch(self, **stats) -> None:
        self.progress.event("epoch", trace=self.trace, **stats)

    def artifact(self, path: str, size: int) -> None:
        self.progress.event("artifact", trace=self.trace, path=path, bytes=size)
