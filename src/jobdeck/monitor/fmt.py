import re

from rich.text import Text

from jobdeck import profile

EPOCH = re.compile(r"epoch (\d+)/(\d+)")
TRACE_KEYS = ("trace", "phase", "phase_started", "phase_seconds", "trace_started")
SPARK = "▁▂▃▄▅▆▇█"


def clock(seconds: float) -> str:
    seconds = max(int(seconds), 0)
    days, hours, minutes = seconds // 86400, seconds // 3600 % 24, seconds // 60 % 60
    if days:
        return f"{days}d {hours}:{minutes:02d}"
    if hours:
        return f"{hours}:{minutes:02d}:{seconds % 60:02d}"
    return f"{minutes}:{seconds % 60:02d}"


def compact(name: str) -> str:
    return profile.current().rename(name)


def result_text(result) -> str:
    if not isinstance(result, dict):
        return str(result)
    return profile.current().result(result)


def failed(result) -> bool:
    return isinstance(result, dict) and profile.current().failed(result)


def active(data: dict, running: bool) -> list[dict]:
    if "active" in data:
        return data["active"]
    if running and data.get("trace"):
        entry = {key: data.get(key) for key in TRACE_KEYS}
        return [entry | {"label": "", "planned": data["plan_s"].get(data["trace"])}]
    return []


def remaining_s(data: dict, now: float) -> float:
    if "left_s" in data:
        return data["left_s"]
    left = 0.0
    for name, planned in data["plan_s"].items():
        if name in data["done"]:
            continue
        if name == data.get("trace") and data.get("trace_started"):
            left += max(planned - (now - data["trace_started"]), 0.0)
        else:
            left += planned
    return left


def progress(data: dict, now: float) -> tuple[float | None, str, str]:
    if not data.get("phase") or not data.get("phase_started"):
        return None, "starting", ""
    within = 0.0
    if data.get("phase_seconds"):
        within = min((now - data["phase_started"]) / data["phase_seconds"], 1.0)
    found = EPOCH.fullmatch(data["phase"])
    if found and data.get("planned"):
        epoch, epochs = int(found[1]), int(found[2])
        times = f"{clock(now - data['trace_started'])} / {clock(data['planned'])}"
        return (epoch - 1 + within) / epochs, f"epoch {epoch}/{epochs}", times
    name = data["phase"].rpartition(": ")[2]
    elapsed = now - data["phase_started"]
    if not data.get("phase_seconds"):
        return None, name, clock(elapsed)
    return within, name, f"{clock(elapsed)} / {clock(data['phase_seconds'])}"


def sparkline(values: list[float]) -> Text:
    low, high = min(values), max(values)
    span = high - low or 1.0
    marks = "".join(SPARK[round((v - low) / span * (len(SPARK) - 1))] for v in values)
    return Text(marks, style="bold cyan")


def merge(
    states: list[dict], alive: list[bool], now: float, labels: list[str] | None = None
) -> dict:
    merged = {
        "title": states[0].get("title", "Job"),
        "layout": states[0].get("layout", "steps"),
        "device": states[0].get("device"),
        "service": any(state.get("service") for state in states),
        "started": min(state["started"] for state in states),
        "plan_s": {},
        "done": {},
        "finished": all(state.get("finished") for state in states),
        "active": [],
        "left_s": 0.0,
    }
    ends = [state["ended"] for state in states if "ended" in state]
    if merged["finished"] and ends:
        merged["ended"] = max(ends)
    for index, (state, running) in enumerate(zip(states, alive)):
        merged["plan_s"].update(state["plan_s"])
        merged["done"].update(state["done"])
        for entry in active(state, running):
            planned = state["plan_s"].get(entry["trace"])
            merged["active"].append(
                entry
                | {
                    "label": labels[index] if labels else f"part {index}",
                    "planned": planned,
                }
            )
        if running:
            merged["left_s"] = max(merged["left_s"], remaining_s(state, now))
    alerts = [state.get("alert") for state in states if state.get("alert")]
    if alerts:
        merged["alert"] = alerts[0]
    return merged
