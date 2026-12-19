import json
import math
import os
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

MAX_BYTES = 8 * 1024 * 1024
KINDS = (
    "run_started",
    "phase",
    "step_done",
    "alert",
    "epoch",
    "batch",
    "artifact",
    "run_ended",
)


@dataclass(frozen=True)
class Event:
    kind: str
    time: float
    fields: dict = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(
            {"kind": self.kind, "time": self.time, **_finite(self.fields)},
            separators=(",", ":"),
        )

    @staticmethod
    def from_json(line: str) -> "Event | None":
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            return None
        if not isinstance(raw, dict) or raw.get("kind") not in KINDS:
            return None
        kind, stamp = raw.pop("kind"), raw.pop("time", None)
        if not isinstance(stamp, (int, float)):
            return None
        return Event(kind, float(stamp), raw)


def _finite(fields: dict) -> dict:
    out = {}
    for key, value in fields.items():
        if isinstance(value, float) and not math.isfinite(value):
            out[key] = str(value)
        else:
            out[key] = value
    return out


def events_path(state: Path) -> Path:
    return state.with_suffix(".events.jsonl")


class EventLog:
    def __init__(self, path: Path, max_bytes: int = MAX_BYTES):
        self.path = path
        self.max_bytes = max_bytes
        self._lock = threading.Lock()

    def emit(self, kind: str, **fields) -> None:
        if kind not in KINDS:
            raise ValueError(f"unknown event kind {kind!r}")
        line = Event(kind, time.time(), fields).to_json() + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size > self.max_bytes:
                os.replace(self.path, self.path.with_suffix(".old.jsonl"))
            with self.path.open("a") as handle:
                handle.write(line)

    def start(self, **fields) -> None:
        if self.path.exists():
            os.replace(self.path, self.path.with_suffix(".old.jsonl"))
        self.emit("run_started", **fields)


class EventReader:
    def __init__(self, path: Path):
        self.path = path
        self.offset = 0
        self.inode = None

    def read(self) -> list[Event]:
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            self.offset, self.inode = 0, None
            return []
        if stat.st_ino != self.inode or stat.st_size < self.offset:
            self.offset, self.inode = 0, stat.st_ino
        with self.path.open("rb") as handle:
            handle.seek(self.offset)
            chunk = handle.read()
        complete, _, partial = chunk.rpartition(b"\n")
        self.offset += len(chunk) - len(partial)
        if not complete:
            return []
        lines = complete.decode("utf-8", errors="replace").split("\n")
        return [e for line in lines if (e := Event.from_json(line))]
