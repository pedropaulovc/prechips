"""Turned-part lathe pictures for the ``turned-bush`` template.

One view from above per setup, spindle axis across the page, chuck at the
left, tailstock at the right, operator side at the bottom (the cross-slide
feeds in up the page). ``data-hold``
names how the work is held:

- ``bar``: round bar in the chuck, ``process.parts_per_pull`` parts (one by
  default) out past the jaws, each a ``cad.pitch_mm`` along the bar;
- ``block``: a squared blank (``process.blank_side_in``) in the 4-jaw;
- ``regrip``: the parted part turned round, the jaws on its ``data-grip``
  diameter over a shim wrap, ``cad.regrip_allowance_mm`` (left on by the
  parting) on its out end to face; it may turn what stands out of the
  jaws, never a diameter inside them, and then marks Z0 on its out end;
  ``data-z0="out"`` marks Z0 there without turning (a DRO set from a
  measured length; its facing callout then reads "face to Z0"), and ``data-seat="none"`` draws the chuck body clear of
  the part's end, nothing behind it (default ``chuck``: seated on the body);
  unseated, the grip reaches the part's chuck-side end or only smaller
  diameters stand behind it, inside the jaws' bore;
- ``mandrel``: the squared blank on a bolt through its bore, the bolt in the
  chuck, a washer and nut on each face;
- ``inspect``: the finished part alone on the bench with its printed sizes,
  its datum end labelled ``data-datum`` (default "datum end": a bench check
  sets no Z0).

``data-out`` (``datum`` or ``far``) names the part's end toward the
tailstock; ``data-work`` lists what the setup does, from ``face``,
``centre``, ``drill``, ``ream``, ``turn``, ``knurl``, ``recess``, ``pocket``,
``tap``, ``countersink``, ``chamfer`` and ``part``; ``data-turn`` names the
diameters a setup with ``turn`` turns (``outer``, ``step``, ``step_*``; all
by default on the bar or blank, required in a regrip; a knurled diameter is
turned to its knurl blank): on the bar or blank another diameter stands at
the largest turned
here where those passes run over it, else as it arrived, for a later setup;
with ``turn`` in ``data-done`` it names what the earlier operation turned,
the same way; in a regrip the others are finished already, and on a regrip
that faces before it turns (no ``turn`` in ``data-work``) it names the
diameters still to turn, drawn as they arrived; ``data-chamfers`` names the
chamfers a setup with ``chamfer`` cuts (all by default); ``data-chuck``
(``3-jaw`` or ``4-jaw``) names the chuck;
On a bar or block a part not turned (``turn`` in neither ``data-work`` nor
``data-done``) stands at the bar's size. ``data-done`` (a bar or block
hold) lists what an earlier setup or
operation made, drawn made with no tool and no callout, from ``face`` (Z0
marked), ``turn`` (the part stands turned, no arriving bar over it),
``centre`` (nothing to draw), ``drill``, ``step-drill``, ``ream``,
``pocket``, ``bore-holder`` (the pocket at its bored size), ``tap`` and
``recess`` (their holes drawn) and ``form`` (a concave neck formed: its arc
drawn, else its blank at the seat Ø, turned as such),
so one operation's picture shows only its own tool; the turning tool is a
symbol, called out "turning tool (schematic)" with the facing text and
"cross-slide in" when it faces; every tool drawn has
its feed arrowed, and the parting blade is drawn at
``process.blade_width_in`` when given (else the kerf), its tailstock-side
face on the parting line;
``step-drill`` (``process.step_drill_dia_in`` to its full diameter at
``process.step_drill_depth_in``), ``hole-chamfer`` (a 90° chamfer mill,
``process.hole_chamfer_dia_in``, breaking the bore's edge by its chamfer on
the pocket floor, or the faced end without a pocket), ``bore-holder`` (an
end mill, ``process.bore_tool_dia_in``, in a boring holder from the
cross-slide, on the pocket wall to its floor) and ``plunge`` (a sharp-nose
tool, flank on the shoulder face, plunged at the root) are further tools
for ``data-work``;
``process.centre_drill_body_in``, ``centre_drill_pilot_in`` and
``centre_spot_dia_in`` draw the centre drill to scale;
``process.pocket_plunge_dia_in`` (and ``pocket_plunge_depth_in``) a pocket
plunged under size until ``bore-holder`` bores it out;
``process.tap_drill_depth_mm`` a through tap's hole drilled on past the part
to that full-diameter depth from the faced end;
``data-tap="wrench"`` draws the tap turned in a T-handle wrench (the
tool's colour) guided by the tailstock's dead centre, its point in the
wrench's centre hole (a work holder's colour), not driven from the
tailstock;
``data-member`` draws a member on its own bar (the default member when
omitted or named). Part
sizes come from the adapter; chuck, jaws, lathe bits, bolt and nut are
schematic symbols. The tailstock tool is drawn to scale (see ``_tailstock``):
the setup's last tailstock operation's tool at the end of its cut, broken off
short outside the part. Material arriving is dashed, material removed in the
setup hatched, material kept solid, holes made by now dashed as hidden edges.
"""

from __future__ import annotations

import math
from xml.etree import ElementTree

from prechips.cad import CadError
from prechips.cad_diagrams import Element, Layout, _bound, _cad, _el, _line, _rect
from prechips.jig_diagrams import _datum_label, _finish, _groups, _param, _title
from prechips.shaft_diagrams import CHAR, WIDTH, _break, _callouts, _dimension
from prechips.tool_shapes import _DRILL_POINT_DEG, _tool

Groups = dict[str, list[Element]]

_HOLDS = ("bar", "block", "regrip", "mandrel", "inspect")
_OUTS = ("datum", "far")
_Z0S = ("datum", "out")
_SEATS = ("chuck", "none")
_WORK = (
    "face",
    "centre",
    "drill",
    "ream",
    "turn",
    "knurl",
    "recess",
    "pocket",
    "tap",
    "countersink",
    "chamfer",
    "part",
    "step-drill",
    "hole-chamfer",
    "bore-holder",
    "plunge",
)
# The tailstock's tools, in the order a setup runs them.
_TAILSTOCK = (
    "centre",
    "drill",
    "step-drill",
    "ream",
    "pocket",
    "hole-chamfer",
    "countersink",
    "tap",
)
# What an earlier setup or operation made, drawn made with no tool.
_DONE = (
    "face",
    "turn",
    "centre",
    "drill",
    "step-drill",
    "ream",
    "pocket",
    "bore-holder",
    "tap",
    "recess",
    "form",
)
_CHUCKS = ("3-jaw", "4-jaw")
# Work that draws the turning tool at the out end.
_TURNING = {"turn", "face", "chamfer"}
_TITLES = {
    "bar": "Bar in the chuck, seen from above",
    "block": "Squared blank in the 4-jaw, seen from above",
    "regrip": "Part turned round in the chuck, seen from above",
    "mandrel": "Blank on the bolt mandrel, seen from above",
    "inspect": "Finished part, seen from the side",
}
_LEFT = 70.0  # chuck face of the body, page px
_CHUCK = 40.0  # schematic chuck body width, px
_JAW = 22.0  # schematic jaw depth, px
_SHIM = 3.0  # shim wrap under regrip jaws, px
_GAP = 14.0  # an unseated regrip: chuck body behind the part's end, px
_AXIS = 270.0  # spindle axis, page px
# The tailstock tool drawn out past the arriving end before its break line,
# px: its stick-out from the chuck or wrench is not on record.
_STICK = 60.0


def _segments(values: dict, outer: str) -> list[tuple[str, float, float, float]]:
    """``(name, z0, z1, radius)`` of the turned diameters; ``outer`` names the
    member's outer (``outer`` for the default member)."""
    return [
        (
            name,
            float(values[f"{name}_z0_mm"]),
            _cad(values, f"{name}_z1_mm"),
            _cad(values, f"{name}_dia_mm") / 2,
        )
        for name in (outer, "step", *values.get("step_diameters", []))
        if f"{name}_dia_mm" in values
    ]


def _knurl_lines(name: str) -> list[str]:
    return [
        f"{{{{cad.{name}_knurl_pattern}}}} knurl",
        f"{{{{cad.{name}_knurl_tpi}}}} TPI",
    ]


def _countersinks(values: dict, out: str | None = None) -> list[str]:
    """The part's countersinks; with ``out``, those at the end toward the
    tailstock (``datum``: the datum end; ``far``: the far end or recess)."""
    ends = {"datum": {"datum_end"}, "far": {"far_end", "recess"}}.get(out)
    return [
        name
        for name in values.get("countersinks", [])
        if ends is None or ends & set(values[f"{name}_ends"])
    ]


_CSK_ENDS = {"datum_end": "datum end", "far_end": "far end", "recess": "in the recess"}


def _csk_text(name: str) -> str:
    return (
        f"countersink Ø{{{{cad.{name}_dia_max_in:.2dot}}}} max"
        f" × {{{{cad.{name}_angle_deg:.0f}}}}°"
    )


def _recess_lines() -> list[str]:
    return [
        "recess Ø{{cad.recess_dia_min_in:.2dot}}–{{cad.recess_dia_max_in:.2dot}}",
        "to Ø{{cad.recess_floor_dia_min_in:.2dot}}–{{cad.recess_floor_dia_max_in:.2dot}} floor,",
        "{{cad.recess_depth_min_in:.2dot}}–{{cad.recess_depth_max_in:.2dot}} deep",
    ]


def _recess_anchor(page: _Page, values: dict) -> tuple[float, float]:
    """Mid-point of the recess's lower cone line, where its leader lands."""
    x = (page.x(values["length_mm"]) + page.x(values["recess_z0_mm"])) / 2
    radius = (values["recess_dia_mm"] + values["recess_floor_dia_mm"]) / 4
    return x, 2 * _AXIS - page.up(radius)


def _knurl_wheel(
    groups: Groups,
    below: list,
    values: dict,
    page: _Page,
    segments: list,
    tool_x: float,
    chuck_x: float,
) -> None:
    """The knurl on each knurled diameter: its wheel (no size on record,
    schematic) on the operator's side at the middle of the diameter, its
    teeth along the axis for a straight knurl, crossed for a diamond, the
    holder behind it, fed along toward the chuck: arrowed on the holder's
    tailstock side, or its chuck side when the turning tool (from
    ``tool_x``) stands in the way, refused when the parting blade or the
    jaws (up to ``chuck_x``) stand there too."""
    for name, z0, z1, radius in segments:
        if f"{name}_knurl_tpi" not in values:
            continue
        a, b = page.span(z0, z1)
        x, y = (a + b) / 2, 2 * _AXIS - page.up(radius)
        groups["cutter"] += [
            _rect(x - 7, y, 14, 20),
            _rect(x - 11, y + 20, 22, 30),
        ]
        if values[f"{name}_knurl_pattern"] == "straight":
            teeth = [_line(x - 7, y + k, x + 7, y + k) for k in (5, 10, 15)]
        else:
            teeth = [_line(x - 7, y + k, x + 7, y + k + 8) for k in (0, 6, 12)]
            teeth += [_line(x - 7, y + k + 8, x + 7, y + k) for k in (0, 6, 12)]
        groups["cutter"] += teeth
        if x + 48 < tool_x:
            groups["arrow"].append(_line(x + 44, y + 36, x + 16, y + 36))
        elif x - 50 > chuck_x:
            groups["arrow"].append(_line(x - 16, y + 36, x - 44, y + 36))
        else:
            raise CadError(
                f"turned-bush: no room for {name}'s knurl feed arrow between"
                " the turning tool and the blade or jaws: knurl in its own"
                " picture"
            )
        below.append((x, y + 50, ["knurl wheel and holder", "(schematic)"]))


def _recess_tool(
    groups: Groups, below: list, values: dict, page: _Page, x_tail: float
) -> None:
    """The dish's tool, a turning tool (no size on record, schematic), its
    nose at the floor's corner on the operator's side, its body out of the
    dish past the face (``x_tail``, the arriving end) and past a Z0 label
    set beside it; its feed arrowed along the flank, the compound's travel
    from the floor out to the rim, a fixed 30 px at the flank's angle,
    short of the centre line's end."""
    x_floor, x_rim = page.x(values["recess_z0_mm"]), page.x(values["length_mm"])
    y_floor = 2 * _AXIS - page.up(values["recess_floor_dia_mm"] / 2)
    y_rim = 2 * _AXIS - page.up(values["recess_dia_mm"] / 2)
    end = x_tail + 66
    groups["cutter"].append(
        _el(
            "path",
            d=f"M{x_floor:.2f} {y_floor:.2f}L{x_floor + 6:.2f} {y_floor - 5:.2f}"
            f"H{end:.2f}V{y_floor:.2f}Z",
        )
    )
    dx, dy = x_rim - x_floor, y_rim - y_floor
    run = math.hypot(dx, dy)
    start = end + 8
    tip = (start + 30 * dx / run, y_floor + 30 * dy / run)
    groups["arrow"].append(_line(start, y_floor, *tip))
    below.append((end - 6, y_floor, ["turning tool", "(schematic):", *_recess_lines()]))


def _band(key: str, places: int) -> str:
    """``min–max`` tokens of the inch band ``key``."""
    return (
        f"{{{{cad.{key}_min_in:.{places}dot}}}}–{{{{cad.{key}_max_in:.{places}dot}}}}"
    )


def _chamfer_leg(values: dict, name: str) -> str:
    """A chamfer's leg: its band, or its single MAX limit."""
    if f"{name}_leg_min_in" in values:
        return _band(f"{name}_leg", 3)
    return f"{{{{cad.{name}_leg_max_in:.3dot}}}} max"


def _places(values: dict, key: str) -> int:
    """The places a diameter band ``key`` prints at: four on a band under
    .002 in wide (a reamed or ground fit) or when either limit is not a
    whole .001 in (a drill's "Ø.1285 +.004/0" prints .1285–.1325, never
    rounded), else three."""
    ends = [
        values[f"{key}_{end}_in"]
        for end in ("min", "max")
        if f"{key}_{end}_in" in values
    ]
    # Both tests read the inch limits (mm / 25.4) to well inside .0001.
    if len(ends) == 2 and ends[1] - ends[0] < 0.002 - 1e-9:
        return 4
    return 4 if any(abs(x * 1000 - round(x * 1000)) > 1e-6 for x in ends) else 3


def _bore_band(values: dict) -> str:
    """``min–max`` tokens of the bore's band, at ``_places``; a bore printed
    at its tool's size with no band (``bore_ref_in``), that size."""
    if "bore_ref_in" in values:
        return "{{cad.bore_dia_mm:in.4dot}}"
    return _band("bore_dia", _places(values, "bore_dia"))


def _ream_size(values: dict) -> str:
    """What a reamed bore prints: its band when the drawing prints a basic
    size with a plus band (the band is then the acceptance), else its
    nominal, the reamer's size: never a band the drawing only implies."""
    if "bore_basic_in" in values:
        return f"Ø{_bore_band(values)}"
    return "Ø{{cad.bore_dia_mm:in.4dot}}"


def _supplied(values: dict, name: str) -> str:
    """A diameter left as supplied: the plan's bar it is."""
    key = values.get(f"{name}_stock_key", "stock_dia_in")
    return f"bar Ø{{{{process.{key}:.4dot}}}} as supplied"


def _fit_feel(values: dict, name: str) -> list[str]:
    """A diameter made to fit its named mate by feel: the mate, and its
    printed fit band if any, else its REF size; never a measured size."""
    first = f"to fit {{{{cad.{name}_mate}}}} by feel,"
    if f"{name}_interference_min_in" in values:
        return [first, f"{_band(f'{name}_interference', 4)} over"]
    if f"{name}_clearance_min_in" in values:
        return [first, f"{_band(f'{name}_clearance', 4)} under"]
    return [first, f"Ø{{{{cad.{name}_ref_in:.4dot}}}} REF"]


def _size(values: dict, name: str) -> list[str]:
    """The printed acceptance of one turned diameter, on two lines."""
    if values.get(f"{name}_stock"):
        return [f"Ø{{{{cad.{name}_ref_in:.4dot}}}}", "bar as bought"]
    fit = [f"{_band(f'{name}_clearance', 4)} under its mate"]
    if f"{name}_dia_min_in" in values:
        band = [f"Ø{_band(f'{name}_dia', _places(values, f'{name}_dia'))}"]
        if values.get(f"{name}_as_supplied"):
            # Left as supplied: the drawing's band, and the bar the plan
            # names (checked inside that band when the plan loaded), both to
            # .0001 so a bar on a band end never reads outside it.
            band = [f"Ø{_band(f'{name}_dia', 4)}", _supplied(values, name)]
        if f"{name}_knurl_tpi" in values:
            return [f"{band[0]} over", *_knurl_lines(name)]
        # A band with a fit on its mate prints both: the fit holds too.
        return band + fit if f"{name}_clearance_min_in" in values else band
    if f"{name}_fit_feel" in values:
        return _fit_feel(values, name)
    if f"{name}_interference_min_in" in values:
        return ["to its measured mate,", f"{_band(f'{name}_interference', 4)} over"]
    return ["to its measured mate,", f"{_band(f'{name}_clearance', 4)} under"]


def _length_text(values: dict, largest: float) -> str:
    """The axial size; a disc (under a quarter of its largest diameter,
    ``largest`` the drawn part's largest radius) has a thickness."""
    word = "length"
    if values["length_mm"] < largest / 2:
        word = "thickness"
    if values.get("length_supply"):
        return f"{word} {{{{cad.length_min_in:.2dot}}}} MIN"
    return f"{word} {{{{cad.length_min_in:.3dot}}}}–{{{{cad.length_max_in:.3dot}}}}"


class _Page:
    """Stations into the part (from the datum end) mapped onto the page."""

    def __init__(self, x_out: float, scale: float, length: float, out: str) -> None:
        self.x_out, self.scale, self.length, self.out = x_out, scale, length, out

    def x(self, station: float, shift: float = 0.0) -> float:
        """Page x of ``station`` on the part ``shift`` mm further from the out end."""
        depth = station if self.out == "datum" else self.length - station
        return self.x_out - (depth + shift) * self.scale

    def span(self, z0: float, z1: float, shift: float = 0.0) -> tuple[float, float]:
        a, b = self.x(z0, shift), self.x(z1, shift)
        return min(a, b), max(a, b)

    def up(self, radius: float) -> float:
        return _AXIS - radius * self.scale

    def size(self, radius: float) -> float:
        return 2 * radius * self.scale


def _point(dia: float) -> float:
    """The length of a drill's 118° point, ``dia`` across."""
    return dia / 2 / math.tan(math.radians(_DRILL_POINT_DEG / 2))


def _forms(values: dict) -> dict[str, tuple[float, float, float]]:
    """``{name: (waist station, arc radius, waist radius)}`` of the diameters
    formed to a concave arc, mm: the arc the adapter checked, through the
    nominal waist."""
    return {
        name: (
            values[f"{name}_waist_z_mm"],
            values[f"{name}_form_radius_mm"],
            values[f"{name}_nominal_mm"] / 2,
        )
        for name in values.get("formed", [])
    }


def _arc_radius(form: tuple[float, float, float], station: float) -> float:
    """A formed diameter's radius at ``station`` (``form`` from ``_forms``)."""
    waist, arc, radius = form
    return radius + arc - math.sqrt(max(0.0, arc * arc - (station - waist) ** 2))


def _profile(
    page: _Page, segments: list, shift: float, forms: dict | None = None
) -> Element:
    """Solid stepped outline of one part, ``shift`` mm from the out end; a
    diameter in ``forms`` drawn as its concave arc from the waist out to both
    ends."""
    forms = forms or {}
    points = []
    for name, z0, z1, radius in sorted(segments, key=lambda seg: page.x(seg[1], shift)):
        if name not in forms:
            x0, x1 = page.span(z0, z1, shift)
            points += [(x0, page.up(radius)), (x1, page.up(radius))]
            continue
        stations = {z0 + (z1 - z0) * k / 24 for k in range(25)} | {forms[name][0]}
        run = [
            (page.x(z, shift), page.up(_arc_radius(forms[name], z))) for z in stations
        ]
        points += sorted(run)
    top = "L".join(f"{x:.2f} {y:.2f}" for x, y in points)
    bottom = "L".join(f"{x:.2f} {2 * _AXIS - y:.2f}" for x, y in reversed(points))
    return _el("path", d=f"M{top}L{bottom}Z")


def _holes(groups: Groups, values: dict, page: _Page, shift: float, holes: set) -> None:
    """Hidden edges of the named holes (``bore``, ``pocket``, ``tap``,
    ``recess``)."""
    runs = []
    if "bore" in holes and "bore_dia_mm" in values:
        runs.append((values["bore_z0_mm"], values["bore_z1_mm"], values["bore_dia_mm"]))
    if "pocket" in holes and "pocket_dia_mm" in values:
        runs.append((0.0, values["pocket_depth_mm"], values["pocket_dia_mm"]))
    if "recess" in holes and "recess_dia_mm" in values:
        # The cone from the far end's rim down to the flat floor.
        z_rim, z_floor = values["length_mm"], values["recess_z0_mm"]
        rim, floor = values["recess_dia_mm"] / 2, values["recess_floor_dia_mm"] / 2
        points = [
            (page.x(z_rim, shift), page.up(rim)),
            (page.x(z_floor, shift), page.up(floor)),
            (page.x(z_floor, shift), page.up(-floor)),
            (page.x(z_rim, shift), page.up(-rim)),
        ]
        path = "L".join(f"{x:.2f} {y:.2f}" for x, y in points)
        groups["hidden"].append(_el("path", d=f"M{path}"))
    if "tap" in holes and values.get("tap_kind") == "thru":
        # Through the part; a dished far end ends it at the recess floor.
        end = values["length_mm"]
        if "recess" in holes and "recess_z0_mm" in values:
            end = values["recess_z0_mm"]
        runs.append((0.0, end, values["tap_drill_dia_mm"]))
        x0, x1 = page.span(0.0, end, shift)
        radius = values["tap_drill_dia_mm"] / 2
        groups["part-threads"].append(
            _rect(x0, page.up(radius), x1 - x0, page.size(radius))
        )
    elif "tap" in holes and "tap_drill_dia_mm" in values:
        runs.append((0.0, values["tap_drill_depth_mm"], values["tap_drill_dia_mm"]))
        x0, x1 = page.span(0.0, values["tap_thread_depth_mm"], shift)
        radius = values["tap_drill_dia_mm"] / 2
        groups["part-threads"].append(
            _rect(x0, page.up(radius), x1 - x0, page.size(radius))
        )
    for z0, z1, dia in runs:
        x0, x1 = page.span(z0, z1, shift)
        groups["hidden"].append(
            _rect(x0, page.up(dia / 2), x1 - x0, page.size(dia / 2))
        )


def _chuck(
    groups: Groups,
    page: _Page,
    x0: float,
    x1: float,
    radius: float,
    shim: float,
    back: float = 0.0,
) -> None:
    """Chuck body and the upper and lower jaws gripping ``radius`` from x0 to x1.

    ``back`` stands the body that far behind x0, the jaws running out to the
    grip: nothing behind the part seats it.
    """
    top, bottom = page.up(radius) - shim, 2 * _AXIS - page.up(radius) + shim
    body = x0 - back
    groups["fixture-vise"].append(
        _rect(body - _CHUCK, top - _JAW - 8, _CHUCK, bottom - top + 2 * _JAW + 16)
    )
    groups["clamp"] += [
        _rect(body, top - _JAW, x1 - body, _JAW),
        _rect(body, bottom, x1 - body, _JAW),
    ]
    if shim:
        # Shims are work holders too (the palette's ``clamp``); a callout
        # names them.
        groups["clamp"] += [
            _rect(x0, top, x1 - x0, shim),
            _rect(x0, bottom - shim, x1 - x0, shim),
        ]


def _bore_chamfer(values: dict, out: str) -> str | None:
    """The chamfer on the bore's edge reached from the ``out`` end: at that
    end's face, or at the pocket's floor when the pocket opens there."""
    ends = {f"{out}_end"} | ({"pocket"} if out == "datum" else set())
    return next(
        (
            key.removesuffix("_edge_of")
            for key, hole in values.items()
            if key.startswith("chamfer_")
            and key.endswith("_edge_of")
            and hole == "bore"
            and values.get(f"{key.removesuffix('_edge_of')}_at_end") in ends
        ),
        None,
    )


def _tailstock_tool(
    values: dict,
    out: str,
    token: str,
    through: float | None,
    parameters: dict | None = None,
) -> tuple[float, float, float | None] | None:
    """The tailstock tool of the ``token`` operation, from the plan's numbers:
    its diameter (mm), how deep its end stands from the faced out end (mm;
    a pointed tool's apex, a square-ended one's true end) and its point's
    included angle (None: square ended). ``through`` is how deep a through
    hole's drilled full diameter runs (the hidden edges drawn). None: no
    size on record (the centre drill), drawn schematic."""
    if token == "drill":
        # The drill makes the hole: its diameter is the hole's. A through
        # hole is drilled full diameter as deep as its hidden edges run, a
        # blind tap drill to its full-diameter depth; the point runs past.
        if "bore_dia_mm" in values:
            dia, shoulder = values["bore_dia_mm"], through
        elif values.get("tap_kind") == "thru":
            dia, shoulder = values["tap_drill_dia_mm"], through
        else:
            dia, shoulder = values["tap_drill_dia_mm"], values["tap_drill_depth_mm"]
        point = _point(dia)
        return dia, shoulder + point, _DRILL_POINT_DEG
    if token == "step-drill":
        # A second, larger drill (process.step_drill_dia_in) to its full
        # diameter at process.step_drill_depth_in from the faced end (the
        # plan's quill reading), its point running on past.
        dia = _param(parameters, "step_drill_dia_in") * 25.4
        shoulder = _param(parameters, "step_drill_depth_in") * 25.4
        point = _point(dia)
        return dia, shoulder + point, _DRILL_POINT_DEG
    if token == "hole-chamfer":
        # A 90° chamfer mill (process.hole_chamfer_dia_in) breaking the
        # bore's edge by its chamfer's leg, on the pocket floor when the
        # part has a pocket, else at the faced end: its apex the bore's
        # radius plus the leg past the edge.
        dia = _param(parameters, "hole_chamfer_dia_in") * 25.4
        name = _bore_chamfer(values, out)
        floor = (
            values["pocket_depth_mm"] if values[f"{name}_at_end"] == "pocket" else 0.0
        )
        leg = values[f"{name}_leg_mm"]
        return dia, floor + values["bore_dia_mm"] / 2 + leg, 90.0
    if token == "ream":
        # The reamer makes the bore's printed size, through as the drill ran.
        return values["bore_dia_mm"], through, None
    if token == "pocket":
        # Plunged at the pocket's own diameter to its floor (the plunge's
        # when it is plunged under size, as _setup binds it).
        return values["pocket_dia_mm"], values["pocket_depth_mm"], None
    if token == "tap":
        # The tap at its thread's basic major diameter; its point where the
        # plan stops it: a through tap's pencil mark (tap_mark_in, from its
        # point) at the face, else through as the drill ran; a blind tap at
        # its bound reach (full thread plus the plan's tap_lead_in), else at
        # full thread.
        dia = values["tap_major_mm"]
        if values.get("tap_kind") == "thru":
            return dia, values.get("tap_mark_mm", through), None
        if "tap_reach_in" in values:
            return dia, values["tap_reach_in"] * 25.4, None
        return dia, values["tap_thread_depth_mm"], None
    if token == "countersink":
        # The countersink's cone to scale: its diameter at the hole's mouth
        # the plan's csk_dia_in, else the printed max, and its included
        # angle; the apex that far in from the mouth (the recess floor in a
        # recess). The cutter's body is the plan's csk_body_dia_in (the
        # tool's own size, its cone standing out of the mouth), else drawn
        # at the mouth's diameter.
        name = _countersinks(values, out)[0]
        dia = values.get("csk_dia_mm", values[f"{name}_dia_max_mm"])
        angle = values[f"{name}_angle_deg"]
        mouth = 0.0
        if out == "far" and "recess" in values[f"{name}_ends"]:
            mouth = values["recess_depth_mm"]
        apex = mouth + dia / 2 / math.tan(math.radians(angle / 2))
        return values.get("csk_body_dia_mm", dia), apex, angle
    return None


_CENTRE_KEYS = ("centre_drill_body_in", "centre_drill_pilot_in", "centre_spot_dia_in")


def _centre_drill(
    groups: Groups, page: _Page, x_tail: float, parameters: dict
) -> tuple[tuple[float, float], float, float]:
    """The combined centre drill to scale from the plan: its body
    (process.centre_drill_body_in) broken off out past the face, its 60°
    cone in the faced end to the spot's diameter (centre_spot_dia_in), its
    pilot (centre_drill_pilot_in, centre_drill_pilot_len_in long, else one
    pilot diameter) and 118° point beyond. Returns where a callout lands,
    and how far right and down the drill and its arrow reach."""
    s = page.scale
    body, pilot, spot = (_param(parameters, key) * 25.4 / 2 for key in _CENTRE_KEYS)
    length = (
        _param(parameters, "centre_drill_pilot_len_in") * 25.4
        if "centre_drill_pilot_len_in" in parameters
        else 2 * pilot
    )
    if not pilot < spot <= body:
        raise CadError(
            "turned-bush: centre_spot_dia_in lies between the centre drill's"
            " pilot and body"
        )
    slope = math.tan(math.radians(30))
    # Stations measured in from the faced out end, toward the chuck.
    cone = page.x_out - (spot - pilot) / slope * s
    shoulder = cone + (body - pilot) / slope * s
    tip_x = cone - length * s
    point = tip_x - pilot / math.tan(math.radians(59)) * s
    end = max(x_tail + _STICK, shoulder + 20)
    top = [
        (point, _AXIS),
        (tip_x, _AXIS - pilot * s),
        (cone, _AXIS - pilot * s),
        (shoulder, _AXIS - body * s),
        (end, _AXIS - body * s),
    ]
    bottom = [(x, 2 * _AXIS - y) for x, y in reversed(top[1:])]
    d = (
        "M"
        + "L".join(f"{x:.2f} {y:.2f}" for x, y in top)
        + _break(end, _AXIS - body * s, _AXIS + body * s)
        + "".join(f"L{x:.2f} {y:.2f}" for x, y in bottom[1:])
        + "Z"
    )
    groups["cutter"].append(_el("path", d=d))
    y = _AXIS + body * s + 10
    groups["arrow"].append(_line(end - 10, y, end - 40, y))
    return ((shoulder + end) / 2, _AXIS - body * s), end + 5, y


def _tailstock(
    groups: Groups,
    page: _Page,
    x_tail: float,
    tool: tuple[float, float, float | None] | None,
) -> tuple[tuple[float, float], float, float]:
    """The tailstock tool on the axis at the end of its cut: its diameter to
    the picture's scale, its end ``tool[1]`` mm in from the faced out end,
    drawn out past the arriving end and broken off (its stick-out from the
    chuck or wrench is not on record, nor are they drawn). Returns where a
    callout lands on it (on its full-width body, past a wide cone), and how
    far right and down the tool and its arrow reach."""
    if tool is None:
        # No size on record (the centre drill): a schematic point at the face.
        x = x_tail + 14
        groups["cutter"].append(
            _el(
                "path",
                d=f"M{x:.2f} {_AXIS:.2f}L{x + 8:.2f} {_AXIS - 5:.2f}H{x + 46:.2f}"
                f"V{_AXIS + 5:.2f}H{x + 8:.2f}Z",
            )
        )
        groups["arrow"].append(_line(x + 60, _AXIS + 14, x + 30, _AXIS + 14))
        return (x + 26, _AXIS - 5), x + 60, _AXIS + 14
    dia, end, point_deg = tool
    width = dia * page.scale
    reach = x_tail - page.x_out + _STICK
    # Where the tool is full width: past its cone, if any.
    shoulder = page.x_out - end * page.scale
    if point_deg is not None:
        # A wide cone (a chamfer mill, a countersink's body) drawn whole
        # before its break line.
        cone = dia / 2 / math.tan(math.radians(point_deg / 2)) * page.scale
        shoulder += cone
        reach = max(reach, cone - end * page.scale + 20)
    # Drawn upright about the faced end's centre, then turned to lie along
    # the axis with its end toward the chuck.
    element = _tool(
        page.x_out,
        width,
        _AXIS + end * page.scale,
        _AXIS - reach,
        point_deg,
        broken=True,
    )
    element[1]["transform"] = f"rotate(90 {page.x_out:.2f} {_AXIS:.2f})"
    groups["cutter"].append(element)
    # Fed in toward the chuck, arrowed under its full-width body.
    x = max(x_tail + _STICK / 2, (shoulder + page.x_out + reach) / 2)
    y = _AXIS + width / 2 + 10
    groups["arrow"].append(_line(x + 20, y, x - 10, y))
    return (x, _AXIS - width / 2), max(page.x_out + reach + 6, x + 20), y


_HOLES = ("bore", "pocket", "tap", "recess")


def _layout(values: dict, parameters: dict, root: ElementTree.Element) -> Layout:
    hold = root.attrib.pop("data-hold", None)
    out = root.attrib.pop("data-out", "datum")
    work = set(root.attrib.pop("data-work", "").split())
    holes = set(root.attrib.pop("data-holes", "").split())
    done = set(root.attrib.pop("data-done", "").split())
    tap_hold = root.attrib.pop("data-tap", "tailstock")
    chuck = root.attrib.pop("data-chuck", "4-jaw" if hold == "block" else "3-jaw")
    grip = root.attrib.pop("data-grip", "outer")
    member = root.attrib.pop("data-member", None)
    turn = root.attrib.pop("data-turn", None)
    chamfer_names = root.attrib.pop("data-chamfers", None)
    seat = root.attrib.pop("data-seat", None)
    z0 = root.attrib.pop("data-z0", None)
    datum_label = root.attrib.pop("data-datum", None)
    outer = "outer"
    if member is not None:
        # A member drawn on its own bar: its outer and its own stock.
        by_name = {k.lower(): v for k, v in values.get("member_outers", {}).items()}
        if member.lower() not in by_name:
            raise CadError(f"turned-bush: data-member {member!r} is not a member")
        outer = by_name[member.lower()]
    if grip == "outer":
        grip = outer
    if hold not in _HOLDS:
        raise CadError(
            f"turned-bush: data-hold must be one of {', '.join(_HOLDS)}, not {hold!r}"
        )
    if out not in _OUTS:
        raise CadError("turned-bush: data-out must be datum or far")
    if work - set(_WORK):
        raise CadError(
            f"turned-bush: unknown data-work {', '.join(sorted(work - set(_WORK)))}"
        )
    if holes - set(_HOLES):
        raise CadError(
            f"turned-bush: unknown data-holes {', '.join(sorted(holes - set(_HOLES)))}"
        )
    if done - set(_DONE) or done & work or (done and hold not in ("bar", "block")):
        raise CadError(
            f"turned-bush: data-done names what is made before, from"
            f" {', '.join(_DONE)}, none in data-work, on a bar or block hold"
        )
    others = set(_TAILSTOCK) - {"tap"}
    if tap_hold not in ("tailstock", "wrench") or (
        tap_hold == "wrench" and ("tap" not in work or work & others)
    ):
        raise CadError(
            "turned-bush: data-tap is tailstock or wrench, the latter with tap"
            " the only tailstock work in data-work"
        )
    if chuck not in _CHUCKS:
        raise CadError("turned-bush: data-chuck must be 3-jaw or 4-jaw")
    if hold == "block" and chuck != "4-jaw":
        raise CadError("turned-bush: a squared blank is held in the 4-jaw")
    # What this picture cuts and what was cut before must both exist on the
    # part and open on an end this hold can reach.
    made = work | done
    if "ream" in made and "bore_dia_mm" not in values:
        raise CadError("turned-bush: ream needs the part's bore")
    if "drill" in made and not ("bore_dia_mm" in values or "tap_thread" in values):
        raise CadError("turned-bush: drill needs the part's bore or tap")
    if "pocket" in made and "pocket_dia_mm" not in values:
        raise CadError("turned-bush: pocket needs the part's pocket")
    for token, keys in (
        ("step-drill", ("step_drill_dia_in", "step_drill_depth_in")),
        ("hole-chamfer", ("hole_chamfer_dia_in",)),
        ("bore-holder", ("bore_tool_dia_in",)),
    ):
        missing = [key for key in keys if key not in parameters]
        if token in made and missing:
            raise CadError(f"turned-bush: {token} needs process.{missing[0]}")
    if "hole-chamfer" in made and not _bore_chamfer(values, out):
        raise CadError(
            "turned-bush: hole-chamfer needs a chamfer on the bore's edge at"
            " the out end (its pocket's floor)"
        )
    if "bore-holder" in made and "pocket_dia_mm" not in values:
        raise CadError("turned-bush: bore-holder bores the part's pocket")
    if (
        "bore-holder" in work
        and _param(parameters, "bore_tool_dia_in") * 25.4 >= values["pocket_dia_mm"]
    ):
        raise CadError("process.bore_tool_dia_in: not smaller than the pocket")
    if "hole-chamfer" in made:
        leg = values[f"{_bore_chamfer(values, out)}_leg_mm"]
        mouth = values["bore_dia_mm"] + 2 * leg
        if _param(parameters, "hole_chamfer_dia_in") * 25.4 <= mouth:
            raise CadError(
                "process.hole_chamfer_dia_in: the chamfer mill must be wider"
                " than the chamfer's mouth"
            )
    if "plunge" in work and not ("turn" in made or hold == "regrip"):
        raise CadError("turned-bush: plunge cuts a turned shoulder's root")
    if "plunge" in made and "shoulder_mm" not in values:
        raise CadError("turned-bush: plunge cuts the root of the part's shoulder")
    if "tap" in made and "tap_thread" not in values:
        raise CadError("turned-bush: tap needs the part's tap")
    # The pocket and a blind tap open on the datum end: the tailstock tool
    # reaches them only with that end out.
    blind = "tap_thread" in values and values.get("tap_kind") != "thru"
    datum_only = {"pocket", "bore-holder"} | ({"tap"} if blind else set())
    if "pocket_dia_mm" in values:
        # The step drill under the pocket is reached through it (the bore
        # chamfer's own end is checked against data-out above).
        datum_only |= {"step-drill"}
    if blind and "bore_dia_mm" not in values:
        datum_only.add("drill")
    if made & datum_only and out != "datum":
        raise CadError(
            f"turned-bush: {', '.join(sorted(made & datum_only))} opens on the"
            " datum end: it is cut with the datum end out"
        )
    if "recess" in made and "recess_dia_mm" not in values:
        raise CadError("turned-bush: recess needs the part's recess")
    if "recess" in made and out != "far":
        raise CadError("turned-bush: the recess is cut with the far end out")
    if "countersink" in made and not _countersinks(values, out):
        raise CadError("turned-bush: countersink needs a countersink at the out end")
    if "knurl" in made and not any(k.endswith("_knurl_tpi") for k in values):
        raise CadError("turned-bush: knurl needs a knurled diameter")
    if "ream" in made and values.get("bore_at_assembly"):
        raise CadError("turned-bush: the bore is reamed at assembly, not on the part")
    if hold == "mandrel" and "bore_dia_mm" not in values:
        raise CadError("turned-bush: a mandrel hold needs the part's bore")
    if turn is not None and not (
        "turn" in work | done or (hold == "regrip" and "face" in work)
    ):
        raise CadError(
            "turned-bush: data-turn needs turn in data-work or data-done, or a"
            " regrip facing before its turn"
        )
    if hold == "regrip" and "turn" in work and turn is None:
        raise CadError(
            "turned-bush: a regrip that turns names its diameters in data-turn"
        )
    for name, value, allowed in (("seat", seat, _SEATS), ("z0", z0, _Z0S)):
        if value is not None and value not in allowed:
            raise CadError(
                f"turned-bush: data-{name} must be {' or '.join(allowed)}, not {value!r}"
            )
        if value is not None and hold != "regrip":
            raise CadError(f"turned-bush: data-{name} is for a regrip")
    if z0 == "datum" and "turn" in work and out == "far":
        raise CadError("turned-bush: a regrip that turns marks Z0 on its out end")
    # Where the regrip marks Z0: its out end when it turns (the regrip_jaw_z
    # bindings' frame) or when told, else the datum end.
    # "preset" when told (data-z0="out": the DRO preset from a measured
    # length, so the face is cut to Z0, not read to a length).
    z0 = "preset" if z0 == "out" else "out" if "turn" in work else "datum"
    if datum_label is not None and (hold != "inspect" or not datum_label.strip()):
        raise CadError("turned-bush: data-datum labels the inspect picture's datum end")
    groups = _groups(root)
    _title(groups, 20, 24, _TITLES[hold])
    if hold == "inspect":
        return _inspect(groups, values, outer, datum_label or "datum end")
    if "drill" in made:
        holes.add("bore" if "bore_dia_mm" in values else "tap")
    if "ream" in made:
        holes.add("bore")
    holes |= made & {"pocket", "tap", "recess"}
    if "bore-holder" in made:
        holes.add("pocket")
    names = [seg[0] for seg in _segments(values, outer)]
    turned = set(names)
    if turn is not None:
        # data-turn names the diameters this setup turns, by feature name
        # ("outer" the drawn member's).
        turned = {outer if name == "outer" else name for name in turn.split()}
        if not turned or turned - set(names):
            raise CadError(
                f"turned-bush: data-turn {turn!r} must name turned diameters"
                f" ({', '.join(names)})"
            )
    formed = set(values.get("formed", [])) & set(names)
    if "form" in done and not ("turn" in done and formed & turned):
        raise CadError(
            "turned-bush: form in data-done needs a formed diameter, turned"
            " (turn in data-done, data-turn naming it)"
        )
    if hold == "regrip" and grip in formed:
        raise CadError(
            "turned-bush: a regrip grips a straight diameter, not a formed one"
        )
    chamfers = sorted(
        key.removesuffix("_leg_mm")
        for key in values
        if key.startswith("chamfer_") and key.endswith("_leg_mm")
    )
    if chamfer_names is not None:
        # data-chamfers names the chamfers this setup cuts, by feature name.
        named = chamfer_names.split()
        if not named or set(named) - set(chamfers):
            raise CadError(
                f"turned-bush: data-chamfers {chamfer_names!r} must name chamfers"
                f" ({', '.join(chamfers)})"
            )
        chamfers = sorted(named)
    return _setup(
        groups,
        values,
        parameters,
        hold,
        out,
        work,
        holes,
        chuck,
        grip,
        outer,
        turned,
        chamfers,
        seat or "chuck",
        z0,
        done,
        tap_hold,
    )


def _setup(
    groups: Groups,
    values: dict,
    parameters: dict,
    hold: str,
    out: str,
    work: set,
    holes: set,
    chuck: str,
    grip: str,
    outer: str,
    turned: set,
    chamfers: list,
    seat: str,
    z0_at: str,
    done: set,
    tap_hold: str,
) -> Layout:
    length = _cad(values, "length_mm")
    segments = _segments(values, outer)
    # A diameter formed to a concave arc stands at its blank (the seat Ø),
    # straight, until formed: on the bar or blank until ``form`` is done, in
    # a regrip while it is turned there. Formed, its arc flares from the
    # waist out to both ends: ``size`` reads it for the layout.
    forms = _forms(values)
    if hold in ("bar", "block"):
        blank = set(forms) if "form" not in done else set()
    else:
        blank = set(forms) & turned if "turn" in work else set()
    segments = [
        (*seg[:3], values[f"{seg[0]}_seat_dia_mm"] / 2) if seg[0] in blank else seg
        for seg in segments
    ]
    forms = {name: arc for name, arc in forms.items() if name not in blank}

    def size(seg: tuple, station: float | None = None) -> float:
        """A diameter's radius as drawn at ``station``, else its outermost
        (a formed one's arc at its ends)."""
        if seg[0] not in forms:
            return seg[3]
        if station is None:
            return max(_arc_radius(forms[seg[0]], z) for z in seg[1:3])
        return _arc_radius(forms[seg[0]], station)

    if (
        "pocket_plunge_dia_in" in parameters
        and "pocket_dia_mm" in values
        and not {"bore-holder"} & (work | done)
    ):
        # Plunged under size (process.pocket_plunge_dia_in, to
        # pocket_plunge_depth_in or the pocket's floor) and not yet bored
        # out: the pocket stands at the plunge's size.
        values = values | {
            "pocket_dia_mm": _param(parameters, "pocket_plunge_dia_in") * 25.4,
            "pocket_depth_mm": _param(parameters, "pocket_plunge_depth_in") * 25.4
            if "pocket_plunge_depth_in" in parameters
            else values["pocket_depth_mm"],
        }
    stock_key = values.get(f"{outer}_stock_key", "stock_dia_in")
    largest = max(size(seg) for seg in segments)
    count = 1
    if hold == "bar" and "parts_per_pull" in parameters:
        count = int(_param(parameters, "parts_per_pull"))
    pitch = float(values.get("pitch_mm", length))
    if hold == "bar":
        stock = _param(parameters, stock_key) * 12.7
    elif hold in ("block", "mandrel"):
        stock = _param(parameters, "blank_side_in") * 12.7
    elif "turn" in work and any(
        size(seg) >= largest - 1e-6 for seg in segments if seg[0] in turned
    ):
        # A regrip turning the largest diameter turns it from the bar.
        stock = _param(parameters, stock_key) * 12.7
    else:
        stock = largest
    if hold == "regrip" and "turn" not in work and turned != {s[0] for s in segments}:
        # A regrip facing before it turns: the diameters data-turn names (its
        # turn still to come) stand as they arrived, at the largest finished
        # diameter where the earlier passes ran over them, else as bought.
        left = max(size(seg) for seg in segments if seg[0] not in turned)
        segments = [
            seg
            if seg[0] not in turned
            else (*seg[:3], left if size(seg) < left else stock)
            for seg in segments
        ]
    elif (
        "turn" in work | done
        and hold != "regrip"
        and turned != {s[0] for s in segments}
    ):
        # On the bar or blank a diameter another (later) setup turns stands
        # at the smallest this setup's passes over it leave, the largest
        # diameter turned here, or as arrived when larger than that. In a
        # regrip the others are finished already and drawn so.
        left = max(size(seg) for seg in segments if seg[0] in turned)
        segments = [
            seg if seg[0] in turned else (*seg[:3], left if size(seg) < left else stock)
            for seg in segments
        ]
    if hold in ("bar", "block") and "turn" not in work | done:
        # Not turned yet: the part stands at the bar's (or blank's) size.
        segments = [(*seg[:3], stock) for seg in segments]
    # A formed diameter still standing at its waist is drawn formed; one
    # left as it arrived (bar or an earlier pass's size) straight.
    waists = {seg[0] for seg in segments if seg[3] == values[f"{seg[0]}_dia_mm"] / 2}
    forms = {name: arc for name, arc in forms.items() if name in waists}
    # The part as drawn: the datum line and leaders reach its largest size.
    largest = max(size(seg) for seg in segments)
    face = 0.0
    if "face" in work and hold == "regrip":
        # The regrip faces off what the parting left on the parted end.
        face = _cad(values, "regrip_allowance_mm")
    elif "face" in work and hold != "mandrel":
        face = _param(parameters, "face_allowance_in") * 25.4
    kerf = _param(parameters, "part_kerf_in") * 25.4 if "part" in work else 0.0
    # A through hole drilled in a setup that parts the bar runs past the
    # parting line through the kerf, in every picture of the setup: the
    # kerf is kept on the page then even when this picture does not part.
    through_hole = ("bore" in holes and "bore_dia_mm" in values) or (
        "tap" in holes and values.get("tap_kind") == "thru"
    )
    parted = 0.0
    if hold in ("bar", "block") and "part_kerf_in" in parameters and through_hole:
        parted = _param(parameters, "part_kerf_in") * 25.4
    # The parting line: past the part's chuck-side end by what a regrip
    # will face off, as a station from the datum end.
    regrip = float(values.get("regrip_allowance_mm", 0.0))
    beyond = length + regrip if out == "datum" else -regrip
    held = 10.0  # mm of bar or blank drawn in the jaws
    if hold == "regrip":
        named = {seg[0]: seg for seg in segments}
        if grip not in named:
            raise CadError(f"turned-bush: data-grip {grip!r} is not a turned diameter")
        reach = length + face
    elif hold == "mandrel":
        reach = length + 16.0
    else:
        clear = 0.0
        if hold == "bar" and "jaw_clearance_in" in parameters:
            clear = _param(parameters, "jaw_clearance_in") * 25.4
        # The out end (faced when this picture faces it) from the jaws'
        # fronts, the facing allowance standing past it while it faces.
        out_at = (count - 1) * pitch + length + regrip + max(kerf, parted) + clear
        ahead = face
        if hold == "bar" and "stickout_mm" in values:
            # The bar out of the jaws as the plan pulls it (cad.stickout_mm,
            # to the arriving end), less the facing allowance once faced:
            # every picture of the setup stands it the same, at one scale
            # (the arriving end's reach, faced or not).
            ahead = values["face_allowance_mm"]
            out_at = max(out_at, values["stickout_mm"] - ahead)
        if (
            "tap_drill_thru_depth_mm" in values
            and values.get("tap_kind") == "thru"
            and "stickout_mm" not in values
        ):
            # A through tap drilled on past the part, no stickout on record
            # (a pulled bar's the adapter keeps clear of the point): the bar
            # or blank stands out past the drill's point.
            point = _point(values["tap_drill_dia_mm"])
            out_at = max(out_at, values["tap_drill_thru_depth_mm"] + point + 1.0)
        reach = held + out_at + ahead
    scale = min(14.0, 420.0 / reach, 150.0 / (2 * stock))
    if hold == "regrip":
        page = _Page(_LEFT + 20 + length * scale, scale, length, out)
    elif hold == "mandrel":
        page = _Page(_LEFT + 8 * scale + 30 + length * scale, scale, length, out)
    else:
        x_jaw = _LEFT + held * scale
        page = _Page(x_jaw + out_at * scale, scale, length, out)
    # The chuck's side of the part: the jaws' fronts on the bar or blank,
    # the mandrel's washer up to the part's chuck end (the regrip's jaws,
    # set later).
    jaw_end = x_jaw if hold in ("bar", "block") else page.x_out - length * scale
    x_tail = page.x_out + face * scale
    # The centre line runs out past every tailstock tool drawn, and the
    # callouts below start under the lowest (both set below).
    right, lowest = x_tail + 110, 0.0
    above: list[tuple[float, float, list[str]]] = []
    below: list[tuple[float, float, list[str]]] = []
    # The bar's radius through the kerf: turned down with the part's
    # chuck-end diameter when a body is turned on past the parting line.
    r_kerf = stock
    if hold in ("bar", "block"):
        end = page.x(beyond, (count - 1) * pitch) - kerf * scale
        y, low = page.up(stock), 2 * _AXIS - page.up(stock)
        back = 10.0
        # A body turned on past the parting line (to cad.run_end_z_mm, a
        # pull of one): the bar beyond stands at the chuck-end diameter
        # back to there.
        x_run, r_end = end, stock
        if (
            hold == "bar"
            and count == 1
            and "run_end_z_mm" in values
            and "turn" in work | done
        ):
            end_station = length if out == "datum" else 0.0
            r_end = next(
                size(seg, end_station)
                for seg in segments
                if seg[1] <= end_station <= seg[2] + 1e-6
            )
            x_run = min(end, page.x_out + values["run_end_z_mm"] * scale)
            if (
                "turn" in done
                and page.x_out + values["run_end_z_mm"] * scale <= end + 1e-6
            ):
                # Turned back through the whole kerf earlier: the blade parts
                # the turned Ø (turned here, the kerf's hatch is the bar's).
                r_kerf = r_end
        y_end, low_end = page.up(r_end), 2 * _AXIS - page.up(r_end)
        groups["part-rest"].append(
            _el(
                "path",
                d=f"M{back:.2f} {y:.2f}H{x_run:.2f}V{y_end:.2f}H{end:.2f}"
                f"V{low_end:.2f}H{x_run:.2f}V{low:.2f}H{back:.2f}"
                f"{_break(back, low, y)}Z",
            )
        )
        if "turn" in work and x_run < end and r_end < stock - 1e-6:
            groups["part-removed"] += [
                _rect(x_run, y, end - x_run, y_end - y),
                _rect(x_run, low_end, end - x_run, low - low_end),
            ]
        if "turn" not in done:
            # Turned earlier: the part stands as turned, not in the bar.
            groups["part-arriving"].append(_rect(back, y, x_tail - back, low - y))
        _chuck(groups, page, _LEFT, x_jaw, stock, 0.0)
        bar = (
            f"bar Ø{{{{process.{stock_key}:.4dot}}}}"
            if hold == "bar"
            else "squared blank"
        )
        above.append((_LEFT + 4, y - _JAW, [f"{chuck} chuck,", f"jaws on {bar}"]))
    elif hold == "regrip":
        _, z0, z1, radius = named[grip]
        if "regrip_grip_mm" in values:
            # The jaws take only the stated length from the chuck-side end.
            held_mm = _cad(values, "regrip_grip_mm")
            if out == "datum":
                z0 = max(z0, z1 - held_mm)
            else:
                z1 = min(z1, z0 + held_mm)
        # A regrip turns or knurls only what stands out of its jaws.
        for name, a0, a1, _ in segments:
            inside = a0 < z1 - 1e-6 and a1 > z0 + 1e-6
            if inside and "turn" in work and name in turned:
                raise CadError(f"turned-bush: the regrip turns {name} in its jaws")
            if inside and "knurl" in work and f"{name}_knurl_tpi" in values:
                raise CadError(f"turned-bush: the regrip knurls {name} in its jaws")
        # The root stands out of the jaws toward the tailstock (the jaws may
        # reach the shoulder face).
        shoulder = values.get("shoulder_mm", 0.0)
        if "plunge" in work and (
            shoulder < z1 - 1e-6 if out == "far" else shoulder > z0 + 1e-6
        ):
            raise CadError("turned-bush: the regrip plunges a shoulder in its jaws")
        behind = 0.0
        if seat == "none":
            # Nothing behind the part: the grip must reach its chuck-side end,
            # or what stands behind it must be smaller, inside the jaws' bore
            # (the body is then drawn clear of the part's end).
            end = z0 if out == "far" else length - z1
            back_segments = [
                seg
                for seg in segments
                if (seg[2] <= z0 + 1e-6 if out == "far" else seg[1] >= z1 - 1e-6)
            ]
            if end > 1e-6 and any(size(seg) >= radius - 1e-6 for seg in back_segments):
                raise CadError(
                    "turned-bush: data-seat none needs the grip at the part's"
                    " chuck-side end, or only smaller diameters behind it"
                )
            behind = end * page.scale
        x0, x1 = page.span(z0, z1)
        jaw_end = x1
        back = _GAP + behind if seat == "none" else 0.0
        _chuck(groups, page, x0 + 2, x1 - 2, radius, _SHIM, back)
        lines = [f"{chuck} chuck, jaws", "on a shim wrap"]
        if seat == "none":
            lines.append("nothing behind the part")
        above.append((x1 - 6, page.up(radius) - _SHIM - _JAW, lines))
    else:
        bolt = values["bore_dia_mm"] / 2
        a, b = page.span(0.0, length)
        groups["part-rest"].append(
            _rect(10, page.up(bolt), b + 40 - 10, page.size(bolt))
        )
        _chuck(groups, page, _LEFT, _LEFT + 8 * scale, bolt, 0.0)
        nut = page.size(bolt) + 16
        groups["part-rest"] += [
            _rect(a - 6, _AXIS - nut / 2 - 6, 6, nut + 12),
            _rect(b, _AXIS - nut / 2 - 6, 6, nut + 12),
            _rect(b + 6, _AXIS - nut / 2, 14, nut),
        ]
        groups["part-arriving"].append(
            _rect(a, page.up(stock), b - a, page.size(stock))
        )
        above.append((b + 13, _AXIS - nut / 2 - 6, ["washer and nut", "each face"]))
        above.append(
            (
                _LEFT + 4,
                page.up(bolt) - _JAW,
                ["bolt through the bore,", f"in the {chuck} chuck"],
            )
        )
    run = None
    for index in range(count):
        shift = index * pitch
        groups["part-kept"].append(_profile(page, segments, shift, forms))
        if "turn" in work:
            for name, z0, z1, radius in segments:
                # In a regrip only the named diameters are cut here.
                cut = name in turned or hold != "regrip"
                if cut and radius < stock - 1e-6:
                    a, b = page.span(z0, z1, shift)
                    groups["part-removed"] += [
                        _rect(a, page.up(stock), b - a, (stock - radius) * scale),
                        _rect(a, page.up(-radius), b - a, (stock - radius) * scale),
                    ]
        if kerf:
            a = page.x(beyond, shift)
            groups["part-removed"].append(
                _rect(
                    a - kerf * scale, page.up(r_kerf), kerf * scale, page.size(r_kerf)
                )
            )
        elif hold in ("bar", "block") and index < count - 1:
            # Not parted yet: the bar runs on solid through the parting line
            # to the next part, turned with the part's chuck-end diameter
            # once turned.
            end_station = length if out == "datum" else 0.0
            radius = stock
            if "turn" in work | done:
                radius = next(
                    size(seg, end_station)
                    for seg in segments
                    if seg[1] <= end_station <= seg[2] + 1e-6
                )
            a, b = sorted(
                (page.x(beyond, shift), page.x(length - end_station, shift + pitch))
            )
            groups["part-rest"].append(
                _rect(a, page.up(radius), b - a, page.size(radius))
            )
            if "turn" in work and radius < stock - 1e-6:
                groups["part-removed"] += [
                    _rect(a, page.up(stock), b - a, (stock - radius) * scale),
                    _rect(a, page.up(-radius), b - a, (stock - radius) * scale),
                ]
        if regrip and hold in ("bar", "block"):
            # Left on the parted end for the regrip to face off.
            end_station = length if out == "datum" else 0.0
            radius = next(
                size(seg, end_station)
                for seg in segments
                if seg[1] <= end_station <= seg[2] + 1e-6
            )
            a, b = sorted((page.x(beyond, shift), page.x(end_station, shift)))
            groups["part-kept"].append(
                _rect(a, page.up(radius), b - a, page.size(radius))
            )
        _holes(groups, values, page, shift, holes)
        if "step-drill" in work | done:
            # The step drill's hole, hidden, to its full-diameter depth.
            dia = _param(parameters, "step_drill_dia_in") * 25.4
            deep = _param(parameters, "step_drill_depth_in") * 25.4
            a, b = page.span(
                *((0.0, deep) if out == "datum" else (length - deep, length)), shift
            )
            groups["hidden"].append(
                _rect(a, page.up(dia / 2), b - a, page.size(dia / 2))
            )
        through = (
            "bore"
            if "bore" in holes and "bore_dia_mm" in values
            else "tap"
            if "tap" in holes and values.get("tap_kind") == "thru"
            else None
        )
        if not through:
            continue
        x_end = page.x(
            values[f"{through}_z1_mm" if out == "datum" else f"{through}_z0_mm"],
            shift,
        )
        # Where the drilled hole's hidden edges end: a through tap's at the
        # recess floor when the far end is dished already (as _holes draws).
        x_hole = x_end
        dished = "recess" in holes and "recess_z0_mm" in values
        # On the bar or blank (a pull of one, as the adapter refuses
        # otherwise) a through tap's hole drilled on past the part.
        deep = (
            through == "tap"
            and "tap_drill_thru_depth_mm" in values
            and hold in ("bar", "block")
        )
        if deep and out == "datum" and dished:
            raise CadError(
                "turned-bush: process.tap_drill_depth_mm on a part dished at its"
                " far end before it is drilled"
            )
        if through == "tap" and out == "datum" and dished:
            x_hole = page.x(values["recess_z0_mm"], shift)
        elif parted or deep:
            # A through hole is drilled past the parting line of a part
            # parted off this setup, in every picture of it: from the hole's
            # chuck-side end it runs on through any regrip allowance and the
            # kerf, or to the plan's process.tap_drill_depth_mm from the faced
            # end (a through tap's room for its point) when given.
            radius = (
                values[f"{'bore' if through == 'bore' else 'tap_drill'}_dia_mm"] / 2
            )
            x_hole = page.x(beyond, shift) - parted * scale
            if deep:
                x_hole = page.x_out - values["tap_drill_thru_depth_mm"] * scale
            if x_hole < x_end - 1e-6:
                groups["hidden"].append(
                    _rect(x_hole, page.up(radius), x_end - x_hole, page.size(radius))
                )
            else:
                x_hole = x_end
        # How deep from the faced end the through hole runs: through every
        # part out of the jaws.
        run = (page.x_out - x_hole) / scale
    top_y = page.up(stock)
    if face:
        radius = stock
        if hold == "regrip":
            end_station = 0.0 if out == "datum" else length
            radius = next(
                size(seg, end_station)
                for seg in segments
                if seg[1] <= end_station <= seg[2] + 1e-6
            )
            groups["part-arriving"].append(
                _rect(page.x_out, page.up(radius), face * scale, page.size(radius))
            )
        groups["part-removed"].append(
            _rect(page.x_out, page.up(radius), face * scale, page.size(radius))
        )
    faced = "face" in work | done
    if not (hold in ("bar", "block") and (out == "far" or not faced)):
        datum_x = page.x(0.0)
        if hold == "regrip" and z0_at in ("out", "preset"):
            # A regrip that turns, or one set by data-z0="out", sets its DRO
            # Z0 on the faced out end (the regrip_jaw_z bindings' frame), not
            # the end in the jaws.
            datum_x = page.x_out
        low = 2 * _AXIS - page.up(largest)
        groups["datum"].append(_line(datum_x, page.up(largest) - 10, datum_x, low + 10))
        # What stands on the operator's side at the label's height, as runs
        # along the axis: the jaws (to their fronts), the parting blade to
        # its feed arrow (6 past its tailstock-side face, on the parting
        # line), the plunge tool on the shoulder to its arrow (+26), each
        # knurl's wheel and holder, and the turning tool at the out end to
        # its feed arrow (up at +28 when facing, else along to +50).
        runs = []
        if hold != "mandrel":
            runs.append((-math.inf, jaw_end + 4))
        if "part" in work:
            runs.append((-math.inf, page.x(beyond) + 14))
        if "plunge" in work:
            plunge_x = page.x(values["shoulder_mm"])
            runs.append((plunge_x - 2, plunge_x + 32))
        if "knurl" in work:
            for name, z0, z1, radius in segments:
                if f"{name}_knurl_tpi" in values:
                    # The wheel and holder, and the feed arrow beside them
                    # (as _knurl_wheel draws it: chuck side when the turning
                    # tool stands on the other) when a smaller diameter
                    # lifts it (36 under the wheel) to the label's height.
                    x_k = sum(page.span(z0, z1)) / 2
                    runs.append((x_k - 13, x_k + 13))
                    y_arrow = 2 * _AXIS - page.up(radius) + 36
                    if not low + 5 < y_arrow < low + 29:
                        continue
                    if x_k + 48 < (page.x_out if work & _TURNING else math.inf):
                        runs.append((x_k + 13, x_k + 50))
                    else:
                        runs.append((x_k - 50, x_k - 13))
        tool = 30 if "face" in work else 50 if work & {"turn", "chamfer"} else 0
        if tool:
            runs.append((page.x_out - 2, page.x_out + tool + 6))
        wide = 3 * CHAR
        if not any(lo < datum_x - 4 and hi > datum_x - 4 - wide for lo, hi in runs):
            _datum_label(groups, datum_x - 4, low + 24, "Z0", "end")
        else:
            # Something under its place before the line: on the tailstock
            # side, past each run it would sit on in turn.
            x = datum_x + 6
            for lo, hi in sorted(runs):
                if x + wide > lo and x < hi:
                    x = hi
            _datum_label(groups, x, low + 24, "Z0", "start")
    if "turn" in work:
        for name, z0, z1, radius in segments:
            if (
                name not in turned
                or values.get(f"{name}_stock")
                or radius >= stock - 1e-6
            ):
                continue
            a, b = page.span(z0, z1)
            lines = _size(values, name)
            if name in blank:
                # Turned to its blank; the form tool cuts the arc later.
                seat = _band(f"{name}_seat_dia", _places(values, f"{name}_seat_dia"))
                lines = [f"Ø{seat} blank"]
            if f"{name}_knurl_tpi" in values:
                # Turned to its knurl blank; the knurl raises it into its band.
                lines = [f"Ø{{{{cad.{name}_knurl_blank_in:.3dot}}}} blank"]
                if "knurl" in work:
                    band = _band(f"{name}_dia", _places(values, f"{name}_dia"))
                    lines = [
                        f"Ø{{{{cad.{name}_knurl_blank_in:.3dot}}}},",
                        "knurl to",
                        f"Ø{band}",
                    ]
            above.append(
                ((a + b) / 2, page.up(radius), [f"turn {lines[0]}", *lines[1:]])
            )
    if "knurl" in work:
        for name, z0, z1, radius in segments:
            # A knurled diameter turned here carries its knurl in its turn
            # label; any other knurled diameter gets its own.
            if f"{name}_knurl_tpi" in values and not (
                "turn" in work and name in turned
            ):
                a, b = page.span(z0, z1)
                lines = [*_knurl_lines(name), *_size(values, name)[:1]]
                above.append(((a + b) / 2, page.up(radius), lines))
        tool_x = page.x_out if work & _TURNING else math.inf
        chuck_x = jaw_end
        if "part" in work:
            # The blade's tailstock-side face is on the parting line, its
            # feed arrow 6 past, the arrowhead's half-width beyond.
            chuck_x = max(chuck_x, page.x(beyond) + 12)
        _knurl_wheel(groups, below, values, page, segments, tool_x, chuck_x)
    if "recess" in work:
        _recess_tool(groups, below, values, page, x_tail)
    text = []
    if "face" in work:
        if hold == "regrip" and z0_at == "preset":
            text = ["face to Z0"]
        elif hold == "regrip":
            text = ["face to", _length_text(values, largest)]
        elif out == "datum":
            text = ["face the end", "to Z0"]
        else:
            text = ["face the end", "square"]
        text.append("cross-slide in")
    if "turn" in work or "face" in work or "chamfer" in work:
        y = 2 * _AXIS - top_y + 6
        # A symbol, not to scale: its callout says so, with the facing
        # cut's text (the arrow up is the cross-slide fed in).
        # On two lines, to keep the callout row narrow.
        head = ["turning tool", "(schematic)" + (":" if text else "")]
        below.append((page.x_out + 9, y + 36, [*head, *text]))
        groups["cutter"].append(
            _el("path", d=f"M{page.x_out:.2f} {y:.2f}l18 5v44h-18z")
        )
        # Its feed arrowed: in across the face when facing, else toward the
        # chuck.
        x = page.x_out
        if "face" in work:
            groups["arrow"].append(_line(x + 28, y + 40, x + 28, y + 8))
        else:
            groups["arrow"].append(_line(x + 50, y + 22, x + 26, y + 22))
    if "part" in work:
        # The blade at its own width (process.blade_width_in, else the
        # kerf), its tailstock-side face on the parting line, plunged in.
        blade = (
            _param(parameters, "blade_width_in") * 25.4
            if "blade_width_in" in parameters
            else kerf
        )
        if blade > kerf + 1e-9:
            raise CadError("process.blade_width_in: wider than part_kerf_in")
        a = page.x(beyond) - blade * scale
        y = 2 * _AXIS - top_y + 4
        groups["cutter"].append(_rect(a, y, blade * scale, 46))
        groups["arrow"].append(
            _line(a + blade * scale + 6, y + 40, a + blade * scale + 6, y + 8)
        )
        below.append(
            (
                a + blade * scale / 2,
                2 * _AXIS - top_y + 50,
                ["parting blade:", "part off"],
            )
        )
    if "bore-holder" in work:
        # The end mill in the boring holder from the cross-slide, against
        # the pocket's wall (the operator's side) to its floor, parallel to
        # the axis, broken off out past the face; fed toward the chuck.
        tool_d = _param(parameters, "bore_tool_dia_in") * 25.4
        wall = values["pocket_dia_mm"] / 2
        floor = page.x(values["pocket_depth_mm"])
        y0, y1 = 2 * _AXIS - page.up(wall - tool_d), 2 * _AXIS - page.up(wall)
        end = x_tail + _STICK
        groups["cutter"].append(
            _el(
                "path",
                d=f"M{floor:.2f} {y0:.2f}H{end:.2f}"
                + _break(end, y0, y1)
                + f"H{floor:.2f}Z",
            )
        )
        groups["arrow"].append(_line(x_tail + 40, y1 + 10, x_tail + 10, y1 + 10))
        below.append(
            (
                x_tail + 20,
                y1,
                [
                    "boring holder, cross-slide:",
                    "Ø{{process.bore_tool_dia_in:.4dot}} end mill on the wall,",
                    "to the pocket floor",
                ],
            )
        )
    if "plunge" in work:
        # The sharp-nose tool on centre, its flank on the shoulder face,
        # its nose at the root (the smaller diameter), plunged in X.
        station = values["shoulder_mm"]
        sizes = [
            size(seg, station)
            for seg in segments
            if seg[1] - 1e-6 <= station <= seg[2] + 1e-6
        ]
        root = min(sizes)
        x = page.x(station)
        # The flank stands on the larger diameter's shoulder face, the
        # body over the smaller diameter, away from it.
        larger = next(
            seg
            for seg in segments
            if seg[1] - 1e-6 <= station <= seg[2] + 1e-6
            and size(seg, station) == max(sizes)
        )
        toward = 1 if page.x((larger[1] + larger[2]) / 2) < x else -1
        if toward < 0:
            # The smaller diameter must stand toward the tailstock, where the
            # tool comes from.
            raise CadError(
                "turned-bush: plunge needs the shoulder's smaller diameter toward"
                " the tailstock"
            )
        y = 2 * _AXIS - page.up(root)
        body = 2 * _AXIS - page.up(largest) + 40
        groups["cutter"].append(
            _el(
                "path",
                d=f"M{x:.2f} {y:.2f}V{body:.2f}H{x + toward * 16:.2f}V{y + 14:.2f}Z",
            )
        )
        side = x + toward * 26
        groups["arrow"].append(_line(side, body - 4, side, y + 8))
        below.append(
            (
                x,
                body,
                [
                    "sharp-nose tool, flank on the shoulder:",
                    "plunge the root, R{{cad.shoulder_root_r_max_in:.3dot}} MAX"
                    if "shoulder_root_r_max_in" in values
                    else "plunge the root square",
                ],
            )
        )
    hole_work = [token for token in _TAILSTOCK if token in work]
    if hole_work:
        # One moment: the last tailstock operation's tool at the end of its
        # cut (the holes drawn are as it leaves them).
        if hole_work[-1] == "centre" and any(k in parameters for k in _CENTRE_KEYS):
            missing = [k for k in _CENTRE_KEYS if k not in parameters]
            if missing:
                raise CadError(f"turned-bush: centre drill needs process.{missing[0]}")
            anchor, tool_right, tool_low = _centre_drill(
                groups, page, x_tail, parameters
            )
        else:
            tool = _tailstock_tool(values, out, hole_work[-1], run, parameters)
            anchor, tool_right, tool_low = _tailstock(groups, page, x_tail, tool)
        right = max(right, tool_right + 10)
        lowest = max(lowest, tool_low + 10)
        lines = {
            "centre": "centre drill",
            # A reamed bore: the drill opens it under the reamer, which
            # makes the printed size.
            # An assembly bore: the part leaves it under size for the ream.
            "drill": "drill under the assembly ream"
            if values.get("bore_at_assembly")
            else "drill under the reamer"
            if "ream" in work or values.get("bore_process") == "ream"
            else f"drill the Ø{_bore_band(values)} hole"
            if "bore_dia_mm" in values
            else "drill through"
            if values.get("tap_kind") == "thru"
            else "drill {{cad.tap_drill_depth_min_in:.2dot}}–{{cad.tap_drill_depth_max_in:.2dot}} deep",
            "pocket": "pocket {{cad.pocket_depth_min_in:.3dot}}–{{cad.pocket_depth_max_in:.3dot}} deep"
            if "pocket_plunge_dia_in" not in parameters
            else "plunge Ø{{process.pocket_plunge_dia_in:.4dot}}, under the bore-out",
            "step-drill": "drill Ø{{process.step_drill_dia_in:.4dot}},"
            " full Ø {{process.step_drill_depth_in:.3dot}} deep",
            "hole-chamfer": "90° chamfer mill: the hole's edge",
            "countersink": ", ".join(_csk_text(n) for n in _countersinks(values, out)),
            "tap": "tap {{cad.tap_thread}}",
        }
        if "ream" in work:
            lines["ream"] = f"ream {_ream_size(values)} thru"
        head = "tailstock, in turn:" if len(hole_work) > 1 else "tailstock:"
        if tap_hold == "wrench":
            # Turned by hand in a T-handle wrench, its shank end on the
            # tailstock centre: the wrench turns with the tap.
            xw = x_tail + _STICK - 6
            groups["cutter"].append(_rect(xw - 3, _AXIS - 40, 6, 80))
            # The tailstock's dead centre guiding it, its 60° point in the
            # wrench's top centre hole (a work holder, broken off: its size
            # is not on record).
            # The point meets the shank's end, just past the tap's break.
            tip = x_tail + _STICK + 4
            base = tip + 8 / math.tan(math.radians(30))
            end = base + 50
            right = max(right, end + 16)
            groups["clamp"].append(
                _el(
                    "path",
                    d=f"M{tip:.2f} {_AXIS:.2f}L{base:.2f} {_AXIS - 8:.2f}"
                    f"H{end:.2f}{_break(end, _AXIS - 8, _AXIS + 8)}"
                    f"L{base:.2f} {_AXIS + 8:.2f}Z",
                )
            )
            below.append(
                (
                    (base + end) / 2,
                    _AXIS + 8,
                    ["dead centre in the", "wrench's centre hole"],
                )
            )
            head = "T-handle tap wrench,\nshank on the tailstock centre:"
        above.append((*anchor, [*head.split("\n"), *(lines[t] for t in hole_work)]))
    if "chamfer" in work and chamfers:
        below.append(
            (
                page.x_out - 4,
                2 * _AXIS - page.up(largest),
                ["chamfer:"]
                + [f"{_chamfer_leg(values, name)} × 45°" for name in chamfers],
            )
        )
    top = _callouts(groups, above, top_y - 30, above=True)
    if top < 34:
        raise CadError("turned-bush: labels run off the top of the picture")
    groups["centre-line"].append(_line(_LEFT - _CHUCK - 10, _AXIS, right, _AXIS))
    if right > WIDTH:
        raise CadError("turned-bush: the tailstock tool runs off the picture")
    bottom = max(2 * _AXIS - top_y + 60, lowest)
    if below:
        bottom = _callouts(groups, below, bottom, above=False)
    return _finish(groups, bottom)


def _inspect(groups: Groups, values: dict, outer: str, datum_label: str) -> Layout:
    """The finished part, datum end at the left, its printed sizes."""
    length = _cad(values, "length_mm")
    segments = _segments(values, outer)
    forms = _forms(values)
    largest = max(
        max(_arc_radius(forms[seg[0]], z) for z in seg[1:3])
        if seg[0] in forms
        else seg[3]
        for seg in segments
    )
    scale = min(14.0, 360.0 / length, 170.0 / (2 * largest))
    top = _AXIS - largest * scale
    # One tier per dimension, the shortest span nearest the part and the
    # length outermost: each extension line rises past the nearer dimensions'
    # far ends, clear of their lines. Spans here run from the datum end.
    shoulders = sorted(
        values.get("shoulders", []),
        key=lambda name: values[f"{name}_mm"],
    )
    tiers = []
    for name in shoulders:
        # A named shoulder's dimension runs from the datum end to that face.
        word = (
            "shoulder"
            if name == "shoulder"
            else f"to {name.removeprefix('shoulder_').replace('_', ' ')} face"
        )
        tiers.append((values[f"{name}_mm"] * scale, f"{word} {_band(name, 3)}"))
    tiers.append((length * scale, _length_text(values, largest)))
    # A label wider than its span would sit across the extension lines: past
    # the span's far end when no farther dimension's extension line runs
    # there and it stays on the page, else before the datum end, the part
    # moved right to make room. Moving the part can push a label placed
    # beside off the page: placed again until nothing moves.
    widths = [len(_bound(text)) * CHAR for _, text in tiers]
    placings: list[dict] = [{} for _ in tiers]
    datum, moved = 200.0, True
    while moved:
        moved = False
        for index, ((span, _), width) in enumerate(zip(tiers, widths, strict=True)):
            if width + 8 <= span or placings[index].get("before"):
                continue
            farther = [x for x, _ in tiers[index + 1 :]]
            clear = not any(span + 2 <= x <= span + 10 + width for x in farther)
            if clear and datum + span + 6 + width <= WIDTH - 10:
                placings[index] = {"beside": True}
                continue
            placings[index] = {"before": True}
            if width + 10 > datum:
                datum, moved = width + 10, True
    if datum + length * scale + 40 > WIDTH:
        raise CadError("turned-bush: the inspect dimensions run off the page")
    # The outermost label's top: a centred label 19 above its line, one
    # before or beside 9.
    outer_y = top - 18 - 26 * (len(tiers) - 1)
    if outer_y - (9 if placings[-1] else 19) < 34:
        raise CadError("turned-bush: the shoulder dimensions run off the top")
    page = _Page(datum + length * scale, scale, length, "far")
    groups["part-kept"].append(_profile(page, segments, 0.0, forms))
    _holes(groups, values, page, 0.0, set(_HOLES))
    groups["centre-line"].append(_line(datum - 40, _AXIS, page.x_out + 40, _AXIS))
    low = 2 * _AXIS - page.up(largest)
    groups["datum"].append(_line(datum, page.up(largest) - 10, datum, low + 10))
    if len(_bound(datum_label)) * CHAR + 6 > datum:
        raise CadError(f"turned-bush: data-datum {datum_label!r} runs off the page")
    _datum_label(groups, datum - 6, low + 24, datum_label, "end")
    for index, ((span, text), placing) in enumerate(zip(tiers, placings, strict=True)):
        _dimension(
            groups, datum, datum + span, top - 18 - 26 * index, top - 2, text, **placing
        )
    items = []
    for name, z0, z1, radius in segments:
        a, b = page.span(z0, z1)
        if name in forms:
            # Formed: its arc's radius and the waist, labelled at the waist.
            first, *rest = _size(values, name)
            lines = [f"R{_band(f'{name}_form_radius', 3)},", "waist", first]
            x = page.x(values[f"{name}_waist_z_mm"])
            items.append((x, 2 * _AXIS - page.up(radius), lines + rest))
            continue
        items.append(((a + b) / 2, 2 * _AXIS - page.up(radius), _size(values, name)))
    if "recess_dia_mm" in values:
        items.append((*_recess_anchor(page, values), _recess_lines()))
    countersinks = []
    # Where the countersinks' label lands: on a mouth cone when one is drawn.
    csk_anchor = (page.x(values["length_mm"] / 2), _AXIS)
    for name in _countersinks(values):
        ends = values[f"{name}_ends"]
        where = "both ends" if len(ends) > 1 else _CSK_ENDS[ends[0]]
        head, tail = _csk_text(name).split(" × ")
        countersinks += [head, f"× {tail}, {where}"]
        # The mouth cones at the hole's ends, hidden: the countersink's
        # largest diameter at the face (or the recess floor), down its angle
        # to the hole it breaks (a tap's drilled size, as drawn).
        edge = values[f"{name}_edge_of"]
        hole = values["bore_dia_mm" if edge == "bore" else "tap_drill_dia_mm"]
        mouth = values[f"{name}_dia_max_mm"] / 2
        depth = (mouth - hole / 2) / math.tan(
            math.radians(values[f"{name}_angle_deg"] / 2)
        )
        faces = {"datum_end": (0.0, 1), "far_end": (length, -1)}
        if "recess_z0_mm" in values:
            faces["recess"] = (values["recess_z0_mm"], -1)
        for end, (face, inward) in faces.items():
            if end not in ends:
                continue
            x0, x1 = page.x(face), page.x(face + inward * depth)
            groups["hidden"].append(
                _el(
                    "path",
                    d=f"M{x0:.2f} {page.up(mouth):.2f}L{x1:.2f} {page.up(hole / 2):.2f}"
                    f"M{x0:.2f} {page.up(-mouth):.2f}L{x1:.2f} {page.up(-hole / 2):.2f}",
                )
            )
            csk_anchor = ((x0 + x1) / 2, page.up(-(mouth + hole / 2) / 2))
    if values.get("tap_kind") == "thru":
        lines = ["{{cad.tap_thread}} through,", *countersinks]
        items.append((page.x(values["length_mm"] / 2), _AXIS, lines))
    elif countersinks:
        items.append((*csk_anchor, countersinks))
    if "bore_dia_mm" in values:
        items.append(
            (
                page.x(values["bore_z1_mm"]) - 6,
                _AXIS + values["bore_dia_mm"] / 2 * scale,
                # An assembly bore is no acceptance of the part: drilled
                # here under size, reamed at assembly.
                ["bore drilled under size,", "reamed at assembly"]
                if values.get("bore_at_assembly")
                else ["bore", f"{_ream_size(values)} ream"]
                if values.get("bore_process") == "ream"
                else [
                    # A drilled hole is a hole: "bore" would also name a
                    # pocket a boring bar opens on the same sheet.
                    "hole" if values.get("bore_process") == "drill" else "bore",
                    f"Ø{_bore_band(values)}",
                ],
            )
        )
    return _finish(groups, _callouts(groups, items, low + 30, above=False))


BUSH_LAYOUTS = {"turned-bush": _layout}
