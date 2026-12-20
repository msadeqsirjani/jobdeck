import json
import os
import socket
import time
from dataclasses import dataclass
from pathlib import Path

from jobdeck.monitor import fmt

REQUIRED = ("started", "plan_s", "done")
RUN_GAP_S = 300.0
HOST = socket.gethostname()


@dataclass(frozen=True)
class Part:
    state: Path
    pid: int | None = None
    log: Path | None = None
    label: str | None = None
    run: str | None = None
    started: float = 0.0
    finished: bool = False


@dataclass(frozen=True)
class JobFiles:
    directory: Path
    stem: str
    parts: tuple[Part, ...] = ()

    @property
    def log(self) -> Path | None:
        return next((part.log for part in self.parts if part.log), None)


def _pid(path: Path, data: dict) -> int | None:
    if data.get("pid") is not None:
        if data.get("host", HOST) != HOST:
            return None
        return int(data["pid"])
    try:
        return int(path.with_suffix(".pid").read_text().strip())
    except (OSError, ValueError):
        return None


def _log(path: Path, data: dict) -> Path:
    if data.get("log"):
        log = Path(data["log"])
        return log if log.is_absolute() else path.parent / log
    return path.with_suffix(".log")


def part_of(path: Path, data: dict) -> Part:
    return Part(
        state=path,
        pid=_pid(path, data),
        log=_log(path, data),
        label=data.get("label"),
        run=data.get("run"),
        started=float(data.get("started", 0.0)),
        finished=bool(data.get("finished")),
    )


def alive(part: Part) -> bool:
    if part.pid is None or part.finished:
        return False
    try:
        os.kill(part.pid, 0)
    except (OSError, ValueError):
        return False
    return True


def current(parts: list[Part]) -> tuple[Part, ...]:
    latest = max(parts, key=lambda part: part.started)
    if latest.run is not None:
        return tuple(part for part in parts if part.run == latest.run)
    live = [part for part in parts if alive(part)]
    since = min(part.started for part in live) if live else latest.started
    return tuple(
        part for part in parts if part in live or part.started >= since - RUN_GAP_S
    )


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if isinstance(data, dict) and all(key in data for key in REQUIRED):
        return data
    return None


class Discovery:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self._states: dict[Path, tuple[float, dict | None]] = {}

    def _state(self, path: Path) -> dict | None:
        try:
            stamp = path.stat().st_mtime
        except OSError:
            return None
        cached = self._states.get(path)
        if cached and cached[0] == stamp:
            return cached[1]
        data = _read(path)
        self._states[path] = (stamp, data)
        return data

    def jobs(self) -> list[JobFiles]:
        if not self.directory.is_dir():
            return []
        groups: dict[str, list[Part]] = {}
        for path in sorted(self.directory.glob("*.json")):
            data = self._state(path)
            if data is None:
                continue
            key = str(data.get("job") or path.stem)
            groups.setdefault(key, []).append(part_of(path, data))
        return [
            JobFiles(self.directory, key, current(parts))
            for key, parts in groups.items()
        ]


def load(job: JobFiles) -> tuple[dict, bool] | None:
    states, flags, labels = [], [], []
    for index, part in enumerate(job.parts):
        data = _read(part.state)
        if data is None:
            continue
        states.append(data)
        flags.append(alive(part) and not data.get("finished"))
        labels.append(part.label or f"part {index}")
    if not states:
        return None
    if len(states) == 1:
        return states[0], flags[0]
    return fmt.merge(states, flags, time.time(), labels), any(flags)


def updated(job: JobFiles) -> float:
    stamps = [part.state.stat().st_mtime for part in job.parts if part.state.exists()]
    return max(stamps) if stamps else 0.0
