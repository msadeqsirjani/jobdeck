import math
from dataclasses import dataclass
from typing import Callable

from jobdeck import profile
from jobdeck.host.collectors import HostSample
from jobdeck.monitor.snapshot import JobSnapshot

STALE_S = 900.0
RECENT_S = 6 * 3600.0
STAGNATION_EPOCHS = 10
LOW_DISK_BYTES = 5 * 1024**3


@dataclass(frozen=True)
class Finding:
    level: str
    confirmed: bool
    job: str | None
    text: str


Rule = Callable[[list[JobSnapshot], HostSample | None, float], list[Finding]]


def job_alert(jobs, host, now):
    return [
        Finding("error", True, j.key, j.alert) for j in jobs if j.alert and j.running
    ]


def failed_steps(jobs, host, now):
    found = []
    for job in jobs:
        failed = [s.name for s in job.steps if s.failed]
        if failed and (job.running or now - job.updated < RECENT_S):
            found.append(
                Finding("error", True, job.key, f"{len(failed)} failed: {failed[-1]}")
            )
    return found


def non_finite_loss(jobs, host, now):
    found = []
    for job in jobs:
        for epoch in job.epochs[-50:]:
            bad = [
                name
                for name, value in epoch.values.items()
                if "loss" in name.lower() and not math.isfinite(value)
            ]
            if bad:
                found.append(
                    Finding(
                        "error",
                        True,
                        job.key,
                        f"non-finite {bad[0]} in {epoch.trace} epoch {epoch.epoch}",
                    )
                )
                break
    return found


def stopped_early(jobs, host, now):
    return [
        Finding("warning", True, j.key, "the process ended before the run finished")
        for j in jobs
        if j.state == "stopped" and not j.service and now - j.updated < RECENT_S
    ]


def stale(jobs, host, now):
    found = []
    for job in jobs:
        if not job.running or not job.updated:
            continue
        limit = max(STALE_S, 3 * float(job.data.get("phase_seconds") or 0.0))
        quiet = now - job.updated
        if quiet > limit:
            found.append(
                Finding(
                    "warning",
                    False,
                    job.key,
                    f"no progress update for {quiet / 60:.0f} min",
                )
            )
    return found


def _score(values: dict) -> str | None:
    chosen = profile.current()
    ranked = [name for name in values if chosen.direction(name) == "max"]
    preferred = [name for name in ranked if "val" in name or "test" in name]
    return (preferred or ranked or [None])[0]


def stagnation(jobs, host, now):
    found = []
    for job in jobs:
        if not job.running or not job.epochs:
            continue
        trace = job.epochs[-1].trace
        key = _score(job.epochs[-1].values)
        if key is None:
            continue
        scores = [
            e.values[key] for e in job.epochs if e.trace == trace and key in e.values
        ]
        if len(scores) <= STAGNATION_EPOCHS:
            continue
        if max(scores[-STAGNATION_EPOCHS:]) <= max(scores[:-STAGNATION_EPOCHS]):
            found.append(
                Finding(
                    "warning",
                    False,
                    job.key,
                    f"{profile.current().label(key)} has not improved for "
                    f"{STAGNATION_EPOCHS} epochs",
                )
            )
    return found


def low_disk(jobs, host, now):
    if host is None or host.disk_free >= LOW_DISK_BYTES:
        return []
    return [
        Finding(
            "error", True, None, f"low disk space: {host.disk_free / 1024**3:.1f} GB"
        )
    ]


RULES: list[Rule] = [
    job_alert,
    failed_steps,
    non_finite_loss,
    stopped_early,
    stale,
    stagnation,
    low_disk,
]


def register(rule: Rule) -> None:
    RULES.append(rule)


def evaluate(jobs, host, now) -> list[Finding]:
    found = []
    for rule in RULES:
        try:
            found.extend(rule(jobs, host, now))
        except Exception as error:
            found.append(
                Finding("warning", True, None, f"rule {rule.__name__} failed: {error}")
            )
    order = {"error": 0, "warning": 1}
    return sorted(found, key=lambda f: (order.get(f.level, 2), not f.confirmed))
