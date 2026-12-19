import threading
import time
from pathlib import Path

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.css.query import NoMatches
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.widgets import (
    DataTable,
    Footer,
    Input,
    RichLog,
    Select,
    Static,
    TabbedContent,
    TabPane,
)

from jobdeck.monitor import diagnostics, fmt, logtail
from jobdeck.ui import panels
from jobdeck import profile
from jobdeck.ui import palette as P
from jobdeck.host.collectors import HostCollector
from jobdeck.monitor.snapshot import Monitor

TABS = ("overview", "metrics", "hardware", "history", "logs", "artifacts")
NARROW = 110
MIN_WIDTH, MIN_HEIGHT = 60, 16
THEME = Theme(
    name="jobdeck-night",
    primary=P.CYAN,
    secondary=P.BLUE,
    accent=P.MAGENTA,
    warning=P.YELLOW,
    error=P.RED,
    success=P.GREEN,
    foreground=P.TEXT,
    background=P.BACKGROUND,
    surface=P.SURFACE,
    panel=P.PANEL,
    boost=P.BOOST,
    dark=True,
)
HELP = """[b]Keys[/b]

  1 to 6     Overview, metrics, hardware, history, logs, artifacts
  ↑ ↓        Select a job in the list (or scroll the focused panel)
  Tab        Move the focus
  /          Search the log
  Space      Pause the screen updates (the jobs keep running)
  r          Refresh now
  s          Smooth the charts on or off
  h          This help
  q          Quit the monitor (the jobs keep running)

jobdeck only reads the job files in the watched folder.
It never starts or stops a job, and closing it leaves every job running."""


class HelpScreen(ModalScreen):
    BINDINGS = [Binding("escape,h,q", "dismiss", "Close")]

    def compose(self) -> ComposeResult:
        yield Static(HELP, id="help")


class Feed:
    def __init__(self, directory: Path, sample_s: float):
        self.monitor = Monitor(directory)
        self.host = HostCollector(directory, sample_s)
        self.sample_s = sample_s
        self.lock = threading.Lock()
        self.jobs = []
        self.findings = []
        self.generation = 0
        self.error = None
        self._stop = threading.Event()

    def start(self) -> None:
        self.host.start()
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self.host.stop()

    def collect(self) -> None:
        try:
            now = time.time()
            jobs = self.monitor.snapshots(now)
            self.host.watch({pid for job in jobs for pid in job.pids})
            found = diagnostics.evaluate(jobs, self.host.latest(), now)
            with self.lock:
                self.jobs, self.findings, self.error = jobs, found, None
                self.generation += 1
        except Exception as error:
            with self.lock:
                self.error = f"{type(error).__name__}: {error}"

    def _run(self) -> None:
        while not self._stop.is_set():
            self.collect()
            self._stop.wait(self.sample_s)


class MonitorApp(App):
    TITLE = "jobdeck"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { layout: vertical; background: $background; }
    #top { height: 1; background: $panel; padding: 0 1; }
    #alerts { height: auto; max-height: 2; padding: 0 1; display: none; background: $error 12%; }
    #alerts.shown { display: block; }
    #small { display: none; height: 1fr; content-align: center middle; color: $warning; }
    #small.shown { display: block; }
    #body.small { display: none; }
    #body { height: 1fr; padding: 1 1 0 1; }
    #jobs { width: 52; margin: 0 1 0 0; }
    #jobs.hidden { display: none; }
    #job-list {
        height: auto; max-height: 1fr; padding: 0 1;
        border: round #3b4261; border-title-color: #7aa2f7; border-title-style: bold;
        border-subtitle-color: #565f89; background: $surface;
    }
    #job-list:focus-within { border: round $primary; }
    #host-card { height: auto; margin: 1 0 0 0; }
    DataTable { background: transparent; scrollbar-size-vertical: 1; }
    #job-table { scrollbar-size-horizontal: 0; }
    DataTable > .datatable--header { background: transparent; color: #565f89; text-style: bold; }
    DataTable > .datatable--cursor { background: #2a2e44; color: $foreground; text-style: bold; }
    DataTable:focus > .datatable--cursor { background: #364a82; }
    DataTable > .datatable--hover { background: #222436; }
    TabbedContent { width: 1fr; }
    Tabs { background: $background; }
    Tab { color: #565f89; padding: 0 2; }
    Tab.-active { color: $foreground; text-style: bold; }
    Tab:hover { color: $foreground; }
    Underline > .underline--bar { color: $secondary; background: #222436; }
    TabPane { padding: 1 0 0 0; }
    VerticalScroll, RichLog, DataTable {
        scrollbar-size-vertical: 1; scrollbar-size-horizontal: 1;
        scrollbar-color: #3b4261; scrollbar-color-hover: #565f89; scrollbar-color-active: #7aa2f7;
        scrollbar-background: $surface; scrollbar-background-hover: $surface; scrollbar-background-active: $surface;
        scrollbar-corner-color: $surface;
    }
    #history-table, #artifact-table, #log-view {
        border: round #3b4261; border-title-color: #7aa2f7; border-title-style: bold;
        border-subtitle-color: #565f89; background: $surface; padding: 0 1;
    }
    #history-table { height: 1fr; }
    #log-bar { height: 3; }
    #log-search { width: 1fr; border: round #3b4261; background: $surface; }
    #log-search:focus { border: round $primary; }
    #log-level { width: 22; }
    #artifact-note { padding: 0 1 1 1; }
    Footer { background: $panel; }
    #help { width: 72; height: auto; border: round $secondary; padding: 1 2; background: $panel; }
    HelpScreen { align: center middle; background: $background 60%; }
    """
    BINDINGS = [
        Binding("1", "tab('overview')", "Overview"),
        Binding("2", "tab('metrics')", "Metrics"),
        Binding("3", "tab('hardware')", "Hardware"),
        Binding("4", "tab('history')", "History"),
        Binding("5", "tab('logs')", "Logs"),
        Binding("6", "tab('artifacts')", "Artifacts"),
        Binding("slash", "search", "Search", show=False),
        Binding("space", "pause", "Pause", show=False),
        Binding("r", "refresh", "Refresh", show=False),
        Binding("s", "smooth", "Smooth", show=False),
        Binding("h", "help", "Help"),
        Binding("q", "quit", "Quit"),
        Binding("ctrl+c", "quit", "Quit", show=False, priority=True),
    ]

    def __init__(
        self,
        directory: Path = Path("logs"),
        refresh_hz: float = 4.0,
        sample_s: float = 1.0,
    ):
        super().__init__()
        self.register_theme(THEME)
        self.theme = THEME.name
        self.feed = Feed(Path(directory), sample_s)
        self.refresh_s = 1.0 / max(refresh_hz, 0.5)
        self.paused = False
        self.window = 1
        self.selected: str | None = None
        self.shown_generation = -1
        self.tails: dict[str, logtail.LogTail] = {}
        self.log_key = None
        self.log_filter = ("DEBUG", "")
        self.history_sort: tuple[int, bool] = (0, False)
        self.history_rows: list[tuple] = []

    def compose(self) -> ComposeResult:
        yield Static(id="top")
        yield Static(id="alerts")
        yield Static(
            f"Enlarge the window to at least {MIN_WIDTH} × {MIN_HEIGHT}.", id="small"
        )
        with Horizontal(id="body"):
            with Vertical(id="jobs"):
                with Vertical(id="job-list"):
                    yield DataTable(
                        id="job-table", cursor_type="row", zebra_stripes=False
                    )
                yield Static(id="host-card")
            with TabbedContent(id="tabs", initial="overview"):
                with TabPane("1 Overview", id="overview"):
                    with VerticalScroll():
                        yield Static(id="overview-body")
                        yield Static(id="services-body")
                with TabPane("2 Metrics", id="metrics"):
                    with VerticalScroll():
                        yield Static(id="metric-table")
                        yield Static(id="metric-charts")
                with TabPane("3 Hardware", id="hardware"):
                    with VerticalScroll():
                        yield Static(id="hardware-body")
                with TabPane("4 History", id="history"):
                    yield DataTable(id="history-table", cursor_type="row")
                with TabPane("5 Logs", id="logs"):
                    with Horizontal(id="log-bar"):
                        yield Input(placeholder="search the log", id="log-search")
                        yield Select(
                            [(level, level) for level in logtail.LEVELS],
                            value="DEBUG",
                            allow_blank=False,
                            id="log-level",
                        )
                    yield RichLog(
                        id="log-view", max_lines=5000, wrap=False, markup=False
                    )
                with TabPane("6 Artifacts", id="artifacts"):
                    with VerticalScroll():
                        yield Static(id="artifact-note")
                        yield DataTable(id="artifact-table", cursor_type="row")
        yield Footer(compact=True)

    def on_mount(self) -> None:
        table = self.query_one("#job-table", DataTable)
        for column in ("", "Job", "Device", "Steps", "Progress"):
            table.add_column(column)
        self.query_one("#job-list").border_title = "Jobs"
        for name, title in (
            ("#history-table", "History"),
            ("#log-view", "Log"),
            ("#artifact-table", "Artifacts"),
        ):
            self.query_one(name).border_title = title
        self.feed.start()
        self.feed.collect()
        self.set_interval(self.refresh_s, self.render_now)
        self.render_now(force=True)

    def on_unmount(self) -> None:
        self.feed.stop()

    def on_resize(self, event) -> None:
        try:
            self.layout_for(event.size.width, event.size.height)
        except NoMatches:
            return

    def layout_for(self, width: int, height: int) -> None:
        self.query_one("#jobs").set_class(width < NARROW, "hidden")
        small = width < MIN_WIDTH or height < MIN_HEIGHT
        self.query_one("#small").set_class(small, "shown")
        self.query_one("#body").set_class(small, "small")

    def action_tab(self, tab: str) -> None:
        self.query_one("#tabs", TabbedContent).active = tab
        self.render_now(force=True)

    def action_search(self) -> None:
        self.action_tab("logs")
        self.query_one("#log-search", Input).focus()

    def action_pause(self) -> None:
        self.paused = not self.paused
        self.render_top()

    def action_refresh(self) -> None:
        self.feed.collect()
        self.render_now(force=True)

    def action_smooth(self) -> None:
        self.window = 1 if self.window > 1 else 5
        self.render_now(force=True)

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id == "job-table" and event.row_key is not None:
            if self.selected != event.row_key.value:
                self.selected = event.row_key.value
                self.render_now(force=True)

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        if event.data_table.id != "history-table":
            return
        column, reverse = self.history_sort
        self.history_sort = (
            event.column_index,
            not reverse if column == event.column_index else False,
        )
        self.fill_history(force=True)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "log-search":
            self.log_filter = (self.log_filter[0], event.value)
            self.fill_logs(rewrite=True)

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "log-level":
            self.log_filter = (str(event.value), self.log_filter[1])
            self.fill_logs(rewrite=True)

    def current(self):
        with self.feed.lock:
            jobs, findings, generation, error = (
                list(self.feed.jobs),
                list(self.feed.findings),
                self.feed.generation,
                self.feed.error,
            )
        return jobs, findings, generation, error

    def job(self, jobs):
        work = [j for j in jobs if not j.service]
        chosen = next((j for j in jobs if j.key == self.selected), None)
        if chosen is None and work:
            chosen = work[0]
            self.selected = chosen.key
        return chosen

    def render_top(self, jobs=None) -> None:
        jobs = jobs if jobs is not None else self.current()[0]
        running = sum(j.running and not j.service for j in jobs)
        services = sum(j.running and j.service for j in jobs)
        self.query_one("#top", Static).update(
            panels.header(running, services, self.paused, self.size.width)
        )

    def render_now(self, force: bool = False) -> None:
        try:
            self.draw(force)
        except NoMatches:
            return

    def draw(self, force: bool = False) -> None:
        jobs, found, generation, error = self.current()
        self.render_top(jobs)
        if self.paused and not force:
            return
        alerts = self.query_one("#alerts", Static)
        if error:
            found = [
                diagnostics.Finding("error", True, None, f"monitor: {error}")
            ] + found
        alerts.set_class(bool(found), "shown")
        alerts.update(panels.findings(found) if found else "")
        fresh = generation != self.shown_generation
        self.shown_generation = generation
        self.fill_jobs(jobs, fresh or force)
        job = self.job(jobs)
        tab = self.query_one("#tabs", TabbedContent).active
        width = max(self.query_one("#tabs").size.width - 2, 40)
        space = max(self.query_one("#tabs").size.height - 4, 10)
        now = time.time()
        host = self.feed.host
        if not self.query_one("#jobs").has_class("hidden"):
            self.query_one("#host-card", Static).update(
                panels.host_mini(host.latest(), host.series())
            )
        if tab == "overview":
            if job:
                self.query_one("#overview-body", Static).update(
                    panels.overview(job, now, width)
                )
            helpers = [j for j in jobs if j.service and j.running]
            self.query_one("#services-body", Static).update(
                panels.services(helpers, now) if helpers else ""
            )
        elif tab == "metrics" and job:
            self.query_one("#metric-table", Static).update(
                panels.metric_table(job, width)
            )
            self.query_one("#metric-charts", Static).update(
                panels.metric_charts(
                    job, width, 6, self.window, space - 4 - len(job.metrics)
                )
            )
        elif tab == "hardware":
            self.query_one("#hardware-body", Static).update(
                panels.hardware(host.latest(), host.series(), width, space)
            )
        elif tab == "history" and (fresh or force):
            self.fill_history(force=force)
        elif tab == "logs":
            self.fill_logs()
        elif tab == "artifacts" and job and (fresh or force):
            self.fill_artifacts(job)

    def fill_jobs(self, jobs, changed: bool) -> None:
        if not changed:
            return
        table = self.query_one("#job-table", DataTable)
        running = sum(j.running and not j.service for j in jobs)
        self.query_one("#job-list").border_subtitle = (
            f"{running} running · {len(jobs)} jobs"
        )
        keys = [j.key for j in jobs]
        existing = [row.value for row in table.rows]
        if existing != keys:
            table.clear()
            for job in jobs:
                table.add_row(*panels.job_row(job), key=job.key)
            if self.selected in keys:
                table.move_cursor(row=keys.index(self.selected))
            return
        for job in jobs:
            for column, value in zip(table.columns, panels.job_row(job)):
                table.update_cell(job.key, column, value)

    def fill_history(self, force: bool = False) -> None:
        jobs = self.current()[0]
        job = self.job(jobs)
        table = self.query_one("#history-table", DataTable)
        if job is None:
            return
        if job.epochs:
            names = list(dict.fromkeys(k for e in job.epochs for k in e.values))
            chosen = profile.current()
            columns = (
                "Run",
                "Epoch",
                *[chosen.label(name) for name in names],
                "Seconds",
                "Best",
            )
            key = diagnostics._score(job.epochs[-1].values)
            sign = 1 if key is None or chosen.direction(key) == "max" else -1
            best = {}
            for epoch in job.epochs:
                score = epoch.values.get(key) if key else None
                if score is not None and (
                    epoch.trace not in best
                    or sign * score > sign * best[epoch.trace][0]
                ):
                    best[epoch.trace] = (score, epoch.epoch)
            rows = [
                (
                    fmt.compact(e.trace),
                    e.epoch,
                    *[e.values.get(name) for name in names],
                    round(e.seconds, 1),
                    "★" if best.get(e.trace, (0, None))[1] == e.epoch else "",
                )
                for e in job.epochs
            ]
        else:
            columns = ("Step", "Result", "Seconds", "Finished")
            rows = [
                (
                    fmt.compact(s.name),
                    ("✗ " if s.failed else "") + s.text,
                    round(s.seconds, 1) if s.seconds else None,
                    (
                        time.strftime("%H:%M:%S", time.localtime(s.finished))
                        if s.finished
                        else ""
                    ),
                )
                for s in job.steps
            ]
        column, reverse = self.history_sort
        if column < len(columns):
            rows = sorted(
                rows,
                key=lambda r: (
                    r[column] is None,
                    r[column] if r[column] is not None else 0,
                ),
                reverse=reverse,
            )
        if (
            not force
            and rows == self.history_rows
            and len(table.columns) == len(columns)
        ):
            return
        self.history_rows = rows
        table.clear(columns=True)
        for name in columns:
            table.add_column(name)
        for row in rows:
            table.add_row(
                *[
                    (
                        panels.number(v)
                        if isinstance(v, float)
                        else ("" if v is None else str(v))
                    )
                    for v in row
                ]
            )

    def fill_logs(self, rewrite: bool = False) -> None:
        jobs = self.current()[0]
        job = self.job(jobs)
        if job is None:
            return
        log = self.query_one("#log-view", RichLog)
        tail = self.tails.setdefault(job.key, logtail.LogTail(job.log))
        added = tail.read()
        if self.log_key != job.key or rewrite:
            self.log_key = job.key
            log.clear()
            added = list(tail.lines)
        level, query = self.log_filter
        for line in logtail.select(added, level, query):
            when = (
                time.strftime("%H:%M:%S ", time.localtime(line.time))
                if line.time
                else " " * 9
            )
            text = Text(when, style=P.MUTED)
            text.append(f"{line.level:<8}", style=panels.LEVEL_STYLE[line.level])
            text.append(
                line.text,
                style=panels.LEVEL_STYLE[line.level] if line.level != "INFO" else "",
            )
            log.write(text)

    def fill_artifacts(self, job) -> None:
        note = self.query_one("#artifact-note", Static)
        table = self.query_one("#artifact-table", DataTable)
        table.clear(columns=True)
        if job.artifacts:
            note.update(
                Text(
                    "Files that this job reported with an artifact event.",
                    style=P.DIM,
                )
            )
            for name in ("Run", "File", "Size", "Saved"):
                table.add_column(name)
            for item in reversed(job.artifacts):
                table.add_row(
                    fmt.compact(item.get("trace", "")),
                    item.get("path", ""),
                    panels.size(item.get("bytes")),
                    time.strftime("%d %b %H:%M:%S", time.localtime(item["time"])),
                )
        else:
            note.update(
                Text(
                    "N/A: this job reported no artifact. Call Progress.event('artifact', "
                    "path=..., bytes=...) or TrainingEvents.artifact() to list saved files.",
                    style=P.MUTED,
                )
            )


def run(directory: Path, refresh_hz: float = 4.0, sample_s: float = 1.0) -> None:
    MonitorApp(directory, refresh_hz, sample_s).run()
