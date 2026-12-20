import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from jobdeck.report.events import EventLog, events_path

IDENTITY = ("job", "run", "log", "label")


def identity(**given: str | None) -> dict:
    found = {}
    for key in IDENTITY:
        value = given.get(key) or os.environ.get(f"JOBDECK_{key.upper()}")
        if value:
            found[key] = str(value)
    return found


def git_commit(directory: Path | None = None) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(directory or Path.cwd()), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None


class Progress:
    def __init__(
        self,
        path: Path,
        plan_s: dict[str, float],
        title: str,
        layout: str = "steps",
        device: str | None = None,
        service: bool = False,
        commit: str | None = None,
        job: str | None = None,
        run: str | None = None,
        log: str | None = None,
        label: str | None = None,
    ):
        self.path = Path(path)
        self.data = {
            "pid": os.getpid(),
            "host": socket.gethostname(),
            **identity(job=job, run=run, log=log, label=label),
            "device": device,
            "title": title,
            "layout": layout,
            "started": time.time(),
            "plan_s": dict(plan_s),
            "done": {},
            "trace": None,
            "finished": False,
        }
        if service:
            self.data["service"] = True
        self.events = EventLog(events_path(self.path))
        self._write()
        self._emit(
            "run_started",
            title=title,
            layout=layout,
            device=device,
            pid=os.getpid(),
            steps=len(plan_s),
            planned_s=sum(plan_s.values()),
            commit=commit or git_commit(),
            argv=sys.argv[1:],
        )

    @classmethod
    def in_directory(
        cls, directory: Path, name: str, plan_s: dict[str, float], title: str, **kwargs
    ) -> "Progress":
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        return cls(directory / f"{name}.json", plan_s, title, **kwargs)

    def phase(self, trace: str, name: str, seconds: float | None = None) -> None:
        now = time.time()
        if trace != self.data["trace"]:
            self.data["trace_started"] = now
        self.data.update(
            trace=trace, phase=name, phase_started=now, phase_seconds=seconds
        )
        self._write()
        self._emit("phase", trace=trace, name=name, seconds=seconds)

    def add(self, trace: str, seconds: float) -> None:
        self.data["plan_s"][trace] = seconds
        self._write()

    def replan(self, plan_s: dict[str, float]) -> None:
        self.data["plan_s"].update(plan_s)
        self._write()

    def finish_trace(self, trace: str, result: dict) -> None:
        self.data["done"][trace] = result
        self._write()
        self._emit("step_done", trace=trace, result=result)

    def alert(self, text: str | None) -> None:
        changed = text != self.data.get("alert")
        self.data["alert"] = text
        self._write()
        if changed:
            self._emit("alert", text=text)

    def event(self, kind: str, **fields) -> None:
        self._emit(kind, **fields)

    def close(self) -> None:
        self.data.update(finished=True, phase=None, trace=None, ended=time.time())
        self._write()
        self._emit("run_ended")

    def __enter__(self) -> "Progress":
        return self

    def __exit__(self, kind, error, trace) -> None:
        if error is not None:
            self.alert(f"{type(error).__name__}: {error}")
            return
        self.close()

    def _emit(self, kind: str, **fields) -> None:
        try:
            if kind == "run_started":
                self.events.start(**fields)
            else:
                self.events.emit(kind, **fields)
        except OSError as error:
            print(f"jobdeck events: {error}", file=sys.stderr)

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data))
        os.replace(temporary, self.path)
