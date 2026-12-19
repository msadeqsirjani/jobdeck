import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from jobdeck.monitor import fmt

SHARD = re.compile(r"^(?P<stem>.+)-shard(?P<index>\d+)$")
REQUIRED = ("started", "plan_s", "done")


@dataclass(frozen=True)
class JobFiles:
    directory: Path
    stem: str
    shards: tuple[int, ...] = ()

    def state(self, shard: int | None = None) -> Path:
        name = self.stem if shard is None else f"{self.stem}-shard{shard}"
        return self.directory / f"{name}.json"

    def pid(self, shard: int | None = None) -> Path:
        if shard is None:
            return self.directory / f"{self.stem}.pid"
        for name in (f"{self.stem}-shard{shard}", f"{self.stem}-gpu{shard}"):
            path = self.directory / f"{name}.pid"
            if path.exists():
                return path
        return self.directory / f"{self.stem}-shard{shard}.pid"

    def log(self, shard: int | None = None) -> Path:
        return self.pid(shard).with_suffix(".log")

    def files(self) -> list[tuple[Path, Path]]:
        if self.shards:
            return [(self.state(k), self.pid(k)) for k in self.shards]
        return [(self.state(), self.pid())]


def alive(pid_file: Path) -> bool:
    try:
        os.kill(int(pid_file.read_text().strip()), 0)
    except (OSError, ValueError):
        return False
    return True


def pid_of(pid_file: Path) -> int | None:
    try:
        return int(pid_file.read_text().strip())
    except (OSError, ValueError):
        return None


def _is_state(path: Path) -> bool:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return False
    return isinstance(data, dict) and all(key in data for key in REQUIRED)


class Discovery:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self._valid: dict[Path, tuple[float, bool]] = {}

    def _valid_state(self, path: Path) -> bool:
        try:
            stamp = path.stat().st_mtime
        except OSError:
            return False
        cached = self._valid.get(path)
        if cached and cached[0] == stamp:
            return cached[1]
        valid = _is_state(path)
        self._valid[path] = (stamp, valid)
        return valid

    def jobs(self) -> list[JobFiles]:
        if not self.directory.is_dir():
            return []
        singles, shards = [], {}
        for path in sorted(self.directory.glob("*.json")):
            if not self._valid_state(path):
                continue
            match = SHARD.match(path.stem)
            if match:
                shards.setdefault(match["stem"], []).append(int(match["index"]))
            else:
                singles.append(path.stem)
        found = [JobFiles(self.directory, stem) for stem in singles]
        found += [
            JobFiles(self.directory, stem, tuple(sorted(indexes)))
            for stem, indexes in shards.items()
            if stem not in singles
        ]
        return found


def load(job: JobFiles) -> tuple[dict, bool] | None:
    pairs = [(state, pid) for state, pid in job.files() if state.exists()]
    if not pairs:
        return None
    try:
        states = [json.loads(state.read_text()) for state, _ in pairs]
    except (OSError, json.JSONDecodeError):
        return None
    flags = [alive(pid) for _, pid in pairs]
    if len(states) == 1:
        return states[0], flags[0]
    return fmt.merge(states, flags, time.time()), any(flags)


def updated(job: JobFiles) -> float:
    stamps = [state.stat().st_mtime for state, _ in job.files() if state.exists()]
    return max(stamps) if stamps else 0.0
