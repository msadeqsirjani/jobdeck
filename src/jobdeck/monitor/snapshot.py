import math
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from jobdeck.monitor import fmt, jobs
from jobdeck import profile
from jobdeck.report.events import EventReader, events_path

HISTORY = 4096
ALPHA = 0.3
EPOCH_META = {"trace", "epoch", "epochs", "seconds", "samples", "batches", "train_s"}
NON_FINITE = ("nan", "inf", "-inf")


@dataclass
class Step:
    name: str
    text: str
    values: dict[str, float]
    failed: bool
    finished: float | None = None
    seconds: float | None = None


@dataclass
class Epoch:
    trace: str
    epoch: int
    epochs: int
    values: dict[str, float]
    seconds: float
    samples: int
    batches: int
    finished: float


@dataclass
class Metric:
    name: str
    label: str
    direction: str | None
    history: list[tuple[int, float]]

    @property
    def current(self) -> float | None:
        return self.history[-1][1] if self.history else None

    @property
    def previous(self) -> float | None:
        return self.history[-2][1] if len(self.history) > 1 else None

    @property
    def best(self) -> tuple[int, float] | None:
        finite = [(i, v) for i, v in self.history if math.isfinite(v)]
        if not finite or self.direction not in ("min", "max"):
            return None
        pick = min if self.direction == "min" else max
        return pick(finite, key=lambda item: item[1])

    @property
    def mean(self) -> float | None:
        finite = [v for _, v in self.history if math.isfinite(v)]
        return sum(finite) / len(finite) if finite else None


@dataclass
class JobSnapshot:
    key: str
    title: str
    layout: str
    device: str | None
    state: str
    running: bool
    service: bool
    data: dict
    pids: list[int]
    started: float
    ended: float | None
    elapsed: float
    remaining_s: float
    eta_s: float
    fraction: float | None
    alert: str | None
    info: dict
    steps: list[Step]
    epochs: list[Epoch]
    batch: dict | None
    artifacts: list[dict]
    metrics: list[Metric]
    log: Path
    updated: float
    phase_events: dict[str, float] = field(default_factory=dict)


def parse_values(text: str) -> dict[str, float]:
    return profile.current().parse(text)


def _numeric(value) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, (int, float)) or value in NON_FINITE


class JobTracker:
    def __init__(self, job: jobs.JobFiles):
        self.job = job
        self.readers: dict[Path, EventReader] = {}
        self.info: dict = {}
        self.phase_start: dict[str, float] = {}
        self.step_seconds: dict[str, float] = {}
        self.step_finished: dict[str, float] = {}
        self.epochs: deque[Epoch] = deque(maxlen=HISTORY)
        self.batch: dict | None = None
        self.artifacts: deque[dict] = deque(maxlen=256)
        self.alerts: deque[tuple[float, str]] = deque(maxlen=256)
        self.ratio: float | None = None
        self.run_started: float | None = None

    def _reset(self) -> None:
        self.info, self.phase_start, self.step_seconds = {}, {}, {}
        self.step_finished = {}
        self.epochs.clear()
        self.artifacts.clear()
        self.batch, self.ratio = None, None

    def _consume(self) -> None:
        for state, _ in self.job.files():
            path = events_path(state)
            reader = self.readers.setdefault(path, EventReader(path))
            for event in reader.read():
                self._apply(event)

    def _apply(self, event) -> None:
        f = event.fields
        if event.kind == "run_started":
            if self.run_started is None or event.time > self.run_started + 1:
                if self.run_started is not None and len(self.readers) == 1:
                    self._reset()
                self.run_started = event.time
            self.info.update({k: v for k, v in f.items() if v is not None})
        elif event.kind == "phase":
            self.phase_start.setdefault(f.get("trace"), event.time)
        elif event.kind == "step_done":
            trace = f.get("trace")
            self.step_finished[trace] = event.time
            if trace in self.phase_start:
                self.step_seconds[trace] = event.time - self.phase_start[trace]
        elif event.kind == "epoch":
            values = {
                k: float(v) for k, v in f.items() if k not in EPOCH_META and _numeric(v)
            }
            self.epochs.append(
                Epoch(
                    trace=f.get("trace", ""),
                    epoch=int(f.get("epoch", 0)),
                    epochs=int(f.get("epochs", 0)),
                    values=values,
                    seconds=float(f.get("seconds", 0.0)),
                    samples=int(f.get("samples", 0)),
                    batches=int(f.get("batches", 0)),
                    finished=event.time,
                )
            )
        elif event.kind == "batch":
            self.batch = dict(f) | {"time": event.time}
        elif event.kind == "artifact":
            self.artifacts.append(dict(f) | {"time": event.time})
        elif event.kind == "alert" and f.get("text"):
            self.alerts.append((event.time, f["text"]))

    def _eta(self, data: dict, remaining: float) -> float:
        ratios = []
        for name, took in self.step_seconds.items():
            planned = data["plan_s"].get(name)
            if planned and took > 0:
                ratios.append(min(max(took / planned, 0.25), 4.0))
        ratio = None
        for value in ratios[-50:]:
            ratio = value if ratio is None else ALPHA * value + (1 - ALPHA) * ratio
        self.ratio = ratio
        return remaining * (ratio or 1.0)

    def snapshot(self, loaded, now: float) -> JobSnapshot:
        data, running = loaded
        self._consume()
        chosen = profile.current()
        pids = [
            pid
            for _, path in self.job.files()
            if jobs.alive(path) and (pid := jobs.pid_of(path)) is not None
        ]
        planned = data.get("plan_s", {})
        steps = []
        for name in list(planned) + [
            n for n in data.get("done", {}) if n not in planned
        ]:
            result = data.get("done", {}).get(name)
            if result is None:
                continue
            text = fmt.result_text(result)
            steps.append(
                Step(
                    name=name,
                    text=text,
                    values=parse_values(text),
                    failed=fmt.failed(result),
                    finished=self.step_finished.get(name),
                    seconds=self.step_seconds.get(name),
                )
            )
        remaining = fmt.remaining_s(data, now) if planned else 0.0
        total = sum(planned.values()) or 0.0
        fraction = max(0.0, min(1.0, 1 - remaining / total)) if total else None
        if data.get("finished"):
            fraction = 1.0
        state = (
            "running"
            if running
            else ("finished" if data.get("finished") else "stopped")
        )
        ended = data.get("ended")
        started = data.get("started", now)
        first = self.job.shards[0] if self.job.shards else None
        return JobSnapshot(
            key=chosen.key(self.job.stem),
            title=data.get("title", self.job.stem),
            layout=data.get("layout", ""),
            device=data.get("device"),
            state=state,
            running=running,
            service=bool(data.get("service")) or self.job.stem in chosen.services,
            data=data,
            pids=pids,
            started=started,
            ended=ended,
            elapsed=(ended or now) - started,
            remaining_s=remaining if running else 0.0,
            eta_s=self._eta(data, remaining) if running else 0.0,
            fraction=fraction,
            alert=data.get("alert"),
            info=dict(self.info),
            steps=steps,
            epochs=list(self.epochs),
            batch=self.batch,
            artifacts=list(self.artifacts),
            metrics=self._metrics(steps),
            log=self.job.log(first),
            updated=jobs.updated(self.job),
            phase_events=dict(self.phase_start),
        )

    def _metrics(self, steps: list[Step]) -> list[Metric]:
        chosen = profile.current()
        found: dict[str, Metric] = {}
        source = (
            [epoch.values for epoch in self.epochs]
            if self.epochs
            else [step.values for step in steps]
        )
        for index, values in enumerate(source):
            for name, value in values.items():
                metric = found.setdefault(
                    name, Metric(name, chosen.label(name), chosen.direction(name), [])
                )
                metric.history.append((index, value))
        return list(found.values())


class Monitor:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.discovery = jobs.Discovery(self.directory)
        self.trackers: dict[str, JobTracker] = {}

    def snapshots(self, now: float | None = None) -> list[JobSnapshot]:
        now = now or time.time()
        found = []
        for job in self.discovery.jobs():
            loaded = jobs.load(job)
            if loaded is None:
                continue
            tracker = self.trackers.get(job.stem)
            if tracker is None or tracker.job != job:
                tracker = self.trackers[job.stem] = JobTracker(job)
            found.append(tracker.snapshot(loaded, now))
        return sorted(found, key=lambda s: (not s.running, s.service, -s.started))
