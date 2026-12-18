"""Arc-strap setup pictures for the ``plate-strap`` template.

Plan views look down on the fixture plate with the operator at the bottom of
the page: +X right from the plate's end stop (X0), the fence at the back (Y0)
and the blank in front of it. For the faces and the hub hole edge clamps at
the front push it against the fence; for the outline it is bonded to the
plate and screwed down through the hub hole, the fence notched under the
strap's tips. The strap outline, hub hole and notch extents come from the
adapter; plate, fence and cutter sizes from authored parameters; the supports
under the plate's overhang from the setup's beam. The plate, fence, stop,
screw, clamps and supports are schematic symbols. Z0, the plate's top, which
a plan cannot show edge on, is labelled under the plate and led onto it.
"""

from __future__ import annotations

import math
from typing import NamedTuple
from xml.etree import ElementTree

from prechips._font_metrics import text_width
from prechips.cad import CadError, _shorthand
from prechips.cad_diagrams import (
    Element,
    Layout,
    _cad,
    _el,
    _line,
    _rect,
    declared_supports,
)
from prechips.jig_diagrams import (
    _datum_label,
    _finish,
    _groups,
    _label,
    _param,
    _title,
)
from prechips.shaft_diagrams import CHAR, FONT, WIDTH, _callouts, _dimension

Groups = dict[str, list[Element]]
Point = tuple[float, float]

_TITLES = {
    "saw": "Top view, bar end at the left",
    "rough": "Plan: blank on the plate; rough one face, flip, rough the other",
    "finish": "Plan: blank reseated; finish the first face",
    "hub": "Plan: last face finished; hub hole spotted, drilled and reamed",
    "outline": "Plan: blank bonded to the plate, screwed down at the hub; outline",
    "inspect": "Finished strap, either face up",
}
_CLAMP = 16.0  # schematic edge-clamp body, px
_SUPPORT = 9.0  # schematic support head under the plate, radius px
_SUPPORTS = {"jack": "jack", "jack_screw": "jack screw", "stand": "stand"}
_X0_LABEL = "X0: end stop"
_Y0_LABEL = "Y0: fence face"
_Z0_LABEL = "Z0: plate top"
_TITLE_CLEAR = 34.0  # the highest a label's text may rise, below the title, px
_BACK = 96.0  # the fence's back edge below the title and the back labels, px
_KNEE = 18.0  # the supports' leader knee above the jaws, px
_SAMPLE = 2.0  # outline sampling step along the arcs, mm
_TAPE_PEEK = (
    20.0  # schematic tape showing past the bonded blank's right end and front edge, px
)


def _outline(values: dict) -> dict:
    outline = values.get("outline")
    if not isinstance(outline, dict):
        raise CadError("cad.outline: expected the strap outline for the diagram")
    return outline


def _loop(outline: dict) -> list[Point]:
    """The strap outline, model mm, from the top arc's left end clockwise as
    drawn."""
    centre = outline["centre_y"]

    def arc(radius: float, reach: float) -> list[Point]:
        count = max(2, math.ceil(2 * reach / _SAMPLE))
        xs = [-reach + 2 * reach * index / count for index in range(count + 1)]
        return [(x, centre - math.sqrt(radius**2 - x**2)) for x in xs]

    top = arc(outline["top_radius"], outline["top_end"][0])
    bottom = arc(outline["bottom_radius"], outline["foot"][0])
    cx, cy = outline["corner"]
    return [*top, (cx, cy), *reversed(bottom), (-cx, cy)]


def _offset(points: list[Point], distance: float) -> list[Point]:
    """Each vertex moved ``distance`` outward along its mean edge normal."""
    area = sum(
        a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1])
    )
    sign = 1 if area > 0 else -1
    result = []
    for index, (x, y) in enumerate(points):
        before, after = points[index - 1], points[(index + 1) % len(points)]
        normals = []
        for (x0, y0), (x1, y1) in ((before, (x, y)), ((x, y), after)):
            length = math.hypot(x1 - x0, y1 - y0)
            normals.append((sign * (y1 - y0) / length, -sign * (x1 - x0) / length))
        nx, ny = normals[0][0] + normals[1][0], normals[0][1] + normals[1][1]
        norm = math.hypot(nx, ny)
        nx, ny = nx / norm, ny / norm
        # Keep the offset distance square to both edges at a corner.
        cosine = max(0.3, nx * normals[0][0] + ny * normals[0][1])
        result.append((x + nx * distance / cosine, y + ny * distance / cosine))
    return result


def _path(points: list[Point], close: bool = True) -> str:
    body = " L".join(f"{x:.1f} {y:.1f}" for x, y in points)
    return f"M{body}" + (" Z" if close else "")


class _Plan:
    """Setup frame to page: X from the plate's end stop, Y into the blank."""

    def __init__(self, values: dict, parameters: dict) -> None:
        plate = values.get("plate_x_mm")
        if not isinstance(plate, list) or len(plate) != 2:
            raise CadError("process.plate_x_mm: expected the plate's [start, end]")
        self.plate = (float(plate[0]), float(plate[1]))
        self.plate_width = _param(parameters, "plate_width_mm")
        self.fence = _param(parameters, "fence_width_mm")
        self.length = _cad(values, "blank_length_mm")
        self.width = _cad(values, "blank_width_mm")
        self.scale = 640 / (self.plate[1] - self.plate[0])
        self.x0 = 40 - self.plate[0] * self.scale
        # The fence's front face (Y0), below the title and the back labels,
        # and below the supports' label row when the setup declares any: as
        # deep as that label's leader rises (see _support_label).
        self.y0 = _BACK + self.fence * self.scale
        self.support_label = _support_label(self)
        if self.support_label is not None:
            self.y0 += self.support_label.drop
        self.hub_x = _param(parameters, "hub_x_mm")
        self.hub_y = _param(parameters, "hub_y_mm")
        stations = values.get("clamp_x_mm")
        if not isinstance(stations, list) or not stations:
            raise CadError("cad.clamp_x_mm: expected the clamp stations")
        self.clamps = [float(x) for x in stations]

    def px(self, x: float) -> float:
        return self.x0 + x * self.scale

    def py(self, depth: float) -> float:
        """Page y of a point ``depth`` in front of the fence face."""
        return self.y0 + depth * self.scale

    def model(self, outline: dict, point: Point) -> Point:
        x, y = point
        return self.px(self.hub_x + x), self.py(self.hub_y - (y - outline["hub_y"]))

    @property
    def front(self) -> float:
        return self.py(self.width)


_JAW = 10.0  # schematic vise-jaw depth beyond the plate's long side, px


def _fixture(
    groups: Groups,
    plan: _Plan,
    clamps: list[float],
    notches: list[list[float]],
    parameters: dict,
) -> float:
    """Plate in the vise jaws, fence with its notches, end stop and edge
    clamps; returns the lowest fixture y."""
    left, right = plan.px(plan.plate[0]), plan.px(plan.plate[1])
    back = plan.y0 - plan.fence * plan.scale
    bottom = back + plan.plate_width * plan.scale
    # The jaws grip the plate's long sides, centred along it.
    jaw_left, jaw_right = _jaws(plan, parameters)
    groups["clamp"] += [
        _rect(jaw_left, back - _JAW, jaw_right - jaw_left, _JAW),
        _rect(jaw_left, bottom, jaw_right - jaw_left, _JAW),
    ]
    groups["fixture-plate"] += [
        _rect(left, back, right - left, bottom - back),
        _rect(left, back, right - left, plan.y0 - back),
    ]
    for start, end in notches:
        groups["holes"].append(
            _rect(plan.px(start), back, (end - start) * plan.scale, plan.y0 - back)
        )
    groups["datum"].append(_line(left, plan.y0, right, plan.y0))
    # Y0 names the fence face along its whole length: its label ends at the
    # plate's right end unless the supports' leader needs that place.
    label = plan.support_label
    y0_end = right if label is None else label.y0_end
    _datum_label(groups, y0_end, back - _JAW - 6, _Y0_LABEL, "end")
    groups["datum"].append(_line(plan.px(0), plan.y0, plan.px(0), plan.front))
    _datum_label(groups, plan.px(0) + 4, back - _JAW - 6, _X0_LABEL, "start")
    # The end stop stands on the plate at the blank's left end, from the
    # plate's left end (or a block's width, on a plate that starts at X0) to
    # the stop face, across the blank's whole end: part of the fixture, like
    # the fence.
    stop = left if left < plan.px(0) else plan.px(0) - _CLAMP
    groups["fixture-plate"].append(
        _rect(stop, plan.y0, plan.px(0) - stop, plan.front - plan.y0)
    )
    for station in clamps:
        groups["clamp"].append(
            _rect(plan.px(station) - _CLAMP / 2, plan.front, _CLAMP, _CLAMP)
        )
    _supports(groups, plan, back, bottom)
    base = bottom + _JAW
    groups["axis"] += [
        _line(left, base + 30, left + 36, base + 30),
        _line(left, base + 30, left, base + 2),
    ]
    _label(groups, left + 40, base + 35, "+X")
    _label(groups, left + 6, base + 14, "+Y")
    return base


def _plate_z0(
    groups: Groups,
    plan: _Plan,
    items: list,
    base: float,
    covers: list[tuple[float, float, float, float]],
) -> None:
    """Z0 under the plate at its right end, left of any callout's leader
    there (they run down to their row from ``items``' anchors) and clear of
    the axes at the plate's left end, led up onto the plate where it shows
    in front of everything ``covers`` (boxes: blank, tape, clamps) there;
    ``base`` is the fixture's lowest y. Refused where either has no room."""
    width = text_width(_Z0_LABEL, FONT, bold=True)
    end = plan.px(plan.plate[1])
    for x in sorted((item[0] for item in items), reverse=True):
        if end - width - 6 <= x <= end + 6:
            end = x - 8
    # The axes' "+X" ends about 64 px past the plate's left end.
    if end - width < plan.px(plan.plate[0]) + 70:
        raise CadError("plate-strap: no room under the plate for the Z0 label")
    x = end - 6
    front = base - _JAW
    shown = max(
        [plan.y0] + [y + h for left, y, w, h in covers if left - 2 <= x <= left + w + 2]
    )
    if front - shown < 4:
        raise CadError(
            "plate-strap: no plate shows in front of the blank for the Z0 leader"
        )
    baseline = base + 20
    dot = (shown + front) / 2
    groups["leader"] += [
        _line(x, baseline - FONT, x, dot),
        _el("circle", cx=x, cy=dot, r=1.8, **{"class": "leader-dot"}),
    ]
    _datum_label(groups, end, baseline, _Z0_LABEL, "end")


class _SupportLabel(NamedTuple):
    """Where the declared supports' one label goes (see _support_label)."""

    x: float  # the leader's page x
    dy: float  # the leader end's page-y offset from the heads' centre (- is above)
    text: str
    drop: float  # how far the plan moves down for the label to clear the title
    y0_end: float  # where the Y0 datum label ends, page x


def _support_label(plan: _Plan) -> _SupportLabel | None:
    """The declared supports' one label; None when the setup declares none.

    The leader rises from a support's head, its top or else either side, to
    the label row above the datum labels: the first, left to right, that
    misses both datum labels and the X0 line. When every head is hemmed in,
    the Y0 label, which may stand anywhere along the fence, moves left of
    the heads under it; a plate whose heads are still hemmed in is refused.
    """
    supports = declared_supports()
    if not supports:
        return None
    names = []
    for kind, _, _ in supports:
        name = _SUPPORTS.get(kind, "support")
        if name not in names:
            names.append(name)
    text = f"{' and '.join(names)} under the plate"
    # The datum labels' spans, bold: a tenth wider than plain text, and the
    # X0 line the end stop's leader would otherwise run down.
    x0, right = plan.px(0), plan.px(plan.plate[1])
    x0_label = (x0 + 4, x0 + 4 + len(_X0_LABEL) * CHAR * 1.1)
    y0_width = len(_Y0_LABEL) * CHAR * 1.1
    stations = sorted(plan.px(station) for _, station, _ in supports)
    heads = ((0.0, -_SUPPORT), (-_SUPPORT, 0.0), (_SUPPORT, 0.0))

    def clear(y0_end: float) -> tuple[float, float] | None:
        taken = (x0_label, (y0_end - y0_width, y0_end), (x0, x0))
        for station in stations:
            for dx, dy in heads:
                x = station + dx
                if all(not low - 2 <= x <= high + 2 for low, high in taken):
                    return x, dy
        return None

    y0_end = right
    found = clear(y0_end)
    if found is None:
        under = [x for x in stations if x + _SUPPORT >= right - y0_width - 2]
        if under:
            y0_end = min(under) - _SUPPORT - 6
            if y0_end - y0_width > x0_label[1] + 8:
                found = clear(y0_end)
    if found is None:
        raise CadError(
            "plate-strap: every declared support's head is hemmed in by the "
            "datum labels, where its label's leader would cross them"
        )
    x, dy = found
    # As _callouts places one label: its centre kept on the page, its leader
    # rising by a third of how far that moves it, at least 16 px.
    width = len(text) * CHAR + 12
    centre = min(max(x, 10 + width / 2), WIDTH - 10 - width / 2)
    gap = max(16.0, min(80.0, abs(centre - x) / 3))
    # From the leader's knee the text's top stands gap + 5 + FONT higher, as
    # _callouts places it; the plan moves down by as much as that is short.
    top = _BACK - _JAW - _KNEE - gap - 5 - FONT
    return _SupportLabel(x, dy, text, max(0.0, _TITLE_CLEAR - top), y0_end)


def _supports(groups: Groups, plan: _Plan, back: float, bottom: float) -> None:
    """The supports declared under the plate's overhang: each one's head,
    hidden by the plate (dashed, unfilled) across its middle, and one label
    above the plate naming them (see _support_label)."""
    label = plan.support_label
    if label is None:
        return
    middle = (back + bottom) / 2
    for _, station, _ in declared_supports():
        groups["fixture-support"].append(
            _el("circle", cx=plan.px(station), cy=middle, r=_SUPPORT, fill="none")
        )
    # A row of its own above the datum labels: the callouts below the plate
    # already fill the printed width.
    _callouts(
        groups,
        [(label.x, middle + label.dy, [label.text])],
        back - _JAW - _KNEE,
        above=True,
    )


def _jaws(plan: _Plan, parameters: dict) -> tuple[float, float]:
    """The vise jaws' page x span: centred on the plate, cut off a little
    past its ends when the jaws are longer than the plate."""
    left, right = plan.px(plan.plate[0]), plan.px(plan.plate[1])
    half = _param(parameters, "vise_jaw_width_mm") * plan.scale / 2
    middle = (left + right) / 2
    return max(middle - half, left - 30), min(middle + half, right + 30)


def _blank_plan(
    groups: Groups, plan: _Plan, roles: tuple[str, ...]
) -> tuple[float, float, float, float]:
    """Draw the blank's plan box (x, y, width, height) in each role; return it."""
    box = (plan.px(0), plan.y0, plan.length * plan.scale, plan.front - plan.y0)
    for role in roles:
        groups[role].append(_rect(*box))
    return box


def _tape_box(
    plan: _Plan, box: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    """The bonded blank's tape: the blank's box run on past its right end and
    its front edge by up to ``_TAPE_PEEK`` px each, clamped to the plate."""
    x, y, width, height = box
    plate_front = plan.py(plan.plate_width - plan.fence)
    right = max(min(_TAPE_PEEK, plan.px(plan.plate[1]) - (x + width)), 0.0)
    front = max(min(_TAPE_PEEK, plate_front - (y + height)), 0.0)
    return x, y, width + right, height + front


def _tape_peek(plan: _Plan, box: tuple[float, float, float, float]) -> Element:
    """The tape's box (``_tape_box``) drawn."""
    return _rect(*_tape_box(plan, box))


def _hub(plan: _Plan, values: dict) -> tuple[Point, float]:
    """The hub hole's page centre and radius."""
    outline = _outline(values)
    centre = plan.model(outline, (0.0, outline["hub_y"]))
    return centre, values["hub_dia_band_mm"][0] * plan.scale / 2


def _faces(
    groups: Groups, plan: _Plan, values: dict, parameters: dict, step: str
) -> Layout:
    bottom = _fixture(groups, plan, plan.clamps, [], parameters)
    box = _blank_plan(groups, plan, ("part-arriving", "part-kept"))
    radius = _param(parameters, "face_cutter_dia_mm") / 2 * plan.scale
    middle = (plan.y0 + plan.front) / 2
    # On its pass over the blank, entering at the end-stop end.
    start = plan.px(0) + radius
    groups["cutter"].append(_el("circle", cx=start, cy=middle, r=radius))
    groups["arrow"].append(
        _line(start + radius + 4, middle, plan.px(plan.length) - 8, middle)
    )
    _label(groups, plan.px(plan.length / 2), middle - 8, "cutter path", "middle")
    blank = (plan.px(plan.length * 0.7), plan.front)
    if step == "rough":
        # The first plate picture names the fixture, the vise and its
        # parallels once; later ones label only what changes.
        jaw_end = _jaws(plan, parameters)[1]
        items = [
            (
                plan.px(plan.clamps[0]),
                plan.front + _CLAMP,
                ["edge clamps at X {{cad.clamp_stations_in}},", "tops below the cut"],
            ),
            (
                *blank,
                [
                    "blank {{process.blank_length_in:g}} × {{process.blank_width_in:g}},",
                    "full face cut",
                ],
            ),
            (
                jaw_end - 12,
                bottom - _JAW / 2,
                ["vise jaws,", "{{process.parallel_height_mm:in.2f}} in parallels"],
            ),
        ]
    else:
        face = "face 1 up" if step == "finish" else "face 2 up"
        items = [(*blank, [f"blank reseated, {face},", "full face cut"])]
    if step == "hub":
        (x, y), radius = _hub(plan, values)
        groups["holes"].append(_el("circle", cx=x, cy=y, r=radius))
        items.append(
            (x, y, ["hub hole X {{cad.hub_x_in:.3f}}", "Y −{{cad.hub_y_in:.3f}}"])
        )
    clamps = [
        (plan.px(x) - _CLAMP / 2, plan.front, _CLAMP, _CLAMP) for x in plan.clamps
    ]
    _plate_z0(groups, plan, items, bottom, [box, *clamps])
    return _finish(groups, _callouts(groups, items, bottom + 40, above=False))


def _outline_plan(
    groups: Groups, plan: _Plan, values: dict, parameters: dict
) -> Layout:
    outline = _outline(values)
    if "fence_notch_x_mm" not in values:
        raise CadError(
            "plate-strap: the outline step needs the bonded-outline parameters"
        )
    notches = [values["fence_notch_left_x_mm"], values["fence_notch_right_x_mm"]]
    bottom = _fixture(groups, plan, [], notches, parameters)
    # The blank lies on its tape, which shows where the plate's strips run on
    # past its right end and its front edge (never off the plate); the blank
    # is drawn as the waste the outline leaves round the strap, its long edge
    # on the fence face and its end on the end stop.
    box = _blank_plan(groups, plan, ("part-waste", "part-arriving"))
    groups["bond"].append(_tape_peek(plan, box))
    # The outline cutter on its first pass: the fence sliver inside the right
    # notch, along +X just in front of the fence face.
    cut = _param(parameters, "outline_cutter_dia_mm") / 2 * plan.scale
    notch_start, notch_end = (plan.px(x) for x in notches[1])
    cutter_x, cutter_y = notch_start + cut + 2, plan.y0 + cut
    groups["cutter"].append(_el("circle", cx=cutter_x, cy=cutter_y, r=cut))
    # Along +X even past a notch too short to hold the arrow.
    arrow_end = max(notch_end - 2, cutter_x + cut + 14)
    groups["arrow"].append(_line(cutter_x + cut + 2, cutter_y, arrow_end, cutter_y))
    points = _loop(outline)
    inner = [plan.model(outline, point) for point in points]
    outer = [
        plan.model(outline, point)
        for point in _offset(points, _cad(values, "slot_reach_mm"))
    ]
    # The slot: the outer wall's loop with the strap's own, wound the other
    # way, cut out of it.
    ring = f"{_path(outer)} {_path(inner[::-1])}"
    groups["part-removed"].append(_el("path", d=ring))
    groups["part-kept"].append(_el("path", d=_path(inner)))
    (x, y), _ = _hub(plan, values)
    flange = _param(parameters, "bushing_flange_dia_mm") * plan.scale / 2
    # Screw and washer are hardware, not a clamp in the key's sense; drawn
    # with the holes so they lie over the strap.
    groups["holes"].append(
        _el("circle", cx=x, cy=y, r=flange, **{"class": "part-rest"})
    )
    tip = (notch_start + notch_end) / 2
    # The leader lands on the blank between the slot and its front edge:
    # midway across that strip, over the bottom arc 0.6 of the way out to its
    # end.
    reach = -0.6 * outline["foot"][0]
    wall = outline["bottom_radius"] + _cad(values, "slot_reach_mm")
    blank_x, slot = plan.model(
        outline, (reach, outline["centre_y"] - math.sqrt(wall**2 - reach**2))
    )
    items = [
        (
            blank_x,
            (slot + plan.front) / 2,
            ["blank on tape, long edge", "on the fence; no edge clamps"],
        ),
        (x, y, ["screw and washer", "at the hub hole"]),
        (
            tip,
            plan.y0 - plan.fence * plan.scale / 2,
            ["fence notched under both tips;", "end mill's first pass there"],
        ),
    ]
    _plate_z0(groups, plan, items, bottom, [box, _tape_box(plan, box)])
    return _finish(groups, _callouts(groups, items, bottom + 40, above=False))


def _saw(groups: Groups, parameters: dict) -> Layout:
    length = _param(parameters, "blank_length_in")
    width = _param(parameters, "blank_width_in")
    kerf = _param(parameters, "kerf_in")
    scale = 560 / (length + 3)
    x, top = 40.0, 70.0
    bottom = top + max(width * scale, 30)
    x1 = x + length * scale
    groups["part-kept"].append(_rect(x, top, x1 - x, bottom - top))
    _label(groups, (x + x1) / 2, (top + bottom) / 2 + 5, "blank", "middle")
    _dimension(groups, x, x1, top - 16, top, "{{process.blank_length_in:g}}")
    groups["part-removed"].append(_rect(x1, top, max(kerf * scale, 3), bottom - top))
    rest = x1 + max(kerf * scale, 3)
    groups["part-rest"].append(_rect(rest, top, 680 - rest, bottom - top))
    _label(groups, (rest + 680) / 2, (top + bottom) / 2 + 5, "bar", "middle")
    _label(
        groups,
        x,
        bottom + 22,
        "{{process.quantity:d}} blanks, one after another from the bar end",
    )
    return _finish(groups, bottom + 28)


def _inspect(groups: Groups, values: dict) -> Layout:
    outline = _outline(values)
    points = _loop(outline)
    half = outline["corner"][0]
    scale = 620 / (2 * half)
    top = 122.0

    def page(point: Point) -> Point:
        x, y = point
        return 50 + (x + half) * scale, top + (outline["top_end"][1] - y) * scale

    groups["part-kept"].append(_el("path", d=_path([page(point) for point in points])))
    hub = page((0.0, outline["hub_y"]))
    radius = values["hub_dia_band_mm"][0] * scale / 2
    groups["holes"].append(_el("circle", cx=hub[0], cy=hub[1], r=radius))
    left, right = page((-half, outline["corner"][1])), page(outline["corner"])
    # Both edge heights are taken on the hub's centre line: the centre line
    # runs edge to edge there and each callout's leader lands on its end.
    high = page((0.0, outline["centre_y"] - outline["top_radius"]))[1]
    low = page((0.0, outline["bottom_y"]))[1]
    groups["centre-line"].append(_line(hub[0], high, hub[0], low))
    _dimension(
        groups,
        left[0],
        right[0],
        top - 56,
        # Stopped short of the corner, which the corner callout's leader leaves.
        left[1] - 8,
        f"({_shorthand(_cad(values, 'overall_length_in'), 2)})",
    )
    _callouts(
        groups,
        [
            (
                hub[0],
                high,
                [
                    "top edge {{cad.top_height_min_in:.3dot}}–{{cad.top_height_max_in:.3dot}} from the hub centre, on its centre line"
                ],
            )
        ],
        # Above the tips, the outline's highest points, whatever the arc's sag.
        top - 6,
        above=True,
        gap=10.0,
    )
    # The hub leader leaves the hole's rim clear of the centre line, which
    # the bottom-edge leader continues.
    foot = page(outline["foot"])
    items = [
        (
            hub[0] - radius,
            hub[1],
            [
                "hub Ø{{cad.hub_dia_min_in:.4dot}}–{{cad.hub_dia_max_in:.4dot}}",
                "reamed through",
            ],
        ),
        (
            hub[0],
            low,
            [
                "bottom edge {{cad.bottom_height_min_in:.3dot}}–{{cad.bottom_height_max_in:.3dot}}",
                "on the hub centre line",
            ],
        ),
        (
            foot[0],
            foot[1],
            [
                "bottom corner",
                "{{cad.foot_slant_min_in:.3f}}–{{cad.foot_slant_max_in:.3f}} slant",
            ],
        ),
        (
            right[0],
            right[1],
            [
                "top corner",
                "{{cad.corner_slant_min_in:.3f}}–{{cad.corner_slant_max_in:.3f}} slant",
            ],
        ),
    ]
    bottom = _callouts(groups, items, low + 46, above=False)
    # The drawing's corner stations run along the strap; calipers from the
    # hub read the slant, so that is what the picture prints.
    _label(
        groups,
        40,
        bottom + 22,
        "Slant: straight from the hub centre to the corner (over a pin in the hole, less half the pin).",
    )
    return _finish(groups, bottom + 28)


def _plate_strap(values: dict, parameters: dict, root: ElementTree.Element) -> Layout:
    step = root.attrib.pop("data-step", None)
    if step not in _TITLES:
        raise CadError(
            f"plate-strap: data-step must be one of {', '.join(_TITLES)}, not {step!r}"
        )
    groups = _groups(root)
    _title(groups, 40, 24, _TITLES[step])
    if step == "saw":
        return _saw(groups, parameters)
    if step == "inspect":
        return _inspect(groups, values)
    plan = _Plan(values, parameters)
    if step == "outline":
        return _outline_plan(groups, plan, values, parameters)
    return _faces(groups, plan, values, parameters, step)


STRAP_LAYOUTS = {"plate-strap": _plate_strap}
