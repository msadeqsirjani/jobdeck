<div align="center">

# jobdeck

**A terminal dashboard for long-running jobs.**<br>
Training runs, parameter sweeps, benchmark sessions and hardware experiments, all in one live view.

[![tests](https://github.com/msadeqsirjani/jobdeck/actions/workflows/tests.yml/badge.svg)](https://github.com/msadeqsirjani/jobdeck/actions/workflows/tests.yml)
[![python](https://img.shields.io/badge/python-3.10%2B-3776ab?logo=python&logoColor=white)](pyproject.toml)
[![license](https://img.shields.io/badge/license-MIT-9ece6a)](LICENSE)
[![built with Textual](https://img.shields.io/badge/built%20with-Textual-7aa2f7)](https://github.com/Textualize/textual)
[![platform](https://img.shields.io/badge/platform-Linux%20%7C%20macOS-bb9af7)](#limits)

<img src="https://raw.githubusercontent.com/msadeqsirjani/jobdeck/main/docs/demo.gif" alt="jobdeck watching a training job, a latency sweep and a sync service" width="900">

</div>

Your job writes a small state file and an event log. jobdeck reads them and shows
every job of a folder in one view. jobdeck only reads files: it never starts, stops
or slows a job, and closing the dashboard leaves every job running.

## Features

- **Every job at a glance.** Progress, steps, elapsed time and a smoothed estimate
  of the time left, for every job in a folder, shards included.
- **Metrics without setup.** Each numeric field of an epoch, and each `name=value`
  pair in a step result, becomes a metric with its best value, trend and chart.
- **Host telemetry.** CPU per core, memory, disk, I/O, the job processes and NVIDIA
  GPUs.
- **Logs and alerts.** A searchable log with levels, and alerts for a NaN loss, a
  failed step, a stalled job, a crashed process or a full disk.
- **Works anywhere.** A Textual dashboard in a terminal, a compact inline view, or
  plain text for CI. It runs over SSH and in tmux.
- **One hook per project.** A `Profile` adds your names, units and services with no
  change to jobdeck.

## Install

```bash
pip install "jobdeck-dashboard[tui]"   # dashboard (Textual)
pip install "jobdeck-dashboard[all]"   # dashboard and NVIDIA GPU telemetry
pip install jobdeck-dashboard          # writer, plain and inline views only
```

The package on PyPI is `jobdeck-dashboard`; the import name and the command stay `jobdeck`.
The PyPI package `jobdeck` is a different project: do not install it with this one, because
both use the import name `jobdeck`.

From a clone:

```bash
git clone https://github.com/msadeqsirjani/jobdeck
cd jobdeck
pip install -e ".[all,dev]"
```

jobdeck needs Python 3.10 or later. It runs on Linux and macOS.

## Quick start

Try it with the simulated training job:

```bash
jobdeck demo jobdeck-demo &
jobdeck watch jobdeck-demo
```

Report progress from your own script:

```python
from jobdeck import Progress, TrainingEvents

plan = {"seed 0": 600.0, "seed 1": 600.0}          # step name -> planned seconds
with Progress.in_directory("logs", "train", plan, "ResNet training") as progress:
    for name in plan:
        events = TrainingEvents(progress, name)
        for epoch in range(1, 31):
            progress.phase(name, f"epoch {epoch}/30", 20.0)
            for batch, (x, y) in enumerate(loader, 1):
                ...
                events.batch(epoch - 1, batch, len(loader))
            events.epoch(epoch=epoch, epochs=30, train_loss=loss,
                         val_accuracy=acc, learning_rate=lr,
                         seconds=took, batches=len(loader), samples=n)
        progress.finish_trace(name, {"text": f"val_accuracy={best:.4f}"})
```

Then watch the folder from any terminal, also over SSH or in tmux:

```bash
jobdeck watch logs
```

`Progress.in_directory` writes `logs/train.json`, `logs/train.events.jsonl` and
`logs/train.pid`. If your job runs under a launcher that redirects its output to
`logs/train.log`, the Logs tab shows that file.

## Console modes

```bash
jobdeck watch logs --console auto        # dashboard in a terminal, plain text in a pipe
jobdeck watch logs --console dashboard   # full Textual dashboard
jobdeck watch logs --console inline      # compact Rich view, no Textual needed
jobdeck watch logs --console plain       # one text report, for CI and cron
jobdeck watch logs --refresh-hz 2 --sample-s 2
```

The dashboard collects host data in a thread at `--sample-s` and redraws at
`--refresh-hz`. The default is one sample per second and four redraws per second.

## Keys

| Key | Action |
|---|---|
| 1 to 6 | Overview, metrics, hardware, history, logs, artifacts |
| ↑ ↓ | Select a job, or scroll the focused panel |
| Tab | Move the focus |
| / | Search the log |
| Space | Pause the screen updates (the jobs keep running) |
| r | Refresh now |
| s | Smooth the charts |
| h | Help |
| q | Quit the dashboard |

## What the dashboard shows

- **Overview.** State, progress, steps, elapsed time, a smoothed estimate of the
  time left, the current step and phase, run details (PID, commit, arguments) and
  the last results.
- **Metrics.** Every numeric value of the epoch events, or `name=value` pairs in
  the step results: current value, change, best value and its step, mean, goal
  and a trend line. Charts for each metric and for throughput.
- **Hardware.** CPU total and per core, load, memory, disk, disk I/O, the job
  processes with their children, and NVIDIA GPUs through NVML when available.
- **History.** A sortable table of epochs or steps. A star marks the best epoch.
- **Logs.** The job log with levels, colors, search and a level filter.
- **Artifacts.** Files that the job reported with an `artifact` event.
- **Alerts.** Confirmed errors and suspected problems, each marked as such.

## File format

A job is a state file `<name>.json` in the watched folder. jobdeck shows every
JSON file there that has the keys `started`, `plan_s` and `done`.

| File | Written by | Content |
|---|---|---|
| `<name>.json` | `Progress` | Title, plan, finished steps, current step and phase |
| `<name>.events.jsonl` | `Progress` | One JSON event per line |
| `<name>.pid` | `Progress.in_directory` or your launcher | The process ID; jobdeck uses it to tell running from stopped |
| `<name>.log` | your launcher | The output of the job |

A job that runs as several processes writes `<name>-shard<k>.json` and
`<name>-shard<k>.pid`. jobdeck shows the shards as one job.

Event kinds: `run_started`, `phase`, `step_done`, `alert`, `epoch`, `batch`,
`artifact` and `run_ended`. The state file is replaced atomically on each write,
and the event log rotates at 8 MB. A writer in another language only needs to
write these files.

## Profiles

A profile adapts jobdeck to one project without a change to jobdeck itself.

```python
import re
from jobdeck import Profile, ValueRule

PROFILE = Profile(
    name="MYLAB",
    rename=lambda s: s.replace("resnet18_imagenet", "ResNet-18"),
    values=(
        ValueRule(re.compile(r"([\d.]+) mJ"), "energy mJ", "min"),
        ValueRule(re.compile(r"top1 ([\d.]+)"), "top-1", "max"),
    ),
    services=frozenset({"sync"}),
    keys={"session": "board"},
)
```

```bash
jobdeck watch logs --profile mylab.dashboard:PROFILE
JOBDECK_PROFILE=mylab.dashboard:PROFILE jobdeck watch logs
```

| Field | Effect |
|---|---|
| `name` | The badge in the header |
| `rename` | Shorter display names for steps and runs |
| `result` | Turns a step result into one line of text |
| `failed` | Decides whether a step result is a failure |
| `values` | Rules that read metrics from the result text |
| `services` | Job names to list as background services |
| `keys` | Display names for job files |
| `labels`, `directions` | Metric labels, and `"min"` or `"max"` for the best value |

## Diagnostics

Built-in rules: an alert from the job, failed steps, a non-finite loss, a process
that ended before its run finished, no update for 15 minutes, no improvement for
10 epochs, and low disk space. Add your own rule:

```python
from jobdeck.monitor import diagnostics

def too_hot(jobs, host, now):
    return [diagnostics.Finding("warning", False, None, "GPU above 85 °C")
            for gpu in (host.gpus or []) if host and (gpu.temperature or 0) > 85]

diagnostics.register(too_hot)
```

A confirmed finding is a fact, for example a NaN loss. A suspected finding is a
heuristic, for example no improvement. jobdeck never changes a job.

## Overhead

The writer appends one short line per event and replaces one small file per
step. `TrainingEvents.batch` sends at most one event per second. In the project
that jobdeck comes from, the measured cost was 4.7 µs per batch and 11.8 ms per
epoch of LeNet-5 on a CPU, below 0.2% of the training time.

## Limits

- The process check uses PIDs, so the dashboard and the job must run on the
  same host. Watch a remote host over SSH.
- Windows is not tested.
- GPU telemetry covers NVIDIA GPUs only.

## Package layout

```
src/jobdeck/
├── __init__.py      Progress, TrainingEvents, Profile, ValueRule
├── cli.py           the jobdeck command
├── demo.py          the simulated jobs of jobdeck demo
├── profile.py       the project hook
├── report/          imported by your job: events, progress, training
├── monitor/         reads the folder: jobs, snapshot, fmt, diagnostics, logtail
├── host/            host telemetry: collectors
└── ui/              the views: app, panels, charts, palette, inline, modes
```

`import jobdeck` loads only the `report` part, so a training script does not load
Rich, psutil or Textual.

<p align="center"><img src="https://raw.githubusercontent.com/msadeqsirjani/jobdeck/main/docs/dashboard.png" alt="The metrics tab of jobdeck" width="800"></p>

## Development

```bash
pip install -e ".[all,dev]"
pytest
black src tests
```

## License

MIT. See [LICENSE](LICENSE).
