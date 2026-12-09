"""Pure-Python SVG diagram clipping, label overlap, and leader-crossing check.

Inspects every setup and operation SVG diagram rendered onto a traveler (after
CAD template expansion, token binding, palette styling, and font declaration)
using embedded Adobe Helvetica/Helvetica-Bold advance-width metrics:

- ``CLIP``: a picture with neither ``viewBox`` nor numeric ``width``/``height``,
  or a text box extending past the picture's extent by more than 1 px.
- ``TEXT``: two distinct text boxes overlapping.
- ``LEADER``: a ``<line>``, ``<polyline>``, ``<polygon>`` or ``<path>`` with
  class ``leader`` (or inside a ``<g class="leader">``) crossing a text box's
  interior (curves and elliptical arcs flattened to chords; exact Liang–Barsky
  segment-vs-box test; at most one finding per ``(leader, text_box)`` pair).

Individual known findings may be waived per diagram via
``diagram.clip_waivers = ["KIND | <text>", ...]``; stale waivers that no longer
occur are refused so waiver lists only shrink.
"""

from __future__ import annotations

import base64
import itertools
import math
import re
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import TYPE_CHECKING
from xml.etree import ElementTree

from prechips._font_metrics import text_width
from prechips.cad_diagrams import SVG_NS
from prechips.checks import CheckError
from prechips.palette import MONO_FAMILY, families

if TYPE_CHECKING:
    from prechips.traveler import LoadedPlan

_SVG_PREFIX = f"{{{SVG_NS}}}"
_DATA_SVG_PREFIX = "data:image/svg+xml;base64,"
_FONT_SIZE = re.compile(
    r"\s*(\d+\.?\d*|\.\d+)\s*(px|pt|%|em|rem)?\s*",
    re.IGNORECASE,
)
_IMPORTANT = re.compile(r"\s*!important\s*$", re.IGNORECASE)
_DEFAULT_FONT_PX = 13.0
_UNIT_TO_PX: dict[str, float] = {
    "": 1.0,
    "px": 1.0,
    "in": 96.0,
    "cm": 96.0 / 2.54,
    "mm": 96.0 / 25.4,
    "pt": 96.0 / 72.0,
    "pc": 96.0 / 6.0,
}
_EXTENT_LENGTH = re.compile(
    r"\s*(\d+\.?\d*|\.\d+)\s*(px|pt|pc|mm|cm|in)?\s*",
    re.IGNORECASE,
)

# Non-rendered SVG container/metadata tags skipped during text/geometry walks.
SKIPPED_SVG_TAGS = frozenset(
    {
        "defs",
        "symbol",
        "clipPath",
        "mask",
        "pattern",
        "marker",
        "title",
        "desc",
        "style",
    }
)
_BOLD_CLASSES = frozenset({"datum-label"})
_MONO_FAMILIES = frozenset(
    {"monospace", "ui-monospace", "consolas", "courier", "courier new"}
    | set(families(MONO_FAMILY))
)
_CURVE_STEPS = 16
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_NO_EXTENT = "(no viewBox, width or height: the picture's extent is unknown)"

_Matrix = tuple[float, float, float, float, float, float]
_IDENTITY: _Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
_TRANSFORM = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)")


@dataclass(frozen=True)
class Finding:
    """One layout defect found in a rendered SVG diagram."""

    kind: str  # "CLIP", "TEXT", or "LEADER"
    picture: str
    text: str
    where: str = ""

    @property
    def waiver_key(self) -> str:
        """Per-diagram waiver key: ``KIND | text``."""
        return f"{self.kind} | {self.text}"

    def __str__(self) -> str:
        detail = f" ({self.where})" if self.where else ""
        return f"{self.kind} | {self.picture} | {self.text}{detail}"


def _style_map(element: ElementTree.Element) -> dict[str, str]:
    """Parse inline CSS ``style=`` declarations (case-insensitive, last-wins)."""
    props: dict[str, tuple[str, bool]] = {}
    for decl in element.get("style", "").split(";"):
        if ":" not in decl:
            continue
        key, raw_val = decl.split(":", 1)
        name = key.strip().lower()
        is_important = bool(_IMPORTANT.search(raw_val))
        value = _IMPORTANT.sub("", raw_val).strip()
        if not name or not value:
            continue
        prev = props.get(name)
        if prev is None or is_important or not prev[1]:
            props[name] = (value, is_important)
    return {name: value for name, (value, _) in props.items()}


def _property(element: ElementTree.Element, name: str) -> str | None:
    """Presentation property from ``style=`` (last-wins) before the XML attribute."""
    key = name.lower()
    styles = _style_map(element)
    if key in styles:
        return styles[key]
    value = element.get(name)
    if value is None:
        return None
    cleaned = _IMPORTANT.sub("", value).strip()
    return cleaned or None


def _is_hidden(element: ElementTree.Element) -> bool:
    display = (_property(element, "display") or "").lower()
    visibility = (_property(element, "visibility") or "").lower()
    return display == "none" or visibility == "hidden"


def _size(element: ElementTree.Element, default: float, root_size: float) -> float:
    raw = _property(element, "font-size")
    if not raw:
        return default
    match = _FONT_SIZE.fullmatch(raw)
    if not match:
        return default
    value = float(match.group(1))
    if value <= 0:
        return default
    unit = (match.group(2) or "").lower()
    if unit == "pt":
        return value * (4.0 / 3.0)
    if unit == "%":
        return default * (value / 100.0)
    if unit == "em":
        return default * value
    if unit == "rem":
        return root_size * value
    return value


def _bold(element: ElementTree.Element, inherited: bool) -> bool:
    weight = _property(element, "font-weight")
    if weight is not None:
        low = weight.lower()
        return low in {"bold", "bolder"} or (low.isdigit() and int(low) >= 600)
    classes = (element.get("class") or "").split()
    if _BOLD_CLASSES.intersection(classes):
        return True
    return inherited


def _mono(element: ElementTree.Element, inherited: bool) -> bool:
    family = _property(element, "font-family")
    if family is None:
        return inherited
    names = families(family)
    return bool(names) and names[0] in _MONO_FAMILIES


def _anchor(element: ElementTree.Element, inherited: str) -> str:
    anchor = (_property(element, "text-anchor") or "").lower()
    return anchor if anchor in {"start", "middle", "end"} else inherited


def _baseline(element: ElementTree.Element, inherited: str) -> str:
    baseline = (_property(element, "dominant-baseline") or "").lower()
    if baseline in {
        "middle",
        "central",
        "hanging",
        "text-before-edge",
        "text-top",
        "alphabetic",
        "auto",
    }:
        return baseline
    return inherited


def _vertical_bounds(y: float, sz: float, baseline: str) -> tuple[float, float]:
    if baseline in {"middle", "central"}:
        return y - 0.46 * sz, y + 0.46 * sz
    if baseline in {"hanging", "text-before-edge", "text-top"}:
        return y, y + 0.92 * sz
    return y - 0.72 * sz, y + 0.2 * sz


def _multiply(m: _Matrix, n: _Matrix) -> _Matrix:
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (
        a * a2 + c * b2,
        b * a2 + d * b2,
        a * c2 + c * d2,
        b * c2 + d * d2,
        a * e2 + c * f2 + e,
        b * e2 + d * f2 + f,
    )


def _transform(value: str) -> _Matrix:
    out = _IDENTITY
    for kind, args in _TRANSFORM.findall(value or ""):
        vals = [float(x) for x in _NUMBER.findall(args)]
        if not vals:
            continue
        if kind == "matrix" and len(vals) == 6:
            m: _Matrix = (vals[0], vals[1], vals[2], vals[3], vals[4], vals[5])
        elif kind == "translate":
            m = (1.0, 0.0, 0.0, 1.0, vals[0], vals[1] if len(vals) > 1 else 0.0)
        elif kind == "scale":
            m = (vals[0], 0.0, 0.0, vals[1] if len(vals) > 1 else vals[0], 0.0, 0.0)
        elif kind == "rotate":
            rad = math.radians(vals[0])
            cx, cy = (vals[1], vals[2]) if len(vals) > 2 else (0.0, 0.0)
            m = _multiply(
                _multiply(
                    (1.0, 0.0, 0.0, 1.0, cx, cy),
                    (
                        math.cos(rad),
                        math.sin(rad),
                        -math.sin(rad),
                        math.cos(rad),
                        0.0,
                        0.0,
                    ),
                ),
                (1.0, 0.0, 0.0, 1.0, -cx, -cy),
            )
        elif kind == "skewX":
            m = (1.0, 0.0, math.tan(math.radians(vals[0])), 1.0, 0.0, 0.0)
        elif kind == "skewY":
            m = (1.0, math.tan(math.radians(vals[0])), 0.0, 1.0, 0.0, 0.0)
        else:
            continue
        out = _multiply(out, m)
    return out


def _apply(m: _Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


def _numbers(value: str) -> list[float]:
    return [float(v) for v in _NUMBER.findall(value or "")]


def _first(value: str | None) -> float | None:
    nums = _numbers(value or "")
    return nums[0] if nums else None


def _parse_length_px(value: str | None) -> float | None:
    match = _EXTENT_LENGTH.fullmatch(value or "")
    if not match:
        return None
    number = float(match.group(1))
    if number <= 0:
        return None
    unit = (match.group(2) or "").lower()
    return number * _UNIT_TO_PX[unit]


def _nested(element: ElementTree.Element) -> _Matrix:
    """Placement of a nested ``<svg>``: ``x``/``y`` and ``viewBox`` scaling."""
    x = _first(element.get("x")) or 0.0
    y = _first(element.get("y")) or 0.0
    m: _Matrix = (1.0, 0.0, 0.0, 1.0, x, y)
    box = _numbers(element.get("viewBox", ""))
    w = _parse_length_px(element.get("width"))
    h = _parse_length_px(element.get("height"))
    if len(box) == 4 and w and h and box[2] > 0 and box[3] > 0:
        vx, vy, vw, vh = box
        sx, sy = w / vw, h / vh
        m = _multiply(m, (sx, 0.0, 0.0, sy, -vx * sx, -vy * sy))
    return m


def _arc(
    start: tuple[float, float],
    rx: float,
    ry: float,
    phi: float,
    large: bool,
    sweep: bool,
    end: tuple[float, float],
) -> list[tuple[float, float]]:
    """SVG 1.1 F.6.5 endpoint-to-centre elliptical arc sampled as chords."""
    (x1, y1), (x2, y2) = start, end
    rx, ry = abs(rx), abs(ry)
    if (x1, y1) == (x2, y2):
        return []
    if rx == 0 or ry == 0:
        return [end]
    cos_p, sin_p = math.cos(math.radians(phi)), math.sin(math.radians(phi))
    hx, hy = (x1 - x2) / 2, (y1 - y2) / 2
    xp, yp = cos_p * hx + sin_p * hy, -sin_p * hx + cos_p * hy
    scale = xp * xp / (rx * rx) + yp * yp / (ry * ry)
    if scale > 1:
        rx, ry = rx * math.sqrt(scale), ry * math.sqrt(scale)
    numerator = rx * rx * ry * ry - rx * rx * yp * yp - ry * ry * xp * xp
    denominator = rx * rx * yp * yp + ry * ry * xp * xp
    root = math.sqrt(max(0.0, numerator / denominator)) if denominator else 0.0
    if large == sweep:
        root = -root
    cxp, cyp = root * rx * yp / ry, -root * ry * xp / rx
    cx = cos_p * cxp - sin_p * cyp + (x1 + x2) / 2
    cy = sin_p * cxp + cos_p * cyp + (y1 + y2) / 2
    theta = math.atan2((yp - cyp) / ry, (xp - cxp) / rx)
    delta = math.atan2((-yp - cyp) / ry, (-xp - cxp) / rx) - theta
    if sweep and delta < 0:
        delta += 2 * math.pi
    elif not sweep and delta > 0:
        delta -= 2 * math.pi
    points = []
    for i in range(1, _CURVE_STEPS + 1):
        t = theta + delta * i / _CURVE_STEPS
        ex, ey = rx * math.cos(t), ry * math.sin(t)
        points.append((cos_p * ex - sin_p * ey + cx, sin_p * ex + cos_p * ey + cy))
    points[-1] = end
    return points


def _bezier(*controls: tuple[float, float]) -> list[tuple[float, float]]:
    """Sample a quadratic or cubic Bézier curve as chords."""
    points = []
    for i in range(1, _CURVE_STEPS + 1):
        t = i / _CURVE_STEPS
        level = list(controls)
        while len(level) > 1:
            level = [
                (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
                for a, b in itertools.pairwise(level)
            ]
        points.append(level[0])
    return points


def _path(d: str) -> list[list[tuple[float, float]]]:
    """Flatten an SVG path's subpaths into polylines."""
    tokens = re.findall(r"[MmLlHhVvCcSsQqTtAaZz]|" + _NUMBER.pattern, d or "")
    subpaths: list[list[tuple[float, float]]] = []
    current = start = (0.0, 0.0)
    control: tuple[float, float] | None = None
    command = last = ""
    i = 0

    def take(count: int) -> list[float] | None:
        nonlocal i
        if i + count > len(tokens) or any(t.isalpha() for t in tokens[i : i + count]):
            return None
        try:
            values = [float(t) for t in tokens[i : i + count]]
        except ValueError:
            return None
        i += count
        return values

    def arc_args() -> list[float] | None:
        nonlocal i
        values = take(3)
        if values is None:
            return None
        flags: list[float] = []
        while len(flags) < 2 and i < len(tokens) and not tokens[i].isalpha():
            digits = tokens[i].lstrip("+")
            if not digits or digits[0] not in "01":
                return None
            flags.append(float(digits[0]))
            rest = digits[1:]
            if rest:
                if not _NUMBER.fullmatch(rest):
                    return None
                tokens[i] = rest
            else:
                i += 1
        end = take(2)
        return None if len(flags) < 2 or end is None else [*values, *flags, *end]

    counts = {
        "M": 2,
        "L": 2,
        "H": 1,
        "V": 1,
        "C": 6,
        "S": 4,
        "Q": 4,
        "T": 2,
        "A": 7,
    }
    while i < len(tokens):
        if tokens[i].isalpha():
            command = tokens[i]
            i += 1
        elif not command:
            break
        upper, relative = command.upper(), command.islower()
        ox, oy = current if relative else (0.0, 0.0)
        if upper == "Z":
            if subpaths and subpaths[-1][-1] != start:
                subpaths[-1].append(start)
            current, control, last = start, None, "Z"
            command = ""
            continue
        args = arc_args() if upper == "A" else take(counts[upper])
        if args is None:
            break
        new_control: tuple[float, float] | None = None
        if upper == "M":
            current = start = (ox + args[0], oy + args[1])
            subpaths.append([current])
            command = "l" if relative else "L"
            last = "M"
            continue
        if not subpaths:
            subpaths.append([current])
        if upper == "L":
            points = [(ox + args[0], oy + args[1])]
        elif upper == "H":
            points = [((ox if relative else 0.0) + args[0], current[1])]
        elif upper == "V":
            points = [(current[0], (oy if relative else 0.0) + args[0])]
        elif upper in {"C", "S"}:
            if upper == "C":
                c1 = (ox + args[0], oy + args[1])
                rest = args[2:]
            else:
                c1 = control if control and last in {"C", "S"} else current
                rest = args
            c2, end = (ox + rest[0], oy + rest[1]), (ox + rest[2], oy + rest[3])
            points = _bezier(current, c1, c2, end)
            new_control = (2 * end[0] - c2[0], 2 * end[1] - c2[1])
        elif upper in {"Q", "T"}:
            if upper == "Q":
                c1 = (ox + args[0], oy + args[1])
                end = (ox + args[2], oy + args[3])
            else:
                c1 = control if control and last in {"Q", "T"} else current
                end = (ox + args[0], oy + args[1])
            points = _bezier(current, c1, end)
            new_control = (2 * end[0] - c1[0], 2 * end[1] - c1[1])
        else:
            end = (ox + args[5], oy + args[6])
            points = _arc(
                current, args[0], args[1], args[2], bool(args[3]), bool(args[4]), end
            ) or [end]
        subpaths[-1].extend(points)
        current, control, last = points[-1], new_control, upper
    return subpaths


def _leader_polylines(
    tag: str, element: ElementTree.Element
) -> list[list[tuple[float, float]]]:
    if tag == "line":
        return [
            [
                (_first(element.get("x1")) or 0.0, _first(element.get("y1")) or 0.0),
                (_first(element.get("x2")) or 0.0, _first(element.get("y2")) or 0.0),
            ]
        ]
    if tag in {"polyline", "polygon"}:
        values = _numbers(element.get("points", ""))
        points = list(zip(values[0::2], values[1::2], strict=False))
        if tag == "polygon" and len(points) > 2:
            points.append(points[0])
        return [points]
    if tag == "path":
        return _path(element.get("d", ""))
    return []


def _text_boxes(
    element: ElementTree.Element,
    m: _Matrix,
    size: float,
    root_size: float,
    bold: bool,
    mono: bool,
    anchor: str,
    baseline: str,
) -> list[tuple[float, float, float, float, str]]:
    """Bounding boxes ``(x0, y0, x1, y1, text)`` of each run in a ``<text>``."""
    runs: list[dict] = []
    position = [0.0, 0.0]

    def piece(text: str | None, sz: float, bld: bool, mn: bool, base: str) -> None:
        run = runs[-1]
        text = re.sub(r"\s+", " ", text or "")
        if not run["pieces"]:
            text = text.lstrip()
        if not text:
            return
        width = text_width(text, sz, bold=bld, mono=mn)
        run["pieces"].append(
            (run["advance"], width, position[1], sz, bld, mn, base, text)
        )
        run["advance"] += width
        position[0] += width

    def finalize_run(run: dict) -> tuple[float, float]:
        # Trim trailing whitespace (e.g. multi-line XML indentation) before
        # computing anchor shift and x1.
        while run["pieces"]:
            offset, _w, y, sz, bld, mn, base, text = run["pieces"][-1]
            trimmed = text.rstrip()
            if not trimmed:
                run["pieces"].pop()
                continue
            if trimmed != text:
                new_w = text_width(trimmed, sz, bold=bld, mono=mn)
                run["pieces"][-1] = (offset, new_w, y, sz, bld, mn, base, trimmed)
            break
        if not run["pieces"]:
            return 0.0, 0.0
        run_advance = max(p[0] + p[1] for p in run["pieces"])
        shift = {"end": -run_advance, "middle": -run_advance / 2}.get(
            run["anchor"], 0.0
        )
        return run_advance, shift

    def visit(
        node: ElementTree.Element,
        sz: float,
        bld: bool,
        mn: bool,
        anc: str,
        base: str,
        first: bool,
    ) -> None:
        sz = _size(node, sz, root_size)
        bld = _bold(node, bld)
        mn = _mono(node, mn)
        anc = _anchor(node, anc)
        base = _baseline(node, base)
        x, y = _first(node.get("x")), _first(node.get("y"))
        if first or x is not None or y is not None:
            if not first and x is None and runs:
                prev_adv, prev_shift = finalize_run(runs[-1])
                position[0] = runs[-1]["x"] + prev_shift + prev_adv
            position[:] = [
                x if x is not None else position[0],
                y if y is not None else position[1],
            ]
            runs.append({"x": position[0], "anchor": anc, "advance": 0.0, "pieces": []})
        dx, dy = _first(node.get("dx")) or 0.0, _first(node.get("dy")) or 0.0
        position[0] += dx
        position[1] += dy
        if runs[-1]["pieces"]:
            runs[-1]["advance"] += dx
        else:
            runs[-1]["x"] += dx
        piece(node.text, sz, bld, mn, base)
        for child in node:
            if child.tag.removeprefix(_SVG_PREFIX) == "tspan" and not _is_hidden(child):
                visit(child, sz, bld, mn, anc, base, False)
            piece(child.tail, sz, bld, mn, base)

    visit(element, size, bold, mono, anchor, baseline, True)
    boxes: list[tuple[float, float, float, float, str]] = []
    for run in runs:
        _adv, shift = finalize_run(run)
        if not run["pieces"]:
            continue
        lines: dict[float, list] = {}
        for offset, width, y, sz, _bld, _mn, base, text in run["pieces"]:
            lines.setdefault(round(y, 3), []).append((offset, width, sz, base, text))
        for y, pieces in lines.items():
            string = "".join(p[4] for p in pieces).strip()
            if not string:
                continue
            x0 = run["x"] + shift + min(p[0] for p in pieces)
            x1 = run["x"] + shift + max(p[0] + p[1] for p in pieces)
            sz = max(p[2] for p in pieces)
            top_y, bot_y = _vertical_bounds(y, sz, pieces[0][3])
            # Inset 1 px of side bearing on each side; cap height above baseline,
            # descenders below.
            left_x = min(x0 + 1.0, (x0 + x1) / 2.0)
            right_x = max(x1 - 1.0, (x0 + x1) / 2.0)
            corners = [
                _apply(m, px, py) for px in (left_x, right_x) for py in (top_y, bot_y)
            ]
            xs, ys = [p[0] for p in corners], [p[1] for p in corners]
            boxes.append((min(xs), min(ys), max(xs), max(ys), string))
    return boxes


def _walk(
    root: ElementTree.Element,
) -> tuple[
    list[tuple[float, float, float, float, str]],
    list[list[tuple[float, float, float, float]]],
]:
    """Collect deduplicated text boxes and per-element leader segment groups."""
    boxes: dict[tuple, tuple[float, float, float, float, str]] = {}
    leaders: list[list[tuple[float, float, float, float]]] = []
    root_size = _size(root, _DEFAULT_FONT_PX, _DEFAULT_FONT_PX)

    def visit(
        element: ElementTree.Element,
        m: _Matrix,
        size: float,
        bold: bool,
        mono: bool,
        anchor: str,
        baseline: str,
        leader: bool,
        top: bool,
    ) -> None:
        tag = element.tag.removeprefix(_SVG_PREFIX)
        if tag in SKIPPED_SVG_TAGS or _is_hidden(element):
            return
        if tag == "svg" and not top:
            m = _multiply(m, _nested(element))
        m = _multiply(m, _transform(element.get("transform", "")))
        leader = leader or "leader" in (element.get("class") or "").split()
        if tag == "text":
            for box in _text_boxes(
                element, m, size, root_size, bold, mono, anchor, baseline
            ):
                boxes[(round(box[0], 1), round(box[1], 1), box[4])] = box
            return
        size = root_size if top else _size(element, size, root_size)
        bold = _bold(element, bold)
        mono = _mono(element, mono)
        anchor = _anchor(element, anchor)
        baseline = _baseline(element, baseline)
        if leader:
            segments: list[tuple[float, float, float, float]] = []
            for points in _leader_polylines(tag, element):
                placed = [_apply(m, x, y) for x, y in points]
                segments.extend(
                    (*p, *q) for p, q in itertools.pairwise(placed) if p != q
                )
            if segments:
                leaders.append(segments)
        for child in element:
            visit(child, m, size, bold, mono, anchor, baseline, leader, False)

    visit(root, _IDENTITY, root_size, False, False, "start", "alphabetic", False, True)
    return list(boxes.values()), leaders


def _crosses(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    box: tuple[float, float, float, float, str],
) -> bool:
    """Whether segment ``(x1,y1)->(x2,y2)`` crosses ``box``'s open interior."""
    bx0, by0, bx1, by1 = box[:4]
    t0, t1 = 0.0, 1.0
    dx, dy = x2 - x1, y2 - y1
    for p, q in ((-dx, x1 - bx0), (dx, bx1 - x1), (-dy, y1 - by0), (dy, by1 - y1)):
        if p == 0:
            if q <= 0:
                return False
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    t = (t0 + t1) / 2.0
    x, y = x1 + dx * t, y1 + dy * t
    return bx0 < x < bx1 and by0 < y < by1


def _extent(root: ElementTree.Element) -> tuple[float, float, float, float] | None:
    """The picture's ``viewBox``, or ``(0, 0, width, height)`` in CSS px."""
    box = _numbers(root.get("viewBox", ""))
    if len(box) == 4 and box[2] > 0 and box[3] > 0:
        return box[0], box[1], box[2], box[3]
    w = _parse_length_px(root.get("width"))
    h = _parse_length_px(root.get("height"))
    if w is not None and h is not None:
        return 0.0, 0.0, w, h
    return None


def svg_findings(svg: str | bytes, picture: str) -> list[Finding]:
    """Return every ``CLIP``, ``TEXT``, and ``LEADER`` finding for one SVG."""
    payload = svg.lstrip("\ufeff") if isinstance(svg, str) else svg
    root = ElementTree.fromstring(payload)
    boxes, leaders = _walk(root)
    extent = _extent(root)
    if extent is None:
        found = [Finding("CLIP", picture, _NO_EXTENT)]
    else:
        vx, vy, vw, vh = extent
        found = [
            Finding(
                "CLIP",
                picture,
                b[4],
                f"x {b[0]:.0f}..{b[2]:.0f} y {b[1]:.0f}..{b[3]:.0f} in "
                f"{vx:g} {vy:g} {vw:g} {vh:g}",
            )
            for b in boxes
            if b[0] < vx - 1
            or b[2] > vx + vw + 1
            or b[1] < vy - 1
            or b[3] > vy + vh + 1
        ]
    for index, first in enumerate(boxes):
        found += [
            Finding("TEXT", picture, f"{first[4]} / {second[4]}")
            for second in boxes[index + 1 :]
            if first[0] < second[2]
            and second[0] < first[2]
            and first[1] < second[3]
            and second[1] < first[3]
        ]
    for segments in leaders:
        for box in boxes:
            hit = next((seg for seg in segments if _crosses(*seg, box)), None)
            if hit is None:
                continue
            x1, y1, x2, y2 = hit
            found.append(
                Finding(
                    "LEADER",
                    picture,
                    box[4],
                    f"({x1:.0f},{y1:.0f})->({x2:.0f},{y2:.0f})",
                )
            )
    return found


class _EmbeddedSvgParser(HTMLParser):
    """Collect embedded SVG ``<img>`` payloads outside ``<figure class="picture-key">``."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[tuple[str, bytes]] = []
        self._key_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "figure":
            classes = (attr_map.get("class") or "").split()
            if self._key_depth > 0 or "picture-key" in classes:
                self._key_depth += 1
            return
        if tag != "img" or self._key_depth > 0:
            return
        src = attr_map.get("src") or ""
        if not src.startswith(_DATA_SVG_PREFIX):
            return
        raw = base64.b64decode(src.removeprefix(_DATA_SVG_PREFIX))
        self.found.append((attr_map.get("alt") or "", raw))

    def handle_endtag(self, tag: str) -> None:
        if tag == "figure" and self._key_depth > 0:
            self._key_depth -= 1


def embedded_svgs(sheet_html: str) -> list[tuple[str, bytes]]:
    """Extract ``(alt, svg_bytes)`` for each non-legend embedded SVG image."""
    parser = _EmbeddedSvgParser()
    parser.feed(sheet_html)
    parser.close()
    return parser.found


def _declared_diagrams(plan: dict) -> list[tuple[str, dict]]:
    """The plan's setup and operation diagrams in sheet render order."""
    entries: list[tuple[str, dict]] = []
    op_num = 0
    for setup_num, setup in enumerate(plan.get("setups", ()), 1):
        title = setup.get("title", "untitled")
        if isinstance(setup.get("diagram"), dict):
            entries.append(
                (
                    f"setup {setup_num} ({title}) {setup['diagram']['file']!r}",
                    setup["diagram"],
                )
            )
        for operation in setup.get("operations", ()):
            op_num += 10
            if isinstance(operation.get("diagram"), dict):
                entries.append(
                    (
                        (
                            f"setup {setup_num} ({title}), Op {op_num} "
                            f"{operation['diagram']['file']!r}"
                        ),
                        operation["diagram"],
                    )
                )
    return entries


def check(plan: LoadedPlan, sheet_html: str | None = None) -> None:
    """Refuse SVG diagram clipping, label overlaps, leader crossings, or stale waivers."""
    declared = _declared_diagrams(plan.data)
    if not declared:
        return
    if sheet_html is None:
        from prechips.profiles import Profile
        from prechips.traveler import PlanError, render_traveler

        diagrams_only = Profile(
            "diagram_clipping", frozenset({"setup_diagrams"}), frozenset()
        )
        try:
            sheet_html = render_traveler(plan, profile=diagrams_only)
        except PlanError as error:
            raise CheckError(str(error)) from error

    rendered = embedded_svgs(sheet_html)
    if len(rendered) != len(declared):
        raise CheckError(
            f"expected {len(declared)} rendered diagram(s), found {len(rendered)}"
        )

    problems: list[str] = []
    for (where, diagram), (_alt, svg) in zip(declared, rendered, strict=True):
        findings = svg_findings(svg, where)
        waivers = Counter(diagram.get("clip_waivers", ()))
        for finding in findings:
            if waivers[finding.waiver_key] > 0:
                waivers[finding.waiver_key] -= 1
            else:
                problems.append(str(finding))
        for stale in sorted(waivers.elements()):
            problems.append(
                f"{where}: stale clip_waivers entry {stale!r} no longer occurs; remove it"
            )

    if problems:
        raise CheckError("; ".join(problems))
