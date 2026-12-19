from rich.color import Color

BACKGROUND = "#13141c"
SURFACE = "#1a1b26"
PANEL = "#222436"
BOOST = "#2a2e44"
LINE = "#3b4261"
MUTED = "#565f89"
DIM = "#828bb8"
TEXT = "#c8d3f5"
CYAN = "#7dcfff"
BLUE = "#7aa2f7"
TEAL = "#4fd6be"
GREEN = "#9ece6a"
YELLOW = "#e0af68"
ORANGE = "#ff9e64"
RED = "#f7768e"
MAGENTA = "#bb9af7"
PINK = "#ff007c"

STATE = {"running": CYAN, "finished": GREEN, "stopped": RED}
STATE_RAMP = {
    "running": (BLUE, CYAN),
    "finished": (TEAL, GREEN),
    "stopped": (ORANGE, RED),
}
LOAD_RAMP = (GREEN, YELLOW, RED)
SERIES = (CYAN, GREEN, MAGENTA, YELLOW, BLUE, ORANGE)


def rgb(color: str) -> tuple[int, int, int]:
    triplet = Color.parse(color).get_truecolor()
    return triplet.red, triplet.green, triplet.blue


def mix(start: str, end: str, t: float) -> str:
    t = min(max(t, 0.0), 1.0)
    a, b = rgb(start), rgb(end)
    return "#{:02x}{:02x}{:02x}".format(*(round(x + (y - x) * t) for x, y in zip(a, b)))


def ramp(colors: tuple[str, ...], t: float) -> str:
    if len(colors) == 1:
        return colors[0]
    t = min(max(t, 0.0), 1.0) * (len(colors) - 1)
    index = min(int(t), len(colors) - 2)
    return mix(colors[index], colors[index + 1], t - index)


def shade(color: str, amount: float = 0.55) -> str:
    return mix(color, BACKGROUND, amount)
