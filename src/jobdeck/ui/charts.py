import math

from rich.text import Text

from jobdeck.ui import palette

BASE = 0x2800
DOTS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))


def smooth(values: list[float], window: int) -> list[float]:
    if window <= 1:
        return values
    out = []
    for index in range(len(values)):
        part = [
            v
            for v in values[max(0, index - window + 1) : index + 1]
            if math.isfinite(v)
        ]
        out.append(sum(part) / len(part) if part else math.nan)
    return out


def resample(values: list[float], count: int) -> list[float]:
    if len(values) <= count:
        return values
    step = len(values) / count
    out = []
    for index in range(count):
        part = values[
            int(index * step) : max(int((index + 1) * step), int(index * step) + 1)
        ]
        finite = [v for v in part if math.isfinite(v)]
        out.append(sum(finite) / len(finite) if finite else math.nan)
    return out


def _axis(value: float, span: float) -> str:
    if span <= 0 or abs(value) >= 1e3 or not math.isfinite(value):
        return _label(value)
    places = min(max(0, 1 - math.floor(math.log10(span))), 5)
    text = f"{value:.{places}f}"
    return text if len(text) <= 6 else _label(value)


def _label(value: float) -> str:
    if value == 0 or math.isnan(value):
        return "0"
    magnitude = abs(value)
    if magnitude >= 1e6:
        return f"{value / 1e6:.3g}M"
    if magnitude >= 1e3:
        return f"{value / 1e3:.3g}k"
    if magnitude >= 1:
        return f"{value:.3g}"
    return f"{value:.2g}"


def line_chart(
    series: list[tuple[str, str, list[float]]],
    width: int,
    height: int,
    window: int = 1,
    bounds: tuple[float, float] | None = None,
    fill: bool | None = None,
) -> Text:
    width, height = max(width, 8), max(height, 2)
    plot = width - 7
    columns = plot * 2
    prepared = [
        (label, color, resample(smooth(values, window), columns))
        for label, color, values in series
    ]
    finite = [v for _, _, values in prepared for v in values if math.isfinite(v)]
    if not finite:
        return Text("no data yet", style=palette.MUTED)
    low, high = bounds or (min(finite), max(finite))
    if high <= low:
        high = low + (abs(low) * 0.05 or 1.0)
    fill = len(prepared) == 1 if fill is None else fill
    rows = height * 4
    line = [[0] * plot for _ in range(height)]
    area = [[0] * plot for _ in range(height)]
    owner = [[None] * plot for _ in range(height)]
    for _, color, values in prepared:
        previous = None
        spread = (columns - 1) / (len(values) - 1) if len(values) > 1 else 0
        tops: dict[int, int] = {}
        for index, value in enumerate(values):
            x = round(index * spread)
            if not math.isfinite(value):
                previous = None
                continue
            y = round((value - low) / (high - low) * (rows - 1))
            y = min(max(y, 0), rows - 1)
            points = [(x, y)]
            if previous is not None:
                px, py = previous
                steps = max(abs(x - px), abs(y - py), 1)
                points = [
                    (round(px + (x - px) * k / steps), round(py + (y - py) * k / steps))
                    for k in range(1, steps + 1)
                ]
            for dot_x, dot_y in points:
                row = height - 1 - dot_y // 4
                line[row][dot_x // 2] |= DOTS[3 - dot_y % 4][dot_x % 2]
                owner[row][dot_x // 2] = color
                tops[dot_x] = min(tops.get(dot_x, dot_y), dot_y)
            previous = (x, y)
        if fill:
            for dot_x, top in tops.items():
                for dot_y in range(top):
                    row = height - 1 - dot_y // 4
                    area[row][dot_x // 2] |= DOTS[3 - dot_y % 4][dot_x % 2]
                    owner[row][dot_x // 2] = owner[row][dot_x // 2] or color
    middle = (height - 1) // 2
    text = Text(no_wrap=True)
    for row in range(height):
        if row == 0:
            label, tick = _axis(high, high - low), "┤"
        elif row == height - 1:
            label, tick = _axis(low, high - low), "┤"
        elif row == middle and height >= 5:
            label, tick = _axis((high + low) / 2, high - low), "┤"
        else:
            label, tick = "", "│"
        text.append(f"{label:>6}", style=palette.MUTED)
        text.append(tick, style=palette.LINE)
        depth = row / max(height - 1, 1)
        for x in range(plot):
            bits, below = line[row][x], area[row][x]
            fade = palette.shade(owner[row][x], 0.62 + 0.25 * depth) if below else None
            if bits and below:
                text.append(chr(BASE + bits), style=f"{owner[row][x]} on {fade}")
            elif bits:
                text.append(chr(BASE + bits), style=owner[row][x])
            elif below == 0xFF:
                text.append(" ", style=f"on {fade}")
            elif below:
                text.append(
                    chr(BASE + below),
                    style=palette.shade(owner[row][x], 0.45 + 0.3 * depth),
                )
            else:
                text.append(" ")
        if row < height - 1:
            text.append("\n")
    return text


def legend(series: list[tuple[str, str, list[float]]]) -> Text:
    text = Text(no_wrap=True)
    for index, (label, color, values) in enumerate(series):
        if index:
            text.append("   ")
        text.append("● ", style=color)
        last = next((v for v in reversed(values) if math.isfinite(v)), None)
        text.append(label, style=palette.DIM)
        if last is not None:
            shown = f"{last:.4g}" if abs(last) < 1e4 else _label(last)
            text.append(f" {shown}", style=f"bold {palette.TEXT}")
    return text


def bar(
    fraction: float | None, width: int, color: str | tuple[str, ...] = palette.CYAN
) -> Text:
    width = max(width, 1)
    if fraction is None:
        return Text("╌" * width, style=palette.LINE)
    colors = (color,) if isinstance(color, str) else tuple(color)
    halves = round(min(max(fraction, 0.0), 1.0) * width * 2)
    whole, half = divmod(halves, 2)
    text = Text(no_wrap=True)
    for index in range(whole):
        text.append("━", style=palette.ramp(colors, index / max(width - 1, 1)))
    if half:
        text.append("╸", style=palette.ramp(colors, whole / max(width - 1, 1)))
    used = whole + half
    if used < width:
        text.append("╺" if half == 0 and whole else "━", style=palette.LINE)
        text.append("━" * (width - used - 1), style=palette.LINE)
    return text
