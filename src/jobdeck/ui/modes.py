import importlib.util
import sys
import time
from pathlib import Path

from jobdeck.monitor import fmt

MODES = ("auto", "dashboard", "inline", "plain", "off")


def resolve(mode: str, stream=sys.stdout) -> str:
    if mode != "auto":
        return mode
    if not stream.isatty():
        return "plain"
    return "dashboard" if importlib.util.find_spec("textual") else "inline"


def plain_lines(directory: Path, now: float | None = None) -> list[str]:
    from jobdeck.monitor import diagnostics
    from jobdeck.monitor.snapshot import Monitor

    now = now or time.time()
    jobs = Monitor(directory).snapshots(now)
    if not jobs:
        return [f"no job found in {directory}"]
    lines = []
    for job in jobs:
        done, total = len(job.steps), len(job.data.get("plan_s", {}))
        parts = [
            f"{job.key:<12}",
            f"{job.state:<8}",
            f"{done}/{total}" if total else "",
            f"{job.fraction:.0%}" if job.fraction is not None else "",
            f"elapsed {fmt.clock(job.elapsed)}",
        ]
        if job.running:
            parts.append(f"left {fmt.clock(job.eta_s)}")
        if job.device:
            parts.append(job.device)
        lines.append("  ".join(p for p in parts if p))
        if job.running and job.data.get("trace"):
            lines.append(
                f"    now   {fmt.compact(job.data['trace'])}: {job.data.get('phase')}"
            )
        if job.steps and not job.service:
            lines.append(
                f"    last  {fmt.compact(job.steps[-1].name)}: {job.steps[-1].text}"
            )
    for finding in diagnostics.evaluate(jobs, None, now):
        tag = "" if finding.confirmed else " (suspected)"
        who = f"{finding.job}: " if finding.job else ""
        lines.append(f"{finding.level.upper()}  {who}{finding.text}{tag}")
    return lines


def watch(
    directory: Path, mode: str = "auto", refresh_hz: float = 4.0, sample_s: float = 1.0
) -> None:
    chosen = resolve(mode)
    if chosen == "off":
        return
    if chosen == "plain":
        print("\n".join(plain_lines(directory)))
        return
    if chosen == "inline":
        from jobdeck.ui.inline import run

        run(directory, refresh_hz)
        return
    if not importlib.util.find_spec("textual"):
        print(
            'jobdeck: the dashboard needs Textual (pip install "jobdeck[tui]"); '
            "showing the inline view",
            file=sys.stderr,
        )
        from jobdeck.ui.inline import run as inline

        inline(directory, refresh_hz)
        return
    from jobdeck.ui.app import run

    run(directory, refresh_hz, sample_s)
