import re
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
RULES = (
    (re.compile(r"critical|fatal", re.I), "CRITICAL"),
    (re.compile(r"\b[A-Z]\w*(Error|Exception)\b"), "ERROR"),
    (
        re.compile(
            r"^\s*(error|err)\b|\berror:|traceback|^failed|\bfailed\b|out of memory",
            re.I,
        ),
        "ERROR",
    ),
    (re.compile(r"warn|retry|refused|blocked", re.I), "WARNING"),
    (re.compile(r"^(skip|progress) "), "DEBUG"),
)
CONTINUATION = re.compile(r'^(\s+File "|\s{4,}\S|\s*\^+\s*$|\w+Error\b|\w+Exception\b)')


@dataclass(frozen=True)
class LogLine:
    time: float | None
    level: str
    text: str


def classify(text: str, previous: str | None) -> str:
    if previous in ("ERROR", "CRITICAL") and CONTINUATION.match(text):
        return previous
    for pattern, level in RULES:
        if pattern.search(text):
            return level
    return "INFO"


class LogTail:
    def __init__(self, path: Path, keep: int = 5000):
        self.path = path
        self.lines: deque[LogLine] = deque(maxlen=keep)
        self.offset = 0
        self.inode = None
        self.partial = b""

    def read(self) -> list[LogLine]:
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            return []
        backlog = False
        if stat.st_ino != self.inode or stat.st_size < self.offset:
            self.offset, self.inode, self.partial = 0, stat.st_ino, b""
            self.lines.clear()
            self.offset = max(0, stat.st_size - 512 * 1024)
            backlog = True
        with self.path.open("rb") as handle:
            handle.seek(self.offset)
            chunk = handle.read()
        self.offset += len(chunk)
        data = self.partial + chunk
        complete, _, self.partial = data.rpartition(b"\n")
        if not complete:
            return []
        now = None if backlog else time.time()
        previous = self.lines[-1].level if self.lines else None
        added = []
        for raw in complete.decode("utf-8", errors="replace").split("\n"):
            for part in raw.split("\r")[-1:]:
                level = classify(part, previous)
                line = LogLine(now, level, part)
                self.lines.append(line)
                added.append(line)
                previous = level
        return added


def select(lines, minimum: str = "DEBUG", query: str = "") -> list[LogLine]:
    rank = LEVELS.index(minimum) if minimum in LEVELS else 0
    query = query.lower()
    return [
        line
        for line in lines
        if LEVELS.index(line.level) >= rank
        and (not query or query in line.text.lower())
    ]
