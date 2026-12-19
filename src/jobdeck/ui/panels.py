import math
import time

from rich import box
from rich.console import Console, ConsoleOptions, Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from textual.renderables.digits import Digits

from jobdeck.ui import charts
from jobdeck.monitor import fmt
from jobdeck import profile
from jobdeck.ui import palette as P
from jobdeck.host.collectors import HostSample
from jobdeck.monitor.diagnostics import Finding
from jobdeck.monitor.snapshot import JobSnapshot

STATE_STYLE = P.STATE
STATE_ICON = {"running": "●", "finished": "✓", "stopped": "■"}
LEVEL_STYLE = {
    "DEBUG": P.MUTED,
    "INFO": P.TEXT,
    "WARNING": P.YELLOW,
    "ERROR": P.RED,
    "CRITICAL": f"bold {P.RED}",
}
SERIES_COLORS = P.SERIES
NA = Text("N/A", style=P.MUTED)
WIDE = 96
DIGITS = set(" 0123456789+-:")


class Row:
    def __init__(self, cards: list[Panel], stacked: bool = False, gap: int = 1):
        self.cards, self.stacked, self.gap = cards, stacked, gap

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        if self.stacked or len(self.cards) == 1:
            yield from self.cards
            return
        count = len(self.cards)
        room = options.max_width - self.gap * (count - 1)
        widths = [room // count + (i < room % count) for i in range(count)]
        tallest = max(
            len(console.render_lines(card, options.update(width=w, height=None)))
            for card, w in zip(self.cards, widths)
        )
        grid = Table.grid(padding=(0, self.gap))
        for card, w in zip(self.cards, widths):
            card.height = tallest
            grid.add_column(width=w)
        grid.add_row(*self.cards)
        yield grid


def card(
    body: RenderableType,
    title: str | Text,
    subtitle: str | Text | None = None,
    border: str = P.LINE,
) -> Panel:
    if isinstance(title, str):
        title = Text(f" {title} ", style=f"bold {P.BLUE}")
    return Panel(
        body,
        title=title,
        title_align="left",
        subtitle=subtitle,
        subtitle_align="right",
        box=box.ROUNDED,
        border_style=border,
        padding=(0, 1),
    )


def pill(label: str, color: str) -> Text:
    return Text(f" {label} ", style=f"bold {P.BACKGROUND} on {color}")


def clock_tile(label: str, value: str, color: str = P.TEXT) -> Panel:
    if value.count(":") == 2:
        head, _, tail = value.rpartition(":")
        return tile(label, head, f":{tail}", color)
    return tile(label, value, "", color)


def _digits_width(value: str, unit: str) -> int:
    return sum(1 if ch in ": " else 3 for ch in value) + len(unit) + 1


def stat_tiles(stats, width: int):
    inner = (width - 4) // len(stats) - 6
    if all(_digits_width(v, u) <= inner for _, v, u, _ in stats if v):
        return Row(
            [
                (
                    clock_tile(label, value, color)
                    if ":" in value
                    else tile(label, value, unit, color)
                )
                for label, value, unit, color in stats
            ]
        )
    grid = Table.grid(padding=(0, 3), expand=True)
    for _ in stats:
        grid.add_column(no_wrap=True, ratio=1)
    grid.add_row(*[Text(label, style=P.DIM) for label, _, _, _ in stats])
    grid.add_row(
        *[
            Text.assemble(
                (value or "N/A", f"bold {color}" if value else P.MUTED),
                (f" {unit}" if value and unit else "", P.DIM),
            )
            for _, value, unit, color in stats
        ]
    )
    return card(grid, "Summary")


def tile(label: str, value: str, unit: str = "", color: str = P.TEXT) -> Panel:
    if value and set(value) <= DIGITS:
        big = Digits(value, style=f"bold {color}")
    else:
        big = Text(f"\n{value or 'N/A'}", style=f"bold {color}" if value else P.MUTED)
    grid = Table.grid(padding=(0, 1))
    grid.add_column(no_wrap=True)
    grid.add_column(vertical="bottom", no_wrap=True)
    grid.add_row(big, Text(unit, style=P.DIM))
    return card(grid, Text(f" {label} ", style=P.DIM))


def size(value: float | None) -> str:
    if value is None:
        return "N/A"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return "N/A"


def number(value: float | None, digits: int = 4) -> str:
    if value is None:
        return "N/A"
    if not math.isfinite(value):
        return str(value)
    if abs(value) >= 1000:
        return f"{value:,.1f}"
    return f"{value:.{digits}g}"


def signed(value: float) -> str:
    return ("+" if value >= 0 else "-") + number(abs(value))


def stamp(seconds: float | None) -> str:
    if not seconds:
        return "N/A"
    return time.strftime("%a %d %b %H:%M:%S", time.localtime(seconds))


def state_text(job: JobSnapshot) -> Text:
    return Text(
        f"{STATE_ICON[job.state]} {job.state}", style=STATE_STYLE.get(job.state, "")
    )


def state_pill(job: JobSnapshot) -> Text:
    return pill(
        f"{STATE_ICON[job.state]} {job.state}", STATE_STYLE.get(job.state, P.DIM)
    )


def header(running: int, services: int, paused: bool, width: int = 200) -> Table:
    left = Text(no_wrap=True)
    left.append_text(pill(f"◆ {profile.current().name}", P.BLUE))
    left.append("  job monitor  " if width >= 96 else " ", style=f"bold {P.TEXT}")
    left.append_text(
        Text(
            f" ● {running} running ",
            style=(
                f"bold {P.CYAN} on {P.BOOST}" if running else f"{P.MUTED} on {P.BOOST}"
            ),
        )
    )
    left.append(" ")
    noun = "service" if services == 1 else "services"
    left.append_text(Text(f" {services} {noun} ", style=f"{P.DIM} on {P.BOOST}"))
    if paused:
        left.append(" ")
        left.append_text(pill("⏸ paused", P.YELLOW))
    right = Text(no_wrap=True, justify="right")
    if width >= 96:
        right.append(time.strftime("%a %d %b  "), style=P.MUTED)
    right.append(time.strftime("%H:%M:%S"), style=f"bold {P.TEXT}")
    grid = Table.grid(expand=True)
    grid.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
    grid.add_column(justify="right", no_wrap=True)
    grid.add_row(left, right)
    return grid


def job_row(job: JobSnapshot) -> tuple:
    done = len(job.steps)
    total = len(job.data.get("plan_s", {})) or done
    fraction = job.fraction
    progress = Text(no_wrap=True)
    if fraction is not None:
        progress.append_text(charts.bar(fraction, 6, P.STATE_RAMP[job.state]))
        progress.append(f" {fraction:4.0%}", style=P.DIM)
    return (
        Text(STATE_ICON[job.state], style=STATE_STYLE[job.state]),
        Text(job.key, style=f"bold {P.TEXT}" if job.running else P.DIM),
        Text(job.device or "", style=P.MAGENTA),
        Text(f"{done}/{total}" if total else "", style=P.DIM),
        progress,
    )


def host_mini(host: HostSample | None, history: list[HostSample]) -> Panel:
    if host is None:
        return card(Text("Collecting the first sample…", style=P.MUTED), "Host")
    grid = Table.grid(padding=(0, 1))
    grid.add_column(width=4, style=P.DIM)
    grid.add_column(no_wrap=True)
    grid.add_column(no_wrap=True, justify="right", style=P.TEXT)
    memory = host.memory_used / host.memory_total
    disk = host.disk_used / host.disk_total
    grid.add_row(
        "CPU",
        charts.bar(host.cpu_percent / 100, 22, P.LOAD_RAMP),
        f"{host.cpu_percent:3.0f}%",
    )
    grid.add_row("MEM", charts.bar(memory, 22, P.LOAD_RAMP), f"{memory:4.0%}")
    grid.add_row("DISK", charts.bar(disk, 22, P.LOAD_RAMP), f"{disk:4.0%}")
    values = [s.cpu_percent for s in history][-36:]
    trend = Text(fmt.sparkline(values).plain if len(values) > 1 else "", style=P.CYAN)
    load = f"load {host.load[0]:.2f}" if host.load else ""
    return card(Group(grid, trend), "Host", Text(f" {load} ", style=P.MUTED))


def overview(job: JobSnapshot, now: float, width: int) -> Group:
    stacked = width < WIDE
    info = job.info
    color = STATE_STYLE.get(job.state, P.CYAN)
    done = len(job.steps)
    planned = len(job.data.get("plan_s", {}))
    percent = f"{job.fraction * 100:.0f}" if job.fraction is not None else ""
    stats = (
        ("Progress", percent, "%" if percent else "", color),
        ("Steps", str(done), f"of {planned}" if planned else "", P.TEXT),
        ("Elapsed", fmt.clock(job.elapsed), "", P.TEXT),
        ("Time left", fmt.clock(job.eta_s) if job.running else "", "", P.CYAN),
    )
    tiles = stat_tiles(stats, width)
    grid = Table.grid(padding=(0, 2), expand=True)
    grid.add_column(style=P.MUTED, no_wrap=True, min_width=9)
    grid.add_column(no_wrap=True, overflow="ellipsis", style=P.TEXT, ratio=1)
    run_id = f"{time.strftime('%Y%m%dT%H%M%S', time.localtime(job.started))}"
    if info.get("pid"):
        run_id += f"-{info['pid']}"
    eta = job.started + job.elapsed + job.eta_s if job.running else None
    argv = " ".join(info.get("argv", [])) if info.get("argv") else "N/A"
    for label, value in (
        ("Title", job.title),
        ("Device", job.device or "host"),
        ("Run", run_id),
        ("PID", ", ".join(map(str, job.pids)) or "none"),
        ("Started", stamp(job.started)),
        ("Done at", stamp(eta) if eta else (stamp(job.ended) if job.ended else "N/A")),
        ("Commit", info.get("commit") or "N/A"),
        ("Layout", job.layout or "N/A"),
        ("Arguments", argv),
    ):
        grid.add_row(label, value)
    inner = (width - 1) // 2 - 4 if not stacked else width - 4
    run = card(grid, Text(f" {job.key} ", style=f"bold {P.BLUE}"), state_pill(job))
    progress = card(progress_block(job, now, inner), "Progress")
    return Group(tiles, Row([run, progress], stacked=stacked), recent_steps(job))


def recent_steps(job: JobSnapshot, count: int = 8) -> Panel:
    table = Table(box=None, padding=(0, 2), expand=True, header_style=f"bold {P.MUTED}")
    table.add_column("", width=1, no_wrap=True)
    table.add_column("Step", no_wrap=True, overflow="ellipsis", ratio=3)
    table.add_column("Result", no_wrap=True, overflow="ellipsis", ratio=4)
    table.add_column("Time", justify="right", no_wrap=True, style=P.DIM)
    for step in job.steps[-count:]:
        mark = Text("✗", style=P.RED) if step.failed else Text("✓", style=P.GREEN)
        table.add_row(
            mark,
            Text(fmt.compact(step.name), style=P.TEXT),
            Text(step.text, style=P.RED if step.failed else P.DIM),
            fmt.clock(step.seconds) if step.seconds else "",
        )
    if not job.steps:
        table.add_row("", Text("No step has finished yet.", style=P.MUTED), "", "")
    failed = sum(s.failed for s in job.steps)
    note = f" {len(job.steps)} done" + (f" · {failed} failed " if failed else " ")
    return card(table, "Recent steps", Text(note, style=P.RED if failed else P.MUTED))


def progress_block(job: JobSnapshot, now: float, width: int) -> Table:
    bar_width = max(min(width - 30, 60), 8)
    total = Table.grid(padding=(0, 1))
    total.add_column(min_width=10, style=P.MUTED, no_wrap=True)
    total.add_column(no_wrap=True, max_width=max(width - 13, 10), overflow="ellipsis")
    total.add_column(no_wrap=True, style=P.DIM)
    done = len(job.steps)
    planned = len(job.data.get("plan_s", {}))
    total.add_row(
        "Overall",
        charts.bar(job.fraction, bar_width, P.STATE_RAMP.get(job.state, (P.CYAN,))),
        f"{done}/{planned}" if planned else "",
    )
    data = job.data
    if job.running and data.get("trace"):
        fraction, label, times = fmt.progress(
            data | {"planned": data["plan_s"].get(data["trace"])}, now
        )
        total.add_row(
            "Step", charts.bar(fraction, bar_width, (P.MAGENTA, P.BLUE)), times
        )
        total.add_row("", "", "")
        total.add_row(
            "Now",
            Text(
                fmt.compact(data["trace"]), style=f"bold {P.TEXT}", overflow="ellipsis"
            ),
            "",
        )
        total.add_row("", Text(label, style=P.DIM, overflow="ellipsis"), "")
    if job.batch and job.running:
        batch = job.batch
        total.add_row(
            "Batch",
            charts.bar(
                batch["batch"] / max(batch["batches"], 1), bar_width, (P.TEAL, P.CYAN)
            ),
            f"epoch {batch['epoch']}  {batch['batch']}/{batch['batches']}",
        )
    if job.epochs and job.running:
        last = job.epochs[-1]
        rate = last.samples / last.seconds if last.seconds else None
        per_batch = last.seconds / last.batches if last.batches else None
        total.add_row(
            "Throughput",
            Text(
                f"{number(rate, 5)} samples/s   "
                f"{number(per_batch * 1000 if per_batch else None, 4)} ms/batch",
                style=P.DIM,
            ),
            "",
        )
    return total


def services(jobs: list[JobSnapshot], now: float) -> Panel:
    table = Table(box=None, padding=(0, 2), expand=True, header_style=f"bold {P.MUTED}")
    table.add_column("Service", style=P.TEXT, no_wrap=True)
    table.add_column("State", no_wrap=True)
    table.add_column("Last result", overflow="ellipsis", no_wrap=True, style=P.DIM)
    table.add_column("Up", justify="right", style=P.DIM, no_wrap=True)
    for job in jobs:
        last = job.steps[-1].text if job.steps else ""
        table.add_row(
            job.title.split("  ")[0], state_text(job), last, fmt.clock(job.elapsed)
        )
    return card(table, "Services", Text(f" {len(jobs)} running ", style=P.MUTED))


def findings(found: list[Finding]) -> Text:
    text = Text(no_wrap=True, overflow="ellipsis")
    for index, finding in enumerate(found[:3]):
        if index:
            text.append("   ")
        style = f"bold {P.RED}" if finding.level == "error" else P.YELLOW
        mark = "✗" if finding.level == "error" else "⚠"
        tag = "" if finding.confirmed else " (suspected)"
        who = f"{finding.job}: " if finding.job else ""
        text.append(f"{mark} {who}{finding.text}{tag}", style=style)
    if len(found) > 3:
        text.append(f"   +{len(found) - 3} more", style=P.DIM)
    return text


COLUMNS = (
    ("Metric", "left", 0),
    ("Current", "right", 0),
    ("Δ previous", "right", 0),
    ("Best", "right", 0),
    ("Best at", "right", 1),
    ("Mean", "right", 1),
    ("Goal", "left", 1),
    ("Trend", "left", 0),
)


def metric_table(job: JobSnapshot, width: int = 200) -> Panel:
    wide = width >= WIDE
    keep = [wide or not optional for _, _, optional in COLUMNS]
    table = Table(box=None, padding=(0, 2), expand=True, header_style=f"bold {P.MUTED}")
    for (column, justify, _), shown in zip(COLUMNS, keep):
        if shown:
            table.add_column(
                column,
                justify=justify,
                no_wrap=True,
                overflow="ellipsis",
                ratio=1 if column == "Metric" else None,
                min_width=len(column) if column != "Metric" else 8,
            )
    for metric in job.metrics:
        current, previous = metric.current, metric.previous
        delta = NA
        if current is not None and previous is not None:
            change = current - previous
            good = (change < 0 and metric.direction == "min") or (
                change > 0 and metric.direction == "max"
            )
            style = P.GREEN if good else (P.RED if metric.direction else P.DIM)
            delta = Text(signed(change), style=style if change else P.MUTED)
        best = metric.best
        values = [v for _, v in metric.history]
        cells = (
            Text(metric.label, style=f"bold {P.TEXT}"),
            Text(number(current), style=f"bold {P.TEXT}"),
            delta,
            number(best[1]) if best else NA,
            str(best[0] + 1) if best else NA,
            Text(number(metric.mean), style=P.DIM),
            Text(
                {"min": "lower", "max": "higher"}.get(metric.direction, "none"),
                style=P.DIM,
            ),
            (
                Text(fmt.sparkline(values[-(24 if wide else 10) :]).plain, style=P.CYAN)
                if len(values) > 1
                else NA
            ),
        )
        table.add_row(*[cell for cell, shown in zip(cells, keep) if shown])
    if not job.metrics:
        table.add_row(Text("No metric is recorded for this job yet.", style=P.MUTED))
    return card(table, "Metrics")


def _chart_cards(
    specs: list[tuple[str, list]],
    width: int,
    height: int,
    window: int,
    space: int | None,
) -> list[RenderableType]:
    paired = width >= WIDE and len(specs) > 1
    rows = math.ceil(len(specs) / 2) if paired else len(specs)
    if space:
        height = max(4, min(22, space // max(rows, 1) - 2))
    half = (width - 1) // 2 - 4
    out = []
    for start in range(0, len(specs), 2 if paired else 1):
        group = specs[start : start + (2 if paired else 1)]
        inner = half if len(group) == 2 else width - 4
        cards = [
            card(
                charts.line_chart(series, inner, height, window),
                title,
                charts.legend(series),
            )
            for title, series in group
        ]
        out.append(Row(cards))
    return out


def metric_charts(
    job: JobSnapshot, width: int, height: int, window: int, space: int | None = None
) -> Group:
    specs = []
    head = []
    if job.epochs:
        trace = job.epochs[-1].trace
        epochs = [e for e in job.epochs if e.trace == trace]
        head.append(Text(f" Current run  {fmt.compact(trace)}", style=P.DIM))
        names = list(dict.fromkeys(k for e in epochs for k in e.values))
        chosen = profile.current()
        for i, key in enumerate(names[:4]):
            values = [e.values.get(key, math.nan) for e in epochs]
            label = chosen.label(key)
            specs.append(
                (label[:1].upper() + label[1:], [(label, SERIES_COLORS[i % 6], values)])
            )
        rates = [e.samples / e.seconds if e.seconds else math.nan for e in epochs]
        specs.append(("Throughput", [("samples/s", P.YELLOW, rates)]))
    else:
        for index, metric in enumerate(job.metrics[:4]):
            values = [v for _, v in metric.history]
            specs.append(
                (
                    f"{metric.label} per step",
                    [(metric.label, SERIES_COLORS[index % 6], values)],
                )
            )
        durations = [s.seconds for s in job.steps if s.seconds]
        if durations:
            specs.append(("Step latency", [("seconds per step", P.YELLOW, durations)]))
    if not specs:
        return Group(Text("No metric history yet.", style=P.MUTED))
    return Group(*head, *_chart_cards(specs, width, height, window, space))


def hardware(
    host: HostSample | None,
    history: list[HostSample],
    width: int,
    space: int | None = None,
) -> Group:
    if host is None:
        return Group(Text("Collecting the first sample…", style=P.MUTED))
    stacked = width < WIDE
    inner = width - 4 if stacked else (width - 1) // 2 - 4
    bar_width = max(min(inner - 32, 50), 8)
    cpu = Table.grid(padding=(0, 1))
    cpu.add_column(width=6, style=P.MUTED)
    cpu.add_column(no_wrap=True)
    cpu.add_column(no_wrap=True, style=P.TEXT)
    cpu.add_row(
        "Total",
        charts.bar(host.cpu_percent / 100, bar_width, P.LOAD_RAMP),
        f"{host.cpu_percent:.0f}%",
    )
    if host.load:
        cpu.add_row(
            "Load",
            Text("  ".join(f"{v:.2f}" for v in host.load), style=P.TEXT),
            Text("1 5 15 min", style=P.MUTED),
        )
    per_row = max(1, min(8, (inner + 2) // 16))
    cores = Table.grid(padding=(0, 2))
    for _ in range(per_row):
        cores.add_column(no_wrap=True)
    cells = []
    for index, value in enumerate(host.per_core):
        cell = Text(f"{index:>2} ", style=P.MUTED)
        cell.append_text(charts.bar(value / 100, 6, P.LOAD_RAMP))
        cell.append(f" {value:3.0f}%", style=P.DIM)
        cells.append(cell)
    for start in range(0, len(cells), per_row):
        row = cells[start : start + per_row]
        cores.add_row(*row, *[""] * (per_row - len(row)))
    memory = host.memory_used / host.memory_total
    disk = host.disk_used / host.disk_total
    storage = Table.grid(padding=(0, 1))
    storage.add_column(width=8, style=P.MUTED)
    storage.add_column(no_wrap=True)
    storage.add_column(no_wrap=True, style=P.TEXT)
    storage.add_row(
        "Memory",
        charts.bar(memory, bar_width, P.LOAD_RAMP),
        f"{size(host.memory_used)} / {size(host.memory_total)}",
    )
    storage.add_row(
        "Disk",
        charts.bar(disk, bar_width, P.LOAD_RAMP),
        f"{size(host.disk_free)} free",
    )
    notes = [
        Text(
            (
                f"I/O   read {size(host.read_rate)}/s   write {size(host.write_rate)}/s"
                if host.read_rate is not None
                else "I/O   N/A"
            ),
            style=P.DIM,
            no_wrap=True,
            overflow="ellipsis",
        )
    ]
    for item in host.gpus or []:
        used = (
            item.memory_used / item.memory_total
            if item.memory_used is not None and item.memory_total
            else None
        )
        storage.add_row(
            f"GPU {item.index}",
            charts.bar(used, bar_width, P.LOAD_RAMP),
            f"{size(item.memory_used)} / {size(item.memory_total)}",
        )
        details = (
            f"use {item.utilization}%" if item.utilization is not None else "use N/A",
            f"{item.temperature:.0f} °C" if item.temperature is not None else "N/A",
            (
                f"{item.power_w:.0f} / {item.power_limit_w:.0f} W"
                if item.power_w is not None and item.power_limit_w
                else "N/A"
            ),
        )
        notes.append(
            Text(f"GPU {item.index} {item.name}   " + "   ".join(details), style=P.DIM)
        )
    if not host.gpus:
        notes.append(
            Text(
                f"GPU   {host.gpu_error or 'N/A'}",
                style=P.MUTED,
                no_wrap=True,
                overflow="ellipsis",
            )
        )
    top = Row(
        [
            card(
                Group(cpu, Text(""), cores),
                "CPU",
                Text(f" {host.cores} cores ", style=P.MUTED),
            ),
            card(Group(storage, Text(""), *notes), "Memory and disk"),
        ],
        stacked=stacked,
    )
    processes = Table(
        box=None, padding=(0, 2), header_style=f"bold {P.MUTED}", expand=True
    )
    processes.add_column("PID", no_wrap=True, min_width=6)
    processes.add_column(
        "Process", no_wrap=True, overflow="ellipsis", ratio=1, min_width=8
    )
    processes.add_column("CPU %", no_wrap=True, justify="right", min_width=5)
    processes.add_column("Memory", no_wrap=True, justify="right", min_width=8)
    processes.add_column("Threads", no_wrap=True, justify="right", min_width=7)
    for sample in host.processes.values():
        processes.add_row(
            Text(str(sample.pid), style=P.DIM),
            Text(sample.name, style=P.TEXT),
            f"{sample.cpu_percent:.0f}",
            size(sample.rss_bytes),
            str(sample.threads),
        )
    middle = card(
        (
            processes
            if host.processes
            else Text("No job process runs on this host.", style=P.MUTED)
        ),
        "Job processes",
        Text(f" {len(host.processes)} on this host ", style=P.MUTED),
    )
    series = [
        (
            "CPU %",
            P.CYAN,
            [s.cpu_percent for s in history],
        ),
        (
            "memory %",
            P.MAGENTA,
            [100 * s.memory_used / s.memory_total for s in history],
        ),
    ]
    core_rows = math.ceil(len(cells) / per_row)
    used = (2 + 3 + core_rows) + (3 + max(len(host.processes), 1))
    if stacked:
        used += 7
    height = max(4, min(20, (space or 0) - used - 2)) if space else 5
    chart = charts.line_chart(series, width - 4, height, bounds=(0, 100), fill=True)
    return Group(top, middle, card(chart, "History", charts.legend(series)))
