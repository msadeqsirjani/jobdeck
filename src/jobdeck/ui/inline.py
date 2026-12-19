import time
from pathlib import Path

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from jobdeck.ui import charts
from jobdeck.monitor import diagnostics, fmt
from jobdeck import profile
from jobdeck.ui import palette as P
from jobdeck.monitor.snapshot import JobSnapshot, Monitor

ICON = {"running": "●", "finished": "✓", "stopped": "■"}


def _job(job: JobSnapshot, now: float) -> Panel:
    grid = Table.grid(padding=(0, 2), expand=True)
    grid.add_column(no_wrap=True, ratio=1)
    grid.add_column(no_wrap=True, justify="right")
    done, total = len(job.steps), len(job.data.get("plan_s", {}))
    grid.add_row(
        charts.bar(job.fraction, 40, P.STATE_RAMP[job.state]),
        Text(f"{done}/{total}" if total else "", style="bold"),
    )
    parts = [grid]
    if job.alert and job.running:
        parts.append(Text(f"⚠  {job.alert}", style=f"bold {P.RED}"))
    for step in job.steps[-3:]:
        mark, style = ("✗", P.RED) if step.failed else ("✓", P.GREEN)
        parts.append(
            Text.assemble(
                (f"{mark}  ", style),
                (fmt.compact(step.name), P.DIM),
                ("   " + step.text, style),
                no_wrap=True,
                overflow="ellipsis",
            )
        )
    if job.running and job.data.get("trace"):
        fraction, phase, times = fmt.progress(
            job.data | {"planned": job.data["plan_s"].get(job.data["trace"])}, now
        )
        line = Table.grid(padding=(0, 2), expand=True)
        line.add_column(no_wrap=True, ratio=1, overflow="ellipsis")
        line.add_column(no_wrap=True)
        line.add_column(no_wrap=True, justify="right")
        line.add_row(
            Text(f"●  {fmt.compact(job.data['trace'])}  {phase}", style=P.CYAN),
            charts.bar(fraction, 16, (P.MAGENTA, P.BLUE)),
            Text(times, style=P.DIM),
        )
        parts.append(line)
    title = Text.assemble((f" {job.title} ", f"bold {P.TEXT}"))
    if job.device:
        title.append(f" {job.device} ", style=f"bold {P.BACKGROUND} on {P.CYAN}")
    left = f" · {fmt.clock(job.eta_s)} left " if job.running else " "
    subtitle = Text.assemble(
        (f" {ICON[job.state]} {job.state} ", f"bold {P.STATE[job.state]}"),
        (f" {fmt.clock(job.elapsed)}{left}", P.DIM),
    )
    return Panel(
        Group(*parts),
        title=title,
        title_align="left",
        subtitle=subtitle,
        subtitle_align="right",
        border_style=P.RED if job.alert and job.running else P.STATE[job.state],
        box=box.ROUNDED,
        padding=(0, 1),
    )


def render(monitor: Monitor, now: float | None = None) -> Group:
    now = now or time.time()
    jobs = monitor.snapshots(now)
    work = [job for job in jobs if not job.service]
    running = [job for job in work if job.running]
    shown = running or work[:1]
    services = sum(j.service and j.running for j in jobs)
    header = Text.assemble(
        (f" ◆ {profile.current().name} ", f"bold {P.BACKGROUND} on {P.BLUE}"),
        (f"  {len(running)} running", P.CYAN if running else P.MUTED),
        (f" · {services} service{'' if services == 1 else 's'}", P.MUTED),
    )
    parts = [header, Text("")]
    if not shown:
        parts.append(Text(f"No job found in {monitor.directory}.", style=P.MUTED))
    for job in shown:
        parts.append(_job(job, now))
    for finding in diagnostics.evaluate(jobs, None, now)[:3]:
        style = P.RED if finding.level == "error" else P.YELLOW
        parts.append(Text(f"⚠  {finding.job or 'host'}: {finding.text}", style=style))
    return Group(*parts)


def run(directory: Path, refresh_hz: float = 2.0) -> None:
    from rich.live import Live

    monitor = Monitor(directory)
    period = 1.0 / max(refresh_hz, 0.5)
    try:
        with Live(
            render(monitor), console=Console(), refresh_per_second=refresh_hz
        ) as live:
            while True:
                time.sleep(period)
                live.update(render(monitor))
    except KeyboardInterrupt:
        pass
