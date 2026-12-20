import asyncio
import json
import math
import os
import re
import time
from pathlib import Path

import pytest

from jobdeck import Profile, Progress, TrainingEvents, ValueRule, cli
from jobdeck.ui import charts
from jobdeck.host import collectors
from jobdeck.monitor import diagnostics, jobs, logtail
from jobdeck.ui import modes
from jobdeck import profile
from jobdeck.report.events import Event, EventLog, EventReader, events_path
from jobdeck.monitor.snapshot import JobTracker, Monitor, parse_values


@pytest.fixture(autouse=True)
def default_profile():
    profile.use(profile.DEFAULT)
    yield
    profile.use(profile.DEFAULT)


def start(directory: Path, name: str = "sweep", **kwargs) -> Progress:
    return Progress.in_directory(
        directory, name, {"a": 10.0, "b": 10.0, "c": 10.0}, "Test run", **kwargs
    )


def snapshot(directory: Path, key: str):
    return next(j for j in Monitor(directory).snapshots() if j.key == key)


def test_event_round_trip_and_non_finite():
    event = Event("epoch", 1.5, {"loss": math.nan, "epoch": 3})
    back = Event.from_json(event.to_json())
    assert back.kind == "epoch" and back.fields["epoch"] == 3
    assert back.fields["loss"] == "nan"
    assert Event.from_json("not json") is None
    assert Event.from_json('{"kind": "unknown", "time": 1}') is None


def test_reader_reads_increments_and_skips_partial_lines(tmp_path):
    path = tmp_path / "x.events.jsonl"
    log = EventLog(path)
    reader = EventReader(path)
    log.emit("phase", trace="a", name="capture")
    assert [e.fields["trace"] for e in reader.read()] == ["a"]
    with path.open("a") as handle:
        handle.write('{"kind": "phase", "time": 2, "trace": "b"')
    assert reader.read() == []
    with path.open("a") as handle:
        handle.write("}\n")
    assert [e.fields["trace"] for e in reader.read()] == ["b"]


def test_reader_restarts_after_rotation(tmp_path):
    path = tmp_path / "x.events.jsonl"
    log = EventLog(path, max_bytes=200)
    reader = EventReader(path)
    for index in range(20):
        log.emit("phase", trace=f"s{index}")
        reader.read()
    assert path.with_suffix(".old.jsonl").exists()
    log.emit("phase", trace="last")
    assert any(e.fields["trace"] == "last" for e in reader.read())


def test_progress_writes_state_pid_and_events(tmp_path):
    progress = start(tmp_path, device="gpu0")
    progress.phase("a", "capture", 5.0)
    progress.finish_trace("a", {"text": "loss=0.5"})
    progress.alert("blocked")
    progress.alert("blocked")
    progress.close()
    state = json.loads((tmp_path / "sweep.json").read_text())
    assert state["finished"] and state["device"] == "gpu0"
    assert state["pid"] == os.getpid() and state["host"]
    kinds = [e.kind for e in EventReader(events_path(tmp_path / "sweep.json")).read()]
    assert kinds == ["run_started", "phase", "step_done", "alert", "run_ended"]


def test_progress_context_manager_alerts_on_error(tmp_path):
    with pytest.raises(ValueError):
        with start(tmp_path) as progress:
            raise ValueError("bad input")
    state = json.loads((tmp_path / "sweep.json").read_text())
    assert state["alert"] == "ValueError: bad input" and not state["finished"]


def test_discovery_finds_jobs_and_skips_other_json(tmp_path):
    start(tmp_path, "train")
    (tmp_path / "notes.json").write_text('{"hello": 1}')
    (tmp_path / "broken.json").write_text("{")
    stems = [job.stem for job in jobs.Discovery(tmp_path).jobs()]
    assert stems == ["train"]
    assert jobs.Discovery(tmp_path / "missing").jobs() == []


def test_parts_of_one_job_merge_whatever_their_file_names(tmp_path):
    for k, name in enumerate(("first-card", "worker_b")):
        progress = Progress(
            tmp_path / f"{name}.json",
            {f"run{k}": 5.0},
            "Parts",
            job="train",
            run="r1",
            label=f"gpu {k}",
        )
        progress.finish_trace(f"run{k}", {"text": "loss=0.1"})
    found = jobs.Discovery(tmp_path).jobs()
    assert [(job.stem, len(job.parts)) for job in found] == [("train", 2)]
    job = snapshot(tmp_path, "train")
    assert job.running and len(job.steps) == 2


def test_an_old_state_does_not_hide_the_running_job(tmp_path):
    old = Progress(tmp_path / "train.json", {"old": 5.0}, "Old", job="train")
    old.close()
    state = json.loads(old.path.read_text())
    state["started"] -= 86400
    old.path.write_text(json.dumps(state))
    Progress(tmp_path / "train-part0.json", {"new": 5.0}, "New", job="train")
    (job,) = jobs.Discovery(tmp_path).jobs()
    assert [part.state.name for part in job.parts] == ["train-part0.json"]
    assert snapshot(tmp_path, "train").running


def test_a_launcher_sets_the_identity_through_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBDECK_JOB", "sweep")
    monkeypatch.setenv("JOBDECK_LOG", str(tmp_path / "out.txt"))
    Progress(tmp_path / "anything.json", {"a": 1.0}, "Env")
    (job,) = jobs.Discovery(tmp_path).jobs()
    assert job.stem == "sweep" and job.log == tmp_path / "out.txt"


def test_snapshot_reads_key_value_metrics(tmp_path):
    progress = start(tmp_path)
    progress.phase("a", "eval", 5.0)
    progress.finish_trace("a", {"text": "val_loss=0.40 val_acc=0.81"})
    progress.phase("b", "eval", 5.0)
    progress.finish_trace("b", {"text": "val_loss=0.30 val_acc=0.86"})
    job = snapshot(tmp_path, "sweep")
    loss = next(m for m in job.metrics if m.name == "val_loss")
    acc = next(m for m in job.metrics if m.name == "val_acc")
    assert loss.direction == "min" and loss.best == (1, 0.30)
    assert acc.direction == "max" and acc.current == 0.86
    assert job.running and job.fraction == pytest.approx(2 / 3, abs=0.2)


def test_profile_renames_parses_and_marks_services(tmp_path):
    custom = Profile(
        name="LAB",
        rename=lambda s: s.replace("resnet8_cifar10", "ResNet-8"),
        values=(ValueRule(re.compile(r"([\d.]+) uJ"), "energy uJ", "min"),),
        services=frozenset({"sync"}),
        keys={"session": "board"},
    )
    profile.use(custom)
    progress = start(tmp_path, "session")
    progress.finish_trace("resnet8_cifar10 a", {"text": "120.5 uJ"})
    start(tmp_path, "sync")
    job = snapshot(tmp_path, "board")
    assert job.metrics[0].name == "energy uJ" and job.metrics[0].direction == "min"
    from jobdeck.monitor import fmt

    assert fmt.compact("resnet8_cifar10 a") == "ResNet-8 a"
    assert snapshot(tmp_path, "sync").service


def test_parse_values_ignores_text_without_numbers():
    assert parse_values("bit-exact") == {}
    assert parse_values("acc: 0.91 step=3") == {"acc": 0.91, "step": 3.0}


def test_training_events_give_epoch_history_and_best(tmp_path):
    progress = start(tmp_path, "train")
    observer = TrainingEvents(progress, "run seed 1", interval_s=0.0)
    for epoch, (loss, score) in enumerate([(1.0, 0.5), (0.6, 0.7), (0.7, 0.65)], 1):
        observer.batch(epoch - 1, 10, 10)
        observer.epoch(
            epoch=epoch,
            epochs=3,
            train_loss=loss,
            test_accuracy=score,
            learning_rate=1e-3,
            seconds=1.2,
            batches=10,
            samples=640,
        )
    job = snapshot(tmp_path, "train")
    accuracy = next(m for m in job.metrics if m.name == "test_accuracy")
    assert accuracy.best == (1, 0.7) and accuracy.direction == "max"
    loss = next(m for m in job.metrics if m.name == "train_loss")
    assert loss.best == (1, 0.6) and loss.direction == "min"
    assert job.batch["batch"] == 10 and len(job.epochs) == 3


def test_eta_follows_measured_pace(tmp_path):
    tracker = JobTracker(jobs.JobFiles(tmp_path, "x"))
    tracker.step_seconds = {"a": 20.0, "b": 20.0}
    data = {"plan_s": {"a": 10.0, "b": 10.0, "c": 10.0}}
    assert tracker._eta(data, 10.0) == pytest.approx(20.0)
    tracker.step_seconds = {}
    assert tracker._eta(data, 10.0) == pytest.approx(10.0)


def epochs(tmp_path, rows):
    progress = start(tmp_path, "train")
    observer = TrainingEvents(progress, "run", interval_s=0.0)
    for epoch, score, loss in rows:
        observer.epoch(
            epoch=epoch,
            epochs=40,
            train_loss=loss,
            val_accuracy=score,
            seconds=1.0,
            batches=1,
            samples=1,
        )
    return [snapshot(tmp_path, "train")]


def test_diagnostics_confirm_non_finite_loss(tmp_path):
    found = diagnostics.evaluate(
        epochs(tmp_path, [(1, 0.5, math.nan)]), None, time.time()
    )
    assert any(
        f.level == "error" and f.confirmed and "non-finite" in f.text for f in found
    )


def test_diagnostics_flag_stagnation_as_heuristic(tmp_path):
    rows = [(i, 0.9 if i == 1 else 0.8, 0.1) for i in range(1, 13)]
    found = diagnostics.evaluate(epochs(tmp_path, rows), None, time.time())
    assert any(not f.confirmed and "not improved" in f.text for f in found)


def test_diagnostics_flag_stale_progress(tmp_path):
    found = diagnostics.evaluate(epochs(tmp_path, []), None, time.time() + 3600)
    assert any("no progress update" in f.text and not f.confirmed for f in found)


def test_diagnostics_isolate_a_failing_rule(monkeypatch):
    def broken(jobs, host, now):
        raise RuntimeError("boom")

    monkeypatch.setattr(diagnostics, "RULES", [broken])
    found = diagnostics.evaluate([], None, 0.0)
    assert found and "rule broken failed" in found[0].text


def test_log_tail_classifies_and_filters(tmp_path):
    path = tmp_path / "x.log"
    path.write_text(
        'start\nTraceback (most recent call last):\n  File "a.py"\nValueError: bad\nwarning: slow\n'
    )
    tail = logtail.LogTail(path)
    lines = tail.read()
    assert [l.level for l in lines] == ["INFO", "ERROR", "ERROR", "ERROR", "WARNING"]
    with path.open("a") as handle:
        handle.write("skip a: exists\n")
    assert tail.read()[0].level == "DEBUG"
    assert [l.text for l in logtail.select(tail.lines, "WARNING", "slow")] == [
        "warning: slow"
    ]


def test_log_tail_does_not_flag_a_metric_named_error(tmp_path):
    path = tmp_path / "x.log"
    path.write_text(
        "net: train 30, held-out error {}\n"
        "  window   overshoot max -0.1%\n"
        "ERROR disk full\n"
        "RuntimeError: boom\n"
        "loss 0.3, error rate 0.02\n"
        "pull failed: fatal: timeout\n"
    )
    levels = [line.level for line in logtail.LogTail(path).read()]
    assert levels == ["INFO", "INFO", "ERROR", "ERROR", "INFO", "CRITICAL"]


def test_charts_handle_short_empty_and_constant_series():
    assert "no data" in charts.line_chart([("x", "red", [])], 30, 4).plain
    text = charts.line_chart([("x", "red", [1.0, 1.0, math.nan, 1.0])], 30, 4)
    assert all(len(line) == 30 for line in text.plain.splitlines())
    wide = charts.line_chart([("x", "red", list(range(10_000)))], 40, 3)
    assert len(wide.plain.splitlines()[0]) == 40


def test_console_mode_falls_back_without_a_terminal():
    class Pipe:
        def isatty(self):
            return False

    assert modes.resolve("auto", Pipe()) == "plain"
    assert modes.resolve("inline", Pipe()) == "inline"


def test_plain_mode_lists_jobs(tmp_path):
    assert modes.plain_lines(tmp_path) == [f"no job found in {tmp_path}"]
    progress = start(tmp_path)
    progress.phase("a", "load", 3.0)
    lines = modes.plain_lines(tmp_path)
    assert lines[0].startswith("sweep") and "now   a: load" in lines[1]


def test_inline_view_renders(tmp_path):
    from rich.console import Console

    from jobdeck.ui import inline

    progress = start(tmp_path)
    progress.finish_trace("a", {"text": "acc=0.9"})
    console = Console(width=100, record=True)
    console.print(inline.render(Monitor(tmp_path)))
    assert "Test run" in console.export_text()


def test_host_collector_without_gpu_and_with_dead_pid(tmp_path):
    collector = collectors.HostCollector(tmp_path / "missing", 1.0)
    collector.watch({999_999_999})
    sample = collector.sample()
    assert sample.cores > 0 and sample.processes == {}
    if sample.gpus is None:
        assert sample.gpu_error


def test_cli_plain_watch_and_profile_errors(tmp_path, capsys):
    start(tmp_path)
    assert cli.main(["watch", str(tmp_path), "--console", "plain"]) == 0
    assert "sweep" in capsys.readouterr().out
    assert cli.main(["watch", str(tmp_path), "--profile", "nowhere:X"]) == 2


def test_render_stays_fast_with_a_long_history(tmp_path):
    from jobdeck.ui import panels

    progress = start(tmp_path, "train")
    observer = TrainingEvents(progress, "run", interval_s=0.0)
    for epoch in range(1, 2001):
        observer.epoch(
            epoch=epoch,
            epochs=2000,
            train_loss=1 / epoch,
            val_accuracy=1 - 1 / epoch,
            seconds=1.0,
            batches=10,
            samples=100,
        )
    monitor = Monitor(tmp_path)
    monitor.snapshots()
    started = time.perf_counter()
    job = next(j for j in monitor.snapshots() if j.key == "train")
    panels.metric_charts(job, 120, 6, 1)
    panels.metric_table(job)
    assert time.perf_counter() - started < 0.5


def test_dashboard_runs_headless_resizes_and_switches_tabs(tmp_path):
    pytest.importorskip("textual")
    from jobdeck.ui.app import MonitorApp

    progress = start(tmp_path)
    progress.phase("a", "capture", 5.0)
    progress.finish_trace("a", {"text": "acc=0.9"})
    (tmp_path / "sweep.log").write_text("done a\nTraceback (most recent call last):\n")

    async def drive():
        app = MonitorApp(tmp_path, refresh_hz=8, sample_s=0.2)
        async with app.run_test(size=(150, 40)) as pilot:
            await pilot.pause(0.6)
            for key in "123456":
                await pilot.press(key)
                await pilot.pause(0.3)
                assert app.query_one("#tabs").active
            await pilot.press("space")
            assert app.paused
            await pilot.press("h")
            await pilot.pause(0.2)
            assert type(app.screen).__name__ == "HelpScreen"
            await pilot.press("escape")
            await pilot.resize_terminal(80, 24)
            await pilot.pause(0.3)
            assert app.query_one("#jobs").has_class("hidden")
            assert app.selected == "sweep"
            await pilot.press("q")

    asyncio.run(drive())
