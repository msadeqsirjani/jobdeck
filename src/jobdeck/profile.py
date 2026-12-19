import importlib
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field

KEY_VALUE = re.compile(
    r"(?P<name>[A-Za-z_][\w./-]*)\s*[=:]\s*(?P<number>[-+]?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?)"
)
LOWER = ("loss", "error", "err", "mae", "mse", "rmse", "latency", "time")
HIGHER = (
    "acc",
    "accuracy",
    "f1",
    "auc",
    "precision",
    "recall",
    "iou",
    "dice",
    "psnr",
    "ssim",
    "map",
    "bleu",
)


@dataclass(frozen=True)
class ValueRule:
    pattern: re.Pattern
    name: str | None = None
    direction: str | None = None


def default_result(result: dict) -> str:
    if "failed" in result:
        return f"failed: {result['failed']}"
    return str(result.get("text", ""))


def default_failed(result: dict) -> bool:
    return "failed" in result or not result.get("complete", True)


def guess_direction(name: str) -> str | None:
    lowered = name.lower()
    if any(word in lowered for word in LOWER):
        return "min"
    if any(word in lowered for word in HIGHER):
        return "max"
    return None


@dataclass(frozen=True)
class Profile:
    name: str = "jobdeck"
    rename: Callable[[str], str] = str
    result: Callable[[dict], str] = default_result
    failed: Callable[[dict], bool] = default_failed
    values: tuple[ValueRule, ...] = (ValueRule(KEY_VALUE),)
    services: frozenset[str] = frozenset()
    keys: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    directions: dict[str, str | None] = field(default_factory=dict)

    def key(self, stem: str) -> str:
        return self.keys.get(stem, stem)

    def label(self, name: str) -> str:
        return self.labels.get(name, name.replace("_", " "))

    def direction(self, name: str) -> str | None:
        if name in self.directions:
            return self.directions[name]
        for rule in self.values:
            if rule.name == name:
                return rule.direction
        return guess_direction(name)

    def parse(self, text: str) -> dict[str, float]:
        found = {}
        for rule in self.values:
            for match in rule.pattern.finditer(text):
                groups = match.groupdict()
                name = rule.name or groups.get("name") or groups.get("unit")
                raw = groups.get("number") or match.group(1)
                try:
                    found[name] = float(raw.replace(",", ""))
                except (TypeError, ValueError):
                    continue
                if rule.name:
                    break
        return found


DEFAULT = Profile()
_current = DEFAULT


def use(profile: Profile) -> None:
    global _current
    _current = profile


def current() -> Profile:
    return _current


def load(spec: str | None) -> Profile:
    spec = spec or os.environ.get("JOBDECK_PROFILE")
    if not spec:
        return DEFAULT
    module, _, attribute = spec.partition(":")
    loaded = getattr(importlib.import_module(module), attribute or "PROFILE")
    if not isinstance(loaded, Profile):
        raise TypeError(f"{spec} is not a jobdeck.Profile")
    return loaded
