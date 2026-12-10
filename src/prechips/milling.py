"""Static workpiece bending screen for declared milling and drilling cuts.

Every mill or drill-press setup declares how the part is held as a beam and
every spindle operation its cuts. The handbook mean cutting force (unit power ×
removal rate ÷ cutting speed) or drill thrust loads an Euler–Bernoulli beam at
each declared cut station: a cantilever from the nearer clamp edge, two pinned
supports (inside the span or on an overhang beyond one), a stated rigid seat
(no bending), or a plate seat with clamp stations (a downward push bends
nothing; lift and side load bend the part between the clamps, or between the
tabs a cut-out part hangs on). A part bonded to the plate over its whole face
bends nothing; the cut's forces are compared with the bond's shear and tensile
strengths instead: data-sheet strengths derated by the plan, or strengths the
shop accepts and names who accepted them. A plate gripped in a vise hangs past
the jaws as a cantilever of its own, in series with the part on it, and the
supports a setup stands under an overhang (jacks, jack screws, stands) push
up at their stations. When a cut's tool declares ``flute_length_mm``, every
milling cut's ``axial_doc_mm`` must fit within it, and any cut may also
declare its total cut ``depth_mm`` to check reach against ``flute_length_mm``
(or a reduced-shank tool's ``reach_mm`` on milling cuts and non-twist-drill
reaming cuts, requiring ``shank_diameter_mm < diameter_mm`` and
``flute_length_mm <= reach_mm``).
Coefficients, authored force ratios and limits
live in turning.toml beside the turning data. The spindle is vertical (machine
Z). This is a stiffness screen at the cut, not predicted dimensional error,
chatter, clamp slip or machine compliance.
"""

from __future__ import annotations

import math
from itertools import pairwise
from typing import TYPE_CHECKING

from prechips import materials, shop, vise
from prechips.checks import (
    FLUTE_REACH_SLACK,
    CheckError,
    flute_reach,
    positive_mm,
    reduced_shank_reach,
    tool_reach,
)
from prechips.turning import (
    INCH_MM,
    LBF_N,
    TurningError,
    cutting_force_n,
    table_factor,
)

if TYPE_CHECKING:
    from prechips.traveler import LoadedPlan

_AXES = ("x", "y", "z")
_SPINDLE = "z"
_MILLING = ("side", "end", "face", "slot")
_HELICAL = ("side", "slot")
_THRUST = ("plunge", "drill")
# A tool's helix force on the part in side and slot cuts: up (right-hand
# spiral, right-hand cut: the default), down (left-hand spiral, right-hand
# cut) or none (straight flutes).
_DIRECTIONS = ("up", "down", "none")
_HOLDS = {
    "cantilever": {"clamp_mm", "section_mm"},
    "between": {"supports_mm", "section_mm"},
    "solid": {"seat", "seat_mm"},
    "plate": {"seat", "seat_mm"},
}
# A horizontal cantilever in a milling vise names which extent end the vise's
# left overhang is measured from, and which hold when the setup re-grips; an
# upright (z) cantilever links automatically to its hold's vertical grip depth
# (and names which hold when the setup re-grips). A plate names the hold that
# grips it when the setup has several, and either the clamps that hold the part
# down (with the tabs a cut-out part hangs on) or the bond under it. A plate
# that hangs past the jaws also names the seat end at the hold's left overhang,
# its material and the supports under it.
_VISE_LINK = {"vise_left", "vise_hold"}
_OPTIONAL = {
    "cantilever": _VISE_LINK | {"supports"},
    "plate": {"clamps_mm", "section_mm", "tabs", "bond", "plate_material", "supports"}
    | _VISE_LINK,
}
# A support stands under an overhang at one station along the beam and pushes
# up only: what it is and what it stands on are stated, never read from the
# holding text.
_SUPPORT_KEYS = {"kind", "station_mm", "rests_on"}
_SUPPORT_KINDS = ("jack", "jack_screw", "stand", "other")
_RESTS_ON = ("table", "block", "other")
# Points sampled along a traverse on a plate hanging past the jaws.
_SAMPLES = 64
_BASIS_NOTE = {
    "derated": "catalogue strength, not a measured hold",
    "accepted": "the accepted strength, not a data-sheet or measured one",
}
_TAB_KEYS = {"stations_mm", "section_mm", "length_mm"}
# A bond's strengths have exactly one basis: a data sheet's, derated by the
# plan, or figures the shop accepts on a named person's word (accepted_by),
# used as written; the basis stays in the plan and is not printed. A bond may
# instead reference a shop ``[bonds.<key>]`` record via ``ref`` alongside
# ``pieces`` (no inline strength or basis overrides).
_BOND_STRENGTHS = {"shear_mpa", "tensile_mpa"}
_BOND_KEYS = _BOND_STRENGTHS | {"pieces"}
_BOND_BASIS = {"derating", "accepted_by"}
_BOND_REF_KEYS = {"ref", "pieces"}
_PIECE_KEYS = {
    "part": {"name", "kind", "area_mm2", "width_mm"},
    "waste": {"name", "kind", "area_mm2"},
}
_CUT_KEYS = {
    "name",
    "kind",
    "phase",
    "material",
    "cutter_dia_mm",
    "flutes",
    "axial_doc_mm",
    "radial_woc_mm",
    "depth_mm",
    "feed_per_tooth_mm",
    "rpm",
    "feed_mm_min",
    "stations_mm",
    "traverse_mm",
    "max_deflection_mm",
    "finish_cut",
    "finish_stock_mm",
}


def section_inertia_mm4(section: dict, bending: str) -> float:
    """Second moment of area for bending along ``bending`` (mm^4).

    Round: pi*D^4/64. Rectangle: width * depth^3 / 12, depth along ``bending``.
    """
    if "diameter" in section:
        return math.pi * section["diameter"] ** 4 / 64
    (width,) = (size for axis, size in section.items() if axis != bending)
    return width * section[bending] ** 3 / 12


def cantilever_mm(force_n: float, length_mm: float, rigidity: float) -> float:
    """Deflection under an end load L from a fixed clamp: F*L^3/(3EI)."""
    return force_n * length_mm**3 / (3 * rigidity)


def pinned_mm(force_n: float, a_mm: float, b_mm: float, rigidity: float) -> float:
    """Deflection under a load a and b from two pinned supports: F*a^2*b^2/(3EI*l)."""
    return force_n * a_mm**2 * b_mm**2 / (3 * rigidity * (a_mm + b_mm))


def overhang_mm(force_n: float, c_mm: float, span_mm: float, rigidity: float) -> float:
    """Deflection under a load c beyond one of two pinned supports: F*c^2*(c+l)/(3EI)."""
    return force_n * c_mm**2 * (c_mm + span_mm) / (3 * rigidity)


def milling_force_n(
    unit_power: float,
    feed_factor: float,
    wear: float,
    woc_mm: float,
    doc_mm: float,
    feed_per_tooth_mm: float,
    flutes: int,
    cutter_dia_mm: float,
) -> float:
    """Mean tangential force: unit power × removal rate ÷ cutting speed.

    Q = ft*nt*N*w*d in^3/min at V = pi*D*N/12 ft/min, so the mean chip area
    Q/(12*V) = w*d*ft*nt/(pi*D) in^2 and Ft = 396000*Kp*C*W*w*d*ft*nt/(pi*D)
    lbf; rpm cancels.
    """
    chip_area = (
        (woc_mm / INCH_MM)
        * (doc_mm / INCH_MM)
        * (feed_per_tooth_mm / INCH_MM)
        * flutes
        / (math.pi * cutter_dia_mm / INCH_MM)
    )
    return cutting_force_n(unit_power, feed_factor, wear, chip_area)


def drill_thrust_n(
    kd: float,
    feed_factor: float,
    diameter_factor: float,
    chisel_b: float,
    chisel_j: float,
    wear: float,
    dia_mm: float,
) -> float:
    """Handbook drill thrust T = 2*Kd*Ff*FT*B*W + Kd*D^2*J*W (lb, D in)."""
    diameter = dia_mm / INCH_MM
    lips = 2 * kd * feed_factor * diameter_factor * chisel_b * wear
    chisel = kd * diameter**2 * chisel_j * wear
    return (lips + chisel) * LBF_N


def _number(value: object, where: str) -> float:
    if type(value) not in (int, float):
        raise CheckError(f"{where}: expected a finite number")
    try:
        number = float(value)
    except OverflowError:  # TOML integers are unbounded
        number = math.inf
    if not math.isfinite(number):
        raise CheckError(f"{where}: expected a finite number")
    return number


def _positive(value: object, where: str) -> float:
    number = _number(value, where)
    if number <= 0:
        raise CheckError(f"{where}: expected a positive number")
    return number


def _fields(table: dict, required: set[str], allowed: set[str], where: str) -> None:
    unknown = table.keys() - allowed
    if unknown:
        raise CheckError(f"{where}: unknown field(s): {', '.join(sorted(unknown))}")
    missing = required - table.keys()
    if missing:
        raise CheckError(f"{where}: missing {', '.join(sorted(missing))}")


def _span(value: object, where: str) -> tuple[float, float]:
    """One station, or an ascending [start, end] pair along the beam axis."""
    if isinstance(value, list):
        if len(value) != 2:
            raise CheckError(f"{where}: expected a station or [start, end]")
        low, high = (_number(item, where) for item in value)
        if low > high:
            raise CheckError(f"{where}: expected [start, end] with start <= end")
        return low, high
    station = _number(value, where)
    return station, station


def _section(value: object, axis: str, where: str) -> dict:
    across = [other for other in _AXES if other != axis]
    if not isinstance(value, dict) or value.keys() not in (
        {"diameter"},
        set(across),
    ):
        raise CheckError(
            f"{where}: expected {{ diameter }} or the two sizes across the beam, "
            f"{{ {across[0]}, {across[1]} }}"
        )
    return {key: _positive(size, f"{where}.{key}") for key, size in value.items()}


def _beam(value: object, shop_data: dict, where: str) -> dict:
    if not isinstance(value, dict):
        raise CheckError(f'{where}: expected a table or "other"')
    hold = value.get("hold")
    if not isinstance(hold, str) or hold not in _HOLDS:
        raise CheckError(f"{where}.hold: expected cantilever, between, solid or plate")
    keys = {"axis", "hold", "extent_mm"} | _HOLDS[hold]
    _fields(value, keys, keys | _OPTIONAL.get(hold, set()), where)
    axis = value["axis"]
    if axis not in _AXES:
        raise CheckError(f"{where}.axis: expected x, y or z")
    extent = _span(value["extent_mm"], f"{where}.extent_mm")
    if extent[0] == extent[1]:
        raise CheckError(f"{where}.extent_mm: expected the part's [start, end]")
    beam = {"axis": axis, "hold": hold, "extent": extent}
    key = {"cantilever": "clamp_mm", "between": "supports_mm"}.get(hold, "seat_mm")
    stations = _span(value[key], f"{where}.{key}")
    # A plate usually runs past the part it seats; other spans are on the part.
    if hold == "plate":
        if stations[0] == stations[1]:
            raise CheckError(f"{where}.seat_mm: expected the plate's [start, end]")
    elif not extent[0] <= stations[0] <= stations[1] <= extent[1]:
        raise CheckError(f"{where}.{key}: must lie within extent_mm")
    if hold == "between" and stations[0] == stations[1]:
        raise CheckError(f"{where}.supports_mm: expected two distinct supports")
    beam["stations"] = stations
    if "seat" in value:
        seat = value["seat"]
        if not isinstance(seat, str) or not seat.strip():
            raise CheckError(f"{where}.seat: expected the rigid seat, stated")
        beam["seat"] = seat
    if hold == "plate":
        _plate(value, beam, shop_data, where)
    elif hold != "solid":
        beam["section"] = _section(value["section_mm"], axis, f"{where}.section_mm")
    if "vise_left" in value:
        if value["vise_left"] not in ("start", "end", "other"):
            raise CheckError(f"{where}.vise_left: expected start, end or other")
        beam["vise_left"] = value["vise_left"]
    if "vise_hold" in value:
        index = value["vise_hold"]
        if hold != "plate":
            if axis == _SPINDLE and "vise_left" in beam:
                raise CheckError(
                    f"{where}.vise_hold: cannot be combined with vise_left on an "
                    "upright (z) beam"
                )
            if axis != _SPINDLE and beam.get("vise_left") not in ("start", "end"):
                raise CheckError(f"{where}.vise_hold: requires vise_left start or end")
        if type(index) is not int or index < 1:
            raise CheckError(f"{where}.vise_hold: expected a hold number from 1")
        beam["vise_hold"] = index
    if "plate_material" in value:
        beam["plate_material"] = value["plate_material"]
    if "supports" in value:
        beam["props"] = _supports(value["supports"], beam, f"{where}.supports")
    if hold == "cantilever" and beam.get("props"):
        start, end = beam["extent"]
        low, high = beam["stations"]
        for station in beam["props"]:
            if not start <= station <= end:
                raise CheckError(
                    f"{where}.supports: the support at {station:g} mm is off the "
                    f"part {start:g}..{end:g} mm"
                )
            if low <= station <= high:
                raise CheckError(
                    f"{where}.supports: the support at {station:g} mm is inside the "
                    f"clamp {low:g}..{high:g} mm; a support holds only an overhang"
                )
    return beam


def _supports(value: object, beam: dict, where: str) -> list[float]:
    """The stations of the supports under an overhang; none for ``"none"``.

    Each support states its kind, its station along the beam and what it
    stands on; only the station enters the bending, but all three are
    required so a support is declared as the hardware it is.
    """
    if value == "none":
        return []
    if not isinstance(value, list) or not value:
        raise CheckError(f'{where}: expected support tables, or "none"')
    if beam["axis"] == _SPINDLE:
        raise CheckError(f"{where}: an upright beam has no overhang to support")
    stations = []
    for index, item in enumerate(value, 1):
        at = f"{where}[{index}]"
        if not isinstance(item, dict):
            raise CheckError(f"{at}: expected a table")
        _fields(item, _SUPPORT_KEYS, _SUPPORT_KEYS, at)
        for key, choices in (("kind", _SUPPORT_KINDS), ("rests_on", _RESTS_ON)):
            if item[key] not in choices:
                raise CheckError(f"{at}.{key}: expected {', '.join(choices)}")
        stations.append(_number(item["station_mm"], f"{at}.station_mm"))
    stations.sort()
    for first, second in pairwise(stations):
        if second - first <= vise.ROUNDING_MM:
            raise CheckError(
                f"{where}: two supports at {first:g} mm; declare each station once"
            )
    return stations


def _row(
    value: object, span: tuple[float, float], within: str, where: str
) -> list[float]:
    """Two or more ascending stations along the beam, inside ``span``."""
    if not isinstance(value, list) or len(value) < 2:
        raise CheckError(f"{where}: expected two or more stations")
    stations = [_number(item, where) for item in value]
    if any(low >= high for low, high in pairwise(stations)):
        raise CheckError(f"{where}: expected ascending, distinct stations")
    if stations[0] < span[0] or stations[-1] > span[1]:
        raise CheckError(f"{where}: must lie within {within}")
    return stations


def _bond_strengths(
    value: dict, shop_data: dict, where: str
) -> tuple[float, float, str]:
    """Return ``(shear_mpa, tensile_mpa, basis)`` for a shop-referenced or inline bond."""
    if "ref" in value:
        conflict = sorted((_BOND_STRENGTHS | _BOND_BASIS) & value.keys())
        if conflict:
            raise CheckError(
                f"{where}: cannot combine ref with {', '.join(conflict)}; "
                "strengths and basis come from the shop bond record"
            )
        _fields(value, _BOND_REF_KEYS, _BOND_REF_KEYS, where)
        shared = shop.record(shop_data, "bonds", value["ref"], f"{where}.ref")
        if "accepted_by" in shared:
            return shared["shear_mpa"], shared["tensile_mpa"], "accepted"
        derating = shared["derating"]
        return (
            shared["shear_mpa"] * derating,
            shared["tensile_mpa"] * derating,
            "derated",
        )
    _fields(value, _BOND_KEYS, _BOND_KEYS | _BOND_BASIS, where)
    if len(_BOND_BASIS & value.keys()) != 1:
        raise CheckError(
            f"{where}: declare derating (data-sheet strengths) or accepted_by "
            "(strengths the shop accepts), exactly one"
        )
    if "accepted_by" in value:
        accepted_by = value["accepted_by"]
        if not isinstance(accepted_by, str) or not accepted_by.strip():
            raise CheckError(
                f"{where}.accepted_by: expected who accepted the strengths, named"
            )
        return (
            _positive(value["shear_mpa"], f"{where}.shear_mpa"),
            _positive(value["tensile_mpa"], f"{where}.tensile_mpa"),
            "accepted",
        )
    derating = _positive(value["derating"], f"{where}.derating")
    if derating > 1:
        raise CheckError(f"{where}.derating: expected a fraction up to 1")
    return (
        _positive(value["shear_mpa"], f"{where}.shear_mpa") * derating,
        _positive(value["tensile_mpa"], f"{where}.tensile_mpa") * derating,
        "derated",
    )


def _bond(value: object, shop_data: dict, where: str) -> dict:
    """A bonded part's strengths, their basis and its pieces.

    Strengths and basis are either authored inline (data-sheet strengths times
    ``derating``, or ``accepted_by`` figures used as written) or inherited from
    a shop ``[bonds.<key>]`` record via ``ref`` (refusing inline strength or
    basis overrides).

    Each piece the cut leaves on the plate is declared: a ``part`` with the
    bonded width at the cut, or ``waste``. Nothing is inferred: a piece the
    plan omits is not held by this declaration.
    """
    if not isinstance(value, dict):
        raise CheckError(f"{where}: expected a table")
    shear, tensile, basis = _bond_strengths(value, shop_data, where)
    pieces = value["pieces"]
    if not isinstance(pieces, list) or not pieces:
        raise CheckError(f"{where}.pieces: expected one or more bonded pieces")
    parsed = []
    for index, piece in enumerate(pieces, 1):
        at = f"{where}.pieces[{index}]"
        if not isinstance(piece, dict) or piece.get("kind") not in _PIECE_KEYS:
            raise CheckError(f"{at}.kind: expected part or waste")
        keys = _PIECE_KEYS[piece["kind"]]
        _fields(piece, keys, keys, at)
        name = piece["name"]
        if not isinstance(name, str) or not name.strip():
            raise CheckError(f"{at}.name: expected the piece, named")
        area = _positive(piece["area_mm2"], f"{at}.area_mm2")
        # A lift at a part's edge is taken by a patch as long as the part is
        # wide there; waste need only stay on the plate, so all of it counts.
        lift = area
        if "width_mm" in piece:
            lift = min(area, _positive(piece["width_mm"], f"{at}.width_mm") ** 2)
        parsed.append({"name": name, "area": area, "lift_area": lift})
    return {
        "shear": shear,
        "tensile": tensile,
        "basis": basis,
        "pieces": parsed,
    }


def _plate(value: dict, beam: dict, shop_data: dict, where: str) -> None:
    """A plate hold's clamp stations and, for a cut-out part, its tabs.

    Clamps bear on the beam; once the part is cut out they bear on the blank's
    margin, which may run past the part, so they need only be on the plate.
    Tabs are judged only at clamp stations: between clamps a tab hangs the
    part on a margin strip that nothing holds down there, and the strip's own
    bending is not modelled. A bonded part declares its bond instead of
    clamps: it is backed over its whole face, so it has no section to bend.
    """
    axis = beam["axis"]
    if axis == _SPINDLE:
        raise CheckError(f"{where}.axis: a plate seats a part lying along x or y")
    if ("bond" in value) == ("clamps_mm" in value):
        raise CheckError(
            f"{where}: declare clamps_mm (a clamped part) or bond (a part bonded "
            "to the plate), exactly one"
        )
    if "bond" in value:
        extra = sorted({"section_mm", "tabs"} & value.keys())
        if extra:
            raise CheckError(
                f"{where}.{extra[0]}: a bonded part is backed over its whole "
                "face; it has no section to bend and hangs on no tabs"
            )
        beam["bond"] = _bond(value["bond"], shop_data, f"{where}.bond")
        beam["supports"] = []
        return
    if "section_mm" not in value:
        raise CheckError(f"{where}: missing field(s): section_mm")
    beam["section"] = _section(value["section_mm"], axis, f"{where}.section_mm")
    span, within = beam["extent"], "extent_mm"
    if "tabs" in value:
        span, within = beam["stations"], "seat_mm"
    clamps = _row(value["clamps_mm"], span, within, f"{where}.clamps_mm")
    beam["supports"] = clamps
    if "tabs" not in value:
        return
    tabs = value["tabs"]
    where = f"{where}.tabs"
    if not isinstance(tabs, dict):
        raise CheckError(f"{where}: expected a table")
    _fields(tabs, _TAB_KEYS, _TAB_KEYS, where)
    stations = _row(
        tabs["stations_mm"], beam["extent"], "extent_mm", f"{where}.stations_mm"
    )
    for station in stations:
        if all(abs(station - clamp) > vise.ROUNDING_MM for clamp in clamps):
            raise CheckError(
                f"{where}.stations_mm: the tab at {station:g} mm is not at a clamp "
                "station; between clamps it hangs the part on an unclamped "
                "margin strip, which this screen does not judge"
            )
    section = tabs["section_mm"]
    if not isinstance(section, dict) or section.keys() != {axis, _SPINDLE}:
        raise CheckError(
            f"{where}.section_mm: expected {{ {axis}, {_SPINDLE} }}: a tab's width "
            "along the beam and its thickness"
        )
    beam["tabs"] = {
        "section": {
            key: _positive(size, f"{where}.section_mm.{key}")
            for key, size in section.items()
        },
        "length": _positive(tabs["length_mm"], f"{where}.length_mm"),
    }
    beam["supports"] = stations


def _linked_hold(
    beam: dict, setup: dict, setup_where: str, shop_data: dict, where: str
) -> tuple[int, dict, str]:
    """The vise hold a beam links: its number, validated table and path."""
    tables = vise.entries(setup, setup_where)
    index = beam.get("vise_hold")
    if index is None and len(tables) > 1:
        raise CheckError(f"{where}: missing vise_hold, the number of its vise hold")
    index = index or 1
    if index > len(tables):
        raise CheckError(f"{where}.vise_hold: the setup has {len(tables)} vise holds")
    value, at = tables[index - 1]
    return index, vise.hold(shop_data, value, at), at


def _upright_in_jaws(
    beam: dict,
    setup: dict,
    setup_where: str,
    shop_data: dict,
    where: str,
) -> None:
    """Refuse an upright cantilever whose extent or clamp exceeds its vise hold's grip.

    Along the spindle axis (``z``) the part rests flat on the parallels at
    ``extent_mm[0]`` and rises by at most ``part_height_mm``. The jaws reach
    ``jaw_height_mm - parallel_height_mm`` above the parallels, so any clamp
    span (full-depth or partial, as on a raised boss, already bounded by
    ``extent_mm``) must end at or below
    ``extent_mm[0] + (jaw_height_mm - parallel_height_mm)``. Holds that grip a
    fixture plate (``grips = "plate"``) or fixture (``grips = "fixture"``)
    carry their own heights, not this upright part's, so they are exempt.
    """
    if beam.get("vise_left") in ("start", "end"):
        raise CheckError(
            f"{where}.vise_left: an upright (z) beam does not run along the jaws"
        )
    index, held, at = _linked_hold(beam, setup, setup_where, shop_data, where)
    if held["grips"] != "part":
        return
    if held["seating"] != "flat":
        raise CheckError(
            f"{where}: vise hold {index} uses seating = {held['seating']!r}; "
            "an upright (z) cantilever requires flat seating"
        )
    jaw, parallel = vise.jaw_above_parallels(held, at)
    start, end = beam["extent"]
    height = end - start
    part_height = held["part_height_mm"]
    # A machined beam may be shorter than the part the hold describes, never
    # taller.
    if height > part_height + vise.ROUNDING_MM:
        raise CheckError(
            f"{where}.extent_mm: {height:g} mm tall, taller than vise hold {index}'s "
            f"{part_height:g} mm part height"
        )
    jaw_grip = jaw - parallel
    jaw_top = start + jaw_grip
    low, high = beam["stations"]
    if high > jaw_top + vise.ROUNDING_MM:
        raise CheckError(
            f"{where}.clamp_mm: {low:g}..{high:g} mm reaches past vise hold {index}'s "
            f"grip {start:g}..{jaw_top:g} mm (jaw height {jaw:g} mm less parallels "
            f"{parallel:g} mm = {jaw_grip:g} mm)"
        )


def _vise_link(
    beam: dict,
    setup: dict,
    setup_where: str,
    shop_data: dict,
    config: dict,
    where: str,
) -> None:
    """Refuse a beam that contradicts the vise hold it links.

    Every horizontal cantilever in a milling-vise setup, the setup's own or an
    operation's, declares ``vise_left``: the extent end at the hold's left
    overhang, or ``"other"`` when it does not run along the jaws (or the vise
    grips a fixture rather than the part); its clamp must be that hold's grip.
    An upright (``axis = "z"``) cantilever links to its vise hold's vertical
    grip depth (see :func:`_upright_in_jaws`). A plate hold's vise hold must
    grip the plate, not the part or another fixture; a plate that hangs past
    the jaws is placed in them (see :func:`_plate_in_jaws`). Only the linked
    hold is read and validated, at its own path in the setup; ``vise_holding``
    validates every hold.
    """
    mapping = beam.get("vise_left")
    if setup.get("vise_hold", "other") == "other":
        declared = ["vise_left", "vise_hold"]
        if beam["hold"] == "plate":
            declared += ["plate_material", "props"]
        for key in declared:
            if key in beam:
                name = "supports" if key == "props" else key
                raise CheckError(f"{where}.{name}: the setup declares no vise hold")
        return
    if beam["hold"] == "plate":
        index, held, at = _linked_hold(beam, setup, setup_where, shop_data, where)
        if held["grips"] != "plate":
            what = "the part" if held["grips"] == "part" else f"a {held['grips']}"
            raise CheckError(
                f"{where}: vise hold {index} grips {what}, but a plate hold "
                'seats the part on a plate; declare that hold with grips = "plate" '
                "and the plate's sizes"
            )
        _plate_in_jaws(beam, held, index, at, config, where)
        return
    if beam["hold"] != "cantilever":
        return
    if beam["axis"] == _SPINDLE:
        _upright_in_jaws(beam, setup, setup_where, shop_data, where)
        return
    if mapping is None:
        raise CheckError(
            f'{where}: missing vise_left ("start" or "end": the extent end at '
            'the vise hold\'s left overhang; "other" when the beam does not '
            "run along the jaws)"
        )
    if mapping == "other":
        return
    index, held, at = _linked_hold(beam, setup, setup_where, shop_data, where)
    if held["grips"] == "plate":
        raise CheckError(
            f"{where}.vise_left: vise hold {index} grips a plate, not this part; "
            'declare a plate hold, or vise_left = "other"'
        )
    if held["grips"] == "fixture":
        raise CheckError(
            f"{where}.vise_left: vise hold {index} grips a fixture, not this part; "
            'declare vise_left = "other"'
        )
    left, right = vise.overhangs(held, at)
    width = shop.fact(held["vise"], "jaw_width_mm")
    start, end = beam["extent"]
    length = end - start
    along = held["along_jaws_mm"]
    # A machined beam may be shorter than the part the hold describes, never
    # longer.
    if length > along + vise.ROUNDING_MM:
        raise CheckError(
            f"{where}.extent_mm: {length:g} mm long, longer than vise hold {index}'s "
            f"{along:g} mm along the jaws"
        )
    # Measure from the end whose overhang the hold declares: a "rest" side
    # depends on the hold's full length, which the beam may no longer have.
    from_left = held["overhang_mm"][0] is not None
    offset = left if from_left else right
    near, far = max(0.0, offset), min(length, offset + width)
    at_start = (mapping == "start") == from_left
    grip = (start + near, start + far) if at_start else (end - far, end - near)
    if any(
        abs(declared - gripped) > vise.ROUNDING_MM
        for declared, gripped in zip(beam["stations"], grip, strict=True)
    ):
        low, high = beam["stations"]
        side = "left" if from_left else "right"
        raise CheckError(
            f"{where}.clamp_mm: {low:g}..{high:g} mm, but vise hold {index} grips "
            f"{grip[0]:g}..{grip[1]:g} mm ({side} overhang {offset:g} mm measured "
            f"from the extent {'start' if at_start else 'end'}, jaw width {width:g} mm)"
        )


def _plate_in_jaws(
    beam: dict, held: dict, index: int, at: str, config: dict, where: str
) -> None:
    """Place a vise-gripped plate's jaws on the beam, with the plate's section,
    material and the supports under its overhang.

    A plate that hangs past the jaws is held only between them, on its
    parallels: past them it is a cantilever from the jaw side, carrying the
    part on it. Its section is the hold's (``across_jaws_mm`` wide,
    ``part_height_mm`` thick: a plate hold's sizes are the plate's), its
    length the seat's, which must be the hold's ``along_jaws_mm``. The beam
    names the seat end at the hold's left overhang (``vise_left``), the
    plate's configured material and its supports, or ``"none"``; each support
    stands under the plate past the jaws. A plate within the jaws takes none
    of these.
    """
    left, right = vise.overhangs(held, at)
    declared = [key for key in ("vise_left", "plate_material", "props") if key in beam]
    if max(left, right) <= vise.ROUNDING_MM:
        if declared:
            name = "supports" if declared[0] == "props" else declared[0]
            raise CheckError(
                f"{where}.{name}: vise hold {index} holds the plate within the "
                "jaws; nothing hangs past them"
            )
        return
    if len(declared) < 3:
        raise CheckError(
            f"{where}: vise hold {index}'s plate hangs {left:g} and {right:g} mm "
            'past the jaws; declare vise_left ("start" or "end": the seat end at '
            "the hold's left overhang), plate_material and supports (the jacks, "
            'jack screws or stands under the overhang, or "none")'
        )
    if beam["vise_left"] not in ("start", "end"):
        raise CheckError(
            f'{where}.vise_left: expected "start" or "end"; a plate that hangs '
            "past the jaws runs along them"
        )
    low, high = beam["stations"]
    along = held["along_jaws_mm"]
    if abs(high - low - along) > vise.ROUNDING_MM:
        raise CheckError(
            f"{where}.seat_mm: the plate {low:g}..{high:g} mm is {high - low:g} mm "
            f"long, but vise hold {index} grips it {along:g} mm along the jaws"
        )
    name = beam["plate_material"]
    material = config["materials"].get(name) if isinstance(name, str) else None
    if material is None:
        raise CheckError(
            f"{where}.plate_material: {name!r} must select a configured material"
        )
    near, far = (left, right) if beam["vise_left"] == "start" else (right, left)
    jaws = (low + max(near, 0.0), high - max(far, 0.0))
    if jaws[0] >= jaws[1]:
        raise CheckError(
            f"{where}: vise hold {index}'s overhangs {left:g} and {right:g} mm put "
            f"the jaws off the plate {low:g}..{high:g} mm"
        )
    for station in beam["props"]:
        if not low <= station <= high:
            raise CheckError(
                f"{where}.supports: the support at {station:g} mm is off the plate "
                f"{low:g}..{high:g} mm"
            )
        if jaws[0] <= station <= jaws[1]:
            raise CheckError(
                f"{where}.supports: the support at {station:g} mm is between the "
                f"jaws {jaws[0]:g}..{jaws[1]:g} mm; a support holds only the "
                "plate's overhang"
            )
    across = "y" if beam["axis"] == "x" else "x"
    beam["plate"] = {
        "jaws": jaws,
        "section": {across: held["across_jaws_mm"], _SPINDLE: held["part_height_mm"]},
        "modulus": material["elastic_modulus_gpa"] * 1000,
        "name": name,
    }


def _axes(beam: dict, kind: str) -> list[str]:
    """Every axis across the beam that the cut loads; none for thrust along it.

    A milling cut always loads both: the cross-spindle resultant in each
    horizontal axis and helix lift or end-tooth push along z. Drill and plunge
    thrust is along z, which compresses a beam along z instead of bending it.
    """
    loaded = [_SPINDLE] if kind in _THRUST else list(_AXES)
    if "tabs" in beam and kind not in _THRUST:
        # Nothing but its tabs holds a cut-out part along its own length.
        return loaded
    return [axis for axis in loaded if axis != beam["axis"]]


def _feed_per_tooth(cut: dict, flutes: int, operation: dict, where: str) -> float:
    chip_load = operation.get("chip_load_mm_per_tooth")
    if chip_load is not None:
        # The operation prints the feed its shared setting calculates.
        if {"rpm", "feed_mm_min"} & cut.keys():
            raise CheckError(
                f"{where}: the operation's setting gives {chip_load:g} mm/tooth; "
                "declare feed_per_tooth_mm or no feed, not rpm with feed_mm_min"
            )
        feed = _positive(
            cut.get("feed_per_tooth_mm", chip_load), f"{where}.feed_per_tooth_mm"
        )
        if feed != chip_load:
            raise CheckError(
                f"{where}.feed_per_tooth_mm: {feed:g} disagrees with the "
                f"operation's setting, {chip_load:g} mm/tooth"
            )
        # The operator sets the rounded feed the sheet prints. When it rounds
        # up, it pushes harder than the setting's chip load; when it rounds
        # down, the chip load is the conservative (and tabulated) value.
        printed = operation["feed_mm_min"] / (operation["rpm"] * flutes)
        return max(feed, printed)
    if "feed_per_tooth_mm" in cut:
        if {"rpm", "feed_mm_min"} & cut.keys():
            raise CheckError(
                f"{where}: declare feed_per_tooth_mm or rpm with feed_mm_min, not both"
            )
        return _positive(cut["feed_per_tooth_mm"], f"{where}.feed_per_tooth_mm")
    if not {"rpm", "feed_mm_min"} <= cut.keys():
        raise CheckError(f"{where}: missing feed_per_tooth_mm or rpm with feed_mm_min")
    rpm = _positive(cut["rpm"], f"{where}.rpm")
    # The printed spindle speed and the analysed one must not drift apart.
    op_rpm = operation.get("rpm")
    if op_rpm is not None and rpm != op_rpm:
        raise CheckError(
            f"{where}.rpm: {rpm:g} disagrees with the operation's {op_rpm} rpm"
        )
    return _positive(cut["feed_mm_min"], f"{where}.feed_mm_min") / (rpm * flutes)


def _cutter(
    cut: dict, kind: str, operation: dict, where: str
) -> tuple[float, int, float]:
    """Cutter diameter, flutes and feed per tooth, validated for every cut.

    An operation whose shared setting declares a chip load carries that load
    and its flutes; a cut takes them from it or must restate them exactly.
    """
    diameter = _positive(cut["cutter_dia_mm"], f"{where}.cutter_dia_mm")
    setting_flutes = operation.get("flutes")
    flutes = cut.get("flutes", setting_flutes)
    if flutes is None:
        raise CheckError(f"{where}: missing flutes")
    if type(flutes) is not int or flutes < 1:
        raise CheckError(f"{where}.flutes: expected a positive integer")
    if setting_flutes is not None and flutes != setting_flutes:
        raise CheckError(
            f"{where}.flutes: {flutes} disagrees with the operation's setting, "
            f"{setting_flutes} flutes"
        )
    feed = _feed_per_tooth(cut, flutes, operation, where)
    if kind in _THRUST and {"axial_doc_mm", "radial_woc_mm"} & cut.keys():
        raise CheckError(
            f"{where}: {kind} thrust takes no axial_doc_mm or radial_woc_mm"
        )
    return diameter, flutes, feed


def _axial_ratio(kind: str, tool: dict | None, config: dict) -> tuple[float, str]:
    """Axial ratio to the tangential force, and where it came from.

    A straight-flute tool (``axial_direction = "none"``) lifts nothing in a
    side or slot cut. Otherwise a tool's stated ``axial_ratio`` wins; a
    stated ``helix_deg`` gives tan(helix) for the helix force of side and
    slot cuts; otherwise the configured default.
    """
    if tool is not None and tool.get("axial_direction") == "none" and kind in _HELICAL:
        return 0.0, f"straight flutes of {tool['id']!r}"
    if tool is not None and "axial_ratio" in tool:
        return tool["axial_ratio"], f"tool {tool['id']!r} axial_ratio"
    if tool is not None and "helix_deg" in tool and kind in _HELICAL:
        helix = tool["helix_deg"]
        return math.tan(math.radians(helix)), f"tan {helix:g}° helix of {tool['id']!r}"
    return config["milling"]["axial_ratio"], "configured axial_ratio"


def _forces(
    cut: dict,
    kind: str,
    material: tuple[str, dict],
    config: dict,
    cutter: tuple[float, int, float],
    tool: dict | None,
    where: str,
) -> dict:
    """Force (N) and its description for each bending direction class."""
    diameter, flutes, feed = cutter
    name, material = material
    if kind in _THRUST:
        if "drill_kd" not in material:
            raise CheckError(f"{where}: material {name!r} has no drill_kd")
        drilling = config["drilling"]
        # FT rises with diameter through Table 11, so a drill or plunging
        # cutter below the table's first row (1/16 in; a .062 miniature end
        # mill) is checked at that row: an upper bound on its thrust, no
        # factor invented. Above the table it is still refused.
        sizes = drilling["diameter_factors"]
        inches = diameter / INCH_MM
        bounded = inches < sizes[0][0]
        thrust = drill_thrust_n(
            material["drill_kd"],
            table_factor(
                feed * flutes / INCH_MM,
                drilling["feed_factors"],
                "feed",
                "in/rev",
                "drilling feed-factor",
            ),
            table_factor(
                sizes[0][0] if bounded else inches,
                sizes,
                "diameter",
                "in",
                "drill diameter-factor",
            ),
            drilling["chisel_thrust_b"],
            drilling["chisel_thrust_j"],
            drilling["wear"],
            sizes[0][0] * INCH_MM if bounded else diameter,
        )
        text = f"drill thrust {thrust:.3g} N"
        if bounded:
            text += f" (bounded at the {sizes[0][0]:g} in table row)"
        return {_SPINDLE: (thrust, text), "lifts": False}
    for key in ("axial_doc_mm", "radial_woc_mm"):
        if key not in cut:
            raise CheckError(f"{where}: missing {key}")
    doc = _positive(cut["axial_doc_mm"], f"{where}.axial_doc_mm")
    woc = _positive(cut["radial_woc_mm"], f"{where}.radial_woc_mm")
    if kind == "slot" and not math.isclose(woc, diameter, rel_tol=0, abs_tol=1e-6):
        raise CheckError(f"{where}: a slot cut is cutter_dia_mm wide")
    if woc > diameter + 1e-6:
        raise CheckError(f"{where}.radial_woc_mm: exceeds cutter_dia_mm")
    milling = config["milling"]
    factors = config["force"]["feed_factors"]
    maker = _maker_chip_load(tool, name)
    if maker is not None and feed > maker * (1 + 1e-9):
        raise CheckError(
            f"{where}: {feed:g} mm/tooth exceeds the maker's chip load for {name}, "
            f"{maker:g} mm/tooth, stated on tool {tool['id']!r}"
        )
    # Table 4 stops at its first row (.001 in). Its mean force per tooth,
    # C × feed, rises from row to row; taking it to keep rising with chip
    # thickness below the table (a stated assumption, not a tabulated value),
    # a lighter feed loads the cutter at most as much as that row. So a small
    # cutter run at its maker's published chip load below the table is
    # checked at the first row. Without the maker's figure it refuses.
    below = feed / INCH_MM < factors[0][0]
    if below and maker is None:
        raise CheckError(
            f"{where}: {feed / INCH_MM:g} in/tooth is below the feed-factor "
            f"table's first row, {factors[0][0]:g} in/tooth; the tool must state "
            f"the maker's chip load for {name} (maker_chip_load_mm_per_tooth "
            "with maker_chip_load_source) to be checked at that row"
        )
    first = factors[0][0]
    tangential = milling_force_n(
        material["unit_power_hp_min_per_in3"],
        table_factor(
            first if below else feed / INCH_MM,
            factors,
            "feed",
            "in/tooth",
            "feed-factor",
        ),
        milling["face_wear" if kind == "face" else "wear"],
        woc,
        doc,
        first * INCH_MM if below else feed,
        flutes,
        diameter,
    )
    across = tangential * math.hypot(1, milling["radial_ratio"])
    ratio, source = _axial_ratio(kind, tool, config)
    along = tangential * ratio
    along_text = (
        f"axial force {along:.3g} N (tangential {tangential:.3g} N × "
        f"{ratio:.3g}, {source})"
    )
    across_text = (
        f"cross-spindle force {across:.3g} N (tangential {tangential:.3g} N × "
        f"√(1 + radial_ratio {milling['radial_ratio']:g}²))"
    )
    if below:
        row = f" (bounded at the {factors[0][0]:g} in/tooth table row)"
        along_text += row
        across_text += row
    # Side and slot cuts lift the part on the helix; end and face cuts push
    # it down, and so does a downcut (left-hand spiral, right-hand cut) tool's
    # helix.
    down = tool is not None and tool.get("axial_direction") == "down"
    if down and kind in _HELICAL:
        along_text += f", downward: {tool['id']!r} is a downcut"
    return {
        _SPINDLE: (along, along_text),
        "across": (across, across_text),
        "lifts": kind in _HELICAL and not down,
    }


def _propped(
    edge: float,
    station: float,
    props: list[float],
    force: float,
    rigidity: float,
    held: str,
) -> tuple[float, str]:
    """Bending (mm) under a downward load ``station`` past a held ``edge``,
    with supports pushing up under the overhang, and its description.

    With no support on that side it is a cantilever from the edge. Otherwise
    the edge and the supports outward from it are pinned in turn: a load
    between two is a pinned span, one past the last overhangs the span before
    it. Pinning the held edge and ignoring the spans' continuity over each
    support bounds the bending from above.
    """
    outward = 1.0 if station > edge else -1.0
    points = [edge] + [p for p in props if (p - edge) * outward > 0][:: int(outward)]
    reach = abs(station - edge)
    if len(points) == 1:
        text = f"cantilever {reach:.6g} mm from the {held} at {edge:.6g} mm"
        return cantilever_mm(force, reach, rigidity), text
    for near, far in pairwise(points):
        a, b = abs(station - near), abs(far - station)
        if abs(near - edge) <= reach <= abs(far - edge):
            first = f"the {held}" if near == edge else "the support"
            text = (
                f"pinned span {a + b:.6g} mm between {first} at {near:.6g} mm and "
                f"the support at {far:.6g} mm, load {a:.6g} mm from the first"
            )
            return pinned_mm(force, a, b, rigidity), text
    near, last = points[-2:]
    span, beyond = abs(last - near), abs(station - last)
    text = (
        f"overhang {beyond:.6g} mm beyond the support at {last:.6g} mm of a pinned "
        f"span {span:.6g} mm"
    )
    return overhang_mm(force, beyond, span, rigidity), text


def _hanging(
    beam: dict, axis: str, station: float, force: float, down: bool
) -> tuple[float, str]:
    """The plate's own bending (mm) at ``station`` past the vise jaws, in
    series with the part on it, and its description; none between the jaws.

    The plate is held between the jaws, on its parallels, whose own give is
    not modelled; past them it is a cantilever from the jaw side. A downward
    push is carried by the supports under it (:func:`_propped`); lift and
    side load bend the bare cantilever, since a support only pushes up. Load
    along the plate's own length bends nothing.
    """
    plate = beam.get("plate")
    if plate is None or axis == beam["axis"]:
        return 0.0, ""
    low, high = plate["jaws"]
    if low <= station <= high:
        return 0.0, ""
    edge = high if station > high else low
    inertia = section_inertia_mm4(plate["section"], axis)
    props = beam["props"] if down else []
    bending, text = _propped(
        edge, station, props, force, plate["modulus"] * inertia, "jaw side"
    )
    return bending, (
        f", plus the plate {bending:.3g} mm: {text} (plate I {inertia:.6g} mm^4, "
        f"E {plate['modulus'] / 1000:g} GPa ({plate['name']}))"
    )


def _deflection(
    beam: dict, station: float, force: float, rigidity: float, down: bool
) -> tuple[float, str]:
    """Deflection (mm) at ``station`` and the governing span's description.

    ``down`` is a downward push, which the supports under a cantilever's
    overhang carry."""
    low, high = beam["stations"]
    if beam["hold"] == "solid":
        if not low <= station <= high:
            raise CheckError(
                f"station {station:g} mm is off the stated seat {low:g}..{high:g} mm"
            )
        return 0.0, f"solid on {beam['seat']}"
    if beam["hold"] == "cantilever":
        if low <= station <= high:
            return 0.0, f"inside the clamp {low:g}..{high:g} mm"
        edge = high if station > high else low
        props = beam.get("props", []) if down else []
        return _propped(edge, station, props, force, rigidity, "clamp edge")
    span = high - low
    if not low <= station <= high:
        edge = high if station > high else low
        overhang = abs(station - edge)
        text = (
            f"overhang {overhang:.6g} mm beyond the support at {edge:.6g} mm of a "
            f"pinned span {span:.6g} mm"
        )
        return overhang_mm(force, overhang, span, rigidity), text
    a, b = station - low, high - station
    text = (
        f"pinned span {span:.6g} mm between supports at {low:.6g} and "
        f"{high:.6g} mm, load {a:.6g} mm from the first"
    )
    return pinned_mm(force, a, b, rigidity), text


def _tab_give(tabs: dict, axis: str, modulus: float) -> float:
    """One tab's deflection per newton along ``axis`` (mm/N).

    Along its length (across the slot) a tab stretches, L/(E·A). Across it,
    it is a cantilever L from the margin strip, L³/(3EI), plus shear
    1.2·L/(G·A) taken at G = E/3, the least an isotropic material allows
    (Poisson's ratio at most 0.5), since tabs are short.
    """
    section, length = tabs["section"], tabs["length"]
    area = math.prod(section.values())
    if axis not in section:
        return length / (modulus * area)
    inertia = section_inertia_mm4(section, axis)
    return length**3 / (3 * modulus * inertia) + 3.6 * length / (modulus * area)


def _plate_span(
    supports: list[float], station: float, force: float, rigidity: float, name: str
) -> tuple[float, tuple[float, float], str]:
    """Bending (mm), the two supports' load shares and the span's description."""
    if supports[0] <= station <= supports[-1]:
        first, second = next(
            pair for pair in pairwise(supports) if pair[0] <= station <= pair[1]
        )
        span = second - first
        a, b = station - first, second - station
        text = (
            f"pinned span {span:.6g} mm between {name}s at {first:.6g} and "
            f"{second:.6g} mm, load {a:.6g} mm from the first"
        )
        return pinned_mm(force, a, b, rigidity), (b / span, a / span), text
    below = station < supports[0]
    near, far = (supports[0], supports[1]) if below else supports[:-3:-1]
    span, reach = abs(far - near), abs(station - near)
    text = (
        f"overhang {reach:.6g} mm beyond the {name} at {near:.6g} mm of a "
        f"pinned span {span:.6g} mm"
    )
    shares = ((reach + span) / span, reach / span)
    return overhang_mm(force, reach, span, rigidity), shares, text


def _plate_deflection(
    beam: dict,
    axis: str,
    station: float,
    force: float,
    modulus: float,
    kind: str,
    lifts: bool,
):
    """Deflection (mm) of a part on a plate and the governing span's description.

    The plate takes a downward push anywhere on the seat (``lifts`` false:
    drill and plunge thrust, end and face cuts, a downcut's side and slot
    cuts). Lift, and side load
    away from the fence, are held only at the clamp stations: a pinned span
    between the two nearest, or an overhang beyond the end pair (the further
    clamps of a continuous part only stiffen it). A cut-out part is held at
    its tabs instead, which also give: each tab moves by its share of the
    load, and the part moves with them.
    """
    low, high = beam["stations"]
    if axis == _SPINDLE and not lifts:
        if not low <= station <= high:
            raise CheckError(
                f"station {station:g} mm is off the stated seat {low:g}..{high:g} mm"
            )
        return 0.0, f"seated on {beam['seat']}"
    tabs = beam.get("tabs")
    supports = beam["supports"]
    if axis == beam["axis"]:
        give = force / len(supports) * _tab_give(tabs, axis, modulus)
        text = (
            f"{len(supports)} tabs {tabs['length']:g} mm long sharing the force "
            "along the part"
        )
        return give, text
    name = "tab" if tabs else "clamp"
    rigidity = modulus * section_inertia_mm4(beam["section"], axis)
    bending, shares, text = _plate_span(supports, station, force, rigidity, name)
    if tabs:
        give = force * _tab_give(tabs, axis, modulus) * math.hypot(*shares) ** 2
        bending += give
        text += f", {give:.3g} mm of it the tabs giving"
    return bending, text


def _propped_candidates(beam: dict) -> list[float]:
    """Each support under an overhang and each propped span's mid-point:
    where bending between supports peaks along a traverse."""
    if "plate" in beam:
        low, high = beam["plate"]["jaws"]
    elif beam["hold"] == "cantilever":
        low, high = beam["stations"]
    else:
        return []
    props = beam.get("props", [])
    points = []
    for chain in (
        [low, *(p for p in reversed(props) if p < low)],
        [high, *(p for p in props if p > high)],
    ):
        points += chain[1:] + [(a + b) / 2 for a, b in pairwise(chain)]
    return points


def _stations(cut: dict, beam: dict, where: str) -> list[float]:
    """Evaluation points: declared stations, or a traverse's worst candidates.

    Along a traverse, cantilever and overhang bending grow toward its ends and
    pinned-span bending peaks at mid-span, so its ends and any mid-span point
    inside it bound the whole pass. On a plate every clamp or tab station and
    every mid-span inside it is a candidate: tabs give most at a tab. So is
    every support under an overhang and every mid-span it makes.
    """
    declared = {"stations_mm", "traverse_mm"} & cut.keys()
    if len(declared) != 1:
        raise CheckError(
            f"{where}: declare stations_mm (points) or traverse_mm ([start, end] "
            "travel along the beam), exactly one"
        )
    if "traverse_mm" in cut:
        start, end = _span(cut["traverse_mm"], f"{where}.traverse_mm")
        stations = [start, end]
        if beam["hold"] == "between":
            inside = [sum(beam["stations"]) / 2]
        elif beam["hold"] == "plate":
            supports = beam["supports"]
            inside = supports + [(a + b) / 2 for a, b in pairwise(supports)]
        else:
            inside = []
        inside += _propped_candidates(beam)
        if "plate" in beam and "bond" not in beam:
            # The part's bending peaks between its clamps and the plate's
            # grows outward from the jaws: their sum may peak anywhere past
            # them, so each stretch of the pass past the jaws is also
            # sampled. A bonded part bends nothing: the plate's own peaks
            # are the candidates above.
            low, high = beam["plate"]["jaws"]
            for a, b in ((start, min(end, low)), (max(start, high), end)):
                if b > a:
                    inside += [a + (b - a) * i / _SAMPLES for i in range(1, _SAMPLES)]
        stations += [station for station in inside if start < station < end]
        key = "traverse_mm"
    else:
        stations = cut["stations_mm"]
        stations = stations if isinstance(stations, list) else [stations]
        if not stations:
            raise CheckError(f"{where}.stations_mm: expected at least one station")
        key = "stations_mm"
        stations = [_number(station, f"{where}.{key}") for station in stations]
    extent = beam["extent"]
    for station in stations:
        if not extent[0] <= station <= extent[1]:
            raise CheckError(
                f"{where}.{key}: {station:g} mm lies off the part "
                f"{extent[0]:g}..{extent[1]:g} mm"
            )
    return stations


def _finish_after(cuts: list, index: int, finish: object, where: str) -> None:
    """Refuse a finish_cut that is not the next finish cut in the operation.

    The name must be unique among the operation's cuts, so a same-named
    finish elsewhere cannot stand in for a removed or renamed one.
    """
    named = [other for other in cuts if isinstance(other, dict)]
    if sum(other.get("name") == finish for other in named) != 1:
        raise CheckError(
            f"{where}.finish_cut: {finish!r} must name exactly one cut of this "
            "operation"
        )
    following = next(
        (
            other
            for other in cuts[index + 1 :]
            if isinstance(other, dict) and other.get("phase") == "finish"
        ),
        None,
    )
    if following is None or following.get("name") != finish:
        raise CheckError(
            f"{where}.finish_cut: {finish!r} is not the next finish cut after this "
            "rough cut in its operation"
        )


def _limits(
    cut: dict, phase: str, axes: list[str], config: dict, position: tuple, where: str
) -> dict[str, tuple[float, str] | None]:
    """Each loaded axis's limit and its description; None where a rough cut
    passes through the part and no max_deflection_mm applies.

    A rough cut that names the next finish cut in its operation and the stock
    that cut leaves along each loaded axis is compared with that stock instead
    of the rough limit; nothing is inferred from the finish cut or from prose.
    A cut's max_deflection_mm still applies on every axis, "through" included;
    when every loaded axis is "through" and no max_deflection_mm is given the
    declaration compares nothing and is refused (a cut loading no axis, along
    an upright beam, has nothing to compare and passes as before).
    """
    limit = config["milling"][f"{phase}_mm"]
    tighter = None
    if "max_deflection_mm" in cut:
        tighter = _positive(cut["max_deflection_mm"], f"{where}.max_deflection_mm")
    declared = {"finish_cut", "finish_stock_mm"} & cut.keys()
    if not declared:
        if tighter is not None:
            limit = min(limit, tighter)
        return {axis: (limit, f"{phase} limit {limit:g} mm") for axis in axes}
    if phase != "rough":
        raise CheckError(
            f"{where}: only a rough cut declares finish_cut and finish_stock_mm"
        )
    if len(declared) == 1:
        raise CheckError(f"{where}: declare finish_cut with finish_stock_mm")
    finish = cut["finish_cut"]
    _finish_after(*position, finish, where)
    stock = cut["finish_stock_mm"]
    if not isinstance(stock, dict) or stock.keys() != set(axes):
        raise CheckError(
            f"{where}.finish_stock_mm: expected {{ {', '.join(axes)} }}: the stock "
            f'{finish!r} leaves along each loaded axis, or "through" where this '
            "cut passes through the part"
        )
    explicit = None
    if tighter is not None:
        explicit = (tighter, f"max_deflection_mm {tighter:g} mm")
    elif axes and all(stock[axis] == "through" for axis in axes):
        raise CheckError(
            f'{where}.finish_stock_mm: every axis "through" compares nothing; '
            "declare a numeric finish stock or max_deflection_mm"
        )
    limits = {}
    for axis in axes:
        if stock[axis] == "through":
            limits[axis] = explicit
            continue
        amount = _positive(stock[axis], f"{where}.finish_stock_mm.{axis}")
        limits[axis] = (
            amount,
            f"finish stock {amount:g} mm that {finish!r} leaves along {axis}",
        )
        if explicit is not None and tighter < amount:
            limits[axis] = explicit
    return limits


def _bonded_cut(
    cut: dict,
    kind: str,
    beam: dict,
    forces: dict,
    stations: list[float],
    hangs: bool,
    where: str,
) -> None:
    """Refuse a cut whose forces exceed the bond under any declared piece.

    The cross-spindle force shears each piece's whole bonded area. The lift
    of a side or slot cut acts at the piece's edge, where a rigid footing
    carries four times the mean stress (F/A plus the moment of a load at the
    edge of a rectangle), on the piece's lift area. A downward push, a
    downcut tool's helix force included, is taken by the plate. A cut that
    ``hangs`` past the vise jaws on a plate is also judged by its bending, so
    only it may declare deflection limits.
    """
    unused = sorted({"max_deflection_mm", "finish_cut", "finish_stock_mm"} & cut.keys())
    if unused and not hangs:
        raise CheckError(
            f"{where}.{unused[0]}: a bonded part bends nothing; its cut is "
            "compared with the bond's strength, not a deflection limit"
        )
    low, high = beam["stations"]
    for station in stations:
        if not low <= station <= high:
            raise CheckError(
                f"{where}: station {station:g} mm is off the stated seat "
                f"{low:g}..{high:g} mm"
            )
    if kind in _THRUST:
        return
    bond = beam["bond"]
    across, across_text = forces["across"]
    lift, lift_text = forces[_SPINDLE]
    for piece in bond["pieces"]:
        capacity = bond["shear"] * piece["area"]
        if across > capacity:
            raise CheckError(
                f"{where}: {across_text} exceeds the bond under {piece['name']!r}, "
                f"{capacity:.3g} N in shear ({piece['area']:.6g} mm² at the "
                f"{bond['basis']} {bond['shear']:.3g} MPa); {_BASIS_NOTE[bond['basis']]}"
            )
        if not forces["lifts"]:
            continue
        stress = 4 * lift / piece["lift_area"]
        if stress > bond["tensile"]:
            raise CheckError(
                f"{where}: {lift_text} lifts {piece['name']!r} at its edge with "
                f"{stress:.3g} MPa (4 × force over {piece['lift_area']:.6g} mm²), "
                f"over the bond's {bond['basis']} {bond['tensile']:.3g} MPa in "
                f"tension; {_BASIS_NOTE[bond['basis']]}"
            )


def _flute_reach(
    cut: dict,
    kind: str,
    tool: dict | None,
    reach: float | None,
    drilling: str | None,
    where: str,
) -> None:
    """Refuse a cut deeper than the tool's declared flute length or reduced-shank reach.

    Every milling cut (``side``, ``end``, ``face``, ``slot``) must fit its
    single-pass ``axial_doc_mm`` inside ``flute_length_mm`` when the operation
    tool declares one, even on a reduced-shank tool. Any cut may also declare
    its total cut ``depth_mm`` (for multi-level walls/slots or
    ``plunge``/``drill`` cuts); it must be at least ``axial_doc_mm`` on milling
    cuts. Total ``depth_mm`` may use a validated reduced-shank ``reach_mm`` on
    milling cuts (``side``, ``end``, ``face``, ``slot``) and on non-twist-drill
    ``drill``-kind thrust cuts (mill reaming, ``drilling = "none"``); solid
    ``plunge`` cuts and twist drills always check ``depth_mm`` against
    ``flute_length_mm``.
    """
    doc = None
    if kind in _MILLING:
        if "axial_doc_mm" not in cut:
            raise CheckError(f"{where}: missing axial_doc_mm")
        doc = _positive(cut["axial_doc_mm"], f"{where}.axial_doc_mm")
    depth = None
    if "depth_mm" in cut:
        depth = positive_mm(cut["depth_mm"], f"{where}.depth_mm")
        if doc is not None and doc > depth * (1 + FLUTE_REACH_SLACK):
            raise CheckError(
                f"{where}.depth_mm: {depth:.6g} mm is less than "
                f"axial_doc_mm {doc:.6g} mm"
            )
    flutes = (
        float(tool["flute_length_mm"])
        if tool is not None and "flute_length_mm" in tool
        else None
    )
    if doc is not None and flutes is not None:
        flute_reach(doc, flutes, tool["id"], where, "axial cut")
    if depth is None:
        return
    if tool is None:
        raise CheckError(f"{where}.depth_mm: requires a tool declaring flute_length_mm")
    if reach is not None and (
        kind in _MILLING or (kind == "drill" and drilling == "none")
    ):
        tool_reach(depth, reach, tool["id"], where)
        return
    if flutes is None:
        raise CheckError(
            f"{where}.depth_mm: tool {tool['id']!r} flute_length_mm is not declared"
        )
    flute_reach(depth, flutes, tool["id"], where)


def _check_cut(
    cut: dict, beam: dict, operation: dict, context: dict, position: tuple, where: str
) -> None:
    config = context["config"]
    _fields(cut, {"name", "kind", "phase", "cutter_dia_mm"}, _CUT_KEYS, where)
    kind = cut["kind"]
    if kind not in _MILLING + _THRUST:
        raise CheckError(f"{where}.kind: expected {', '.join(_MILLING + _THRUST)}")
    phase = cut["phase"]
    if phase not in ("rough", "finish"):
        raise CheckError(f"{where}.phase: expected rough or finish")
    name = cut.get("material", context["material"])
    if name is None:
        raise CheckError(f"{where}: missing material (or a milling_material)")
    material = config["materials"].get(name) if isinstance(name, str) else None
    if material is None:
        raise CheckError(
            f"{where}.material: {name!r} must select a configured material"
        )
    bonded = "bond" in beam
    tool_id = operation.get("tool")
    tool = context["tools"].get(tool_id) if tool_id is not None else None
    reach = context["reaches"].get(tool_id) if tool_id is not None else None
    drilling = operation.get("drilling")
    if bonded:
        stations = _stations(cut, beam, where)
        cutter = _cutter(cut, kind, operation, where)
        _flute_reach(cut, kind, tool, reach, drilling, where)
        # A bonded part bends nothing of its own, but rides on a plate that
        # may hang past the vise jaws.
        jaws = beam["plate"]["jaws"] if "plate" in beam else None
        hangs = jaws is not None and any(
            not jaws[0] <= station <= jaws[1] for station in stations
        )
        forces = {}
        if kind not in _THRUST or hangs:
            forces = _forces(cut, kind, (name, material), config, cutter, tool, where)
        _bonded_cut(cut, kind, beam, forces, stations, hangs, where)
        if not hangs:
            return
        axes = _axes(beam, kind)
        limits = _limits(cut, phase, axes, config, position, where)
    else:
        axes = _axes(beam, kind)
        # A seat only takes a downward push; every milling cut also loads it
        # across the spindle, and side and slot cuts lift.
        if beam["hold"] == "solid" and kind not in _THRUST:
            raise CheckError(
                f"{where}: a solid seat resists only the downward push of a drill "
                f"or plunge, not a {kind} cut's cross-spindle force or lift; "
                "declare a cantilever or between beam for this cut"
            )
        stations = _stations(cut, beam, where)
        limits = _limits(cut, phase, axes, config, position, where)
        cutter = _cutter(cut, kind, operation, where)
        _flute_reach(cut, kind, tool, reach, drilling, where)
        if not axes:
            # Thrust along an upright beam compresses it; no force is needed.
            return
        forces = _forces(cut, kind, (name, material), config, cutter, tool, where)
    modulus = material["elastic_modulus_gpa"] * 1000
    plate = beam["hold"] == "plate"
    worst = None
    for axis in axes:
        force, component = forces[_SPINDLE if axis == _SPINDLE else "across"]
        # A downward push: drill and plunge thrust, end and face cuts, and a
        # downcut's helix. Only it bears on the supports under an overhang.
        down = axis == _SPINDLE and not forces["lifts"]
        if plate and axis == beam["axis"]:
            inertia = section_inertia_mm4(beam["tabs"]["section"], axis)
        elif "section" in beam:
            inertia = section_inertia_mm4(beam["section"], axis)
        else:
            inertia = 0.0
        for station in stations:
            try:
                if bonded:
                    deflection, span = 0.0, f"bonded to the {beam['seat']}"
                elif plate:
                    deflection, span = _plate_deflection(
                        beam,
                        axis,
                        station,
                        force,
                        modulus,
                        kind,
                        forces["lifts"],
                    )
                else:
                    deflection, span = _deflection(
                        beam, station, force, modulus * inertia, down
                    )
            except CheckError as error:
                raise CheckError(f"{where}: {error}") from error
            bends = deflection > 0
            hanging, text = _hanging(beam, axis, station, force, down)
            deflection += hanging
            span += text
            if not math.isfinite(deflection):
                raise CheckError(f"{where}: numerical range exceeded")
            if limits[axis] is None or deflection <= limits[axis][0]:
                continue
            if worst is None or deflection > worst[0]:
                worst = (deflection, axis, station, span, component, inertia, bends)
    if worst is None:
        return
    deflection, axis, station, span, component, inertia, bends = worst
    # The part's own section and modulus are named only when it bends.
    own = (
        f", I {inertia:.6g} mm^4, E {material['elastic_modulus_gpa']:g} GPa ({name})"
        if bends
        else ""
    )
    raise CheckError(
        f"{where}: estimated bending {deflection:.3g} mm along {axis} exceeds the "
        f"{limits[axis][1]} at station {station:.6g} mm, {span}; "
        f"{component}{own}; static estimate at the cut, not measured error"
    )


def _maker_chip_load(tool: dict | None, material: str) -> float | None:
    """The tool maker's chip load (mm/tooth) for ``material``, if stated."""
    if tool is None:
        return None
    return tool.get("maker_chip_load_mm_per_tooth", {}).get(material)


def _tools(
    plan: LoadedPlan, config: dict
) -> tuple[dict[str, dict], dict[str, float | None]]:
    """Plan tools and their validated reduced-shank reaches by id, with any
    stated helix, axial ratio, axial force direction, flute length,
    reduced-shank reach or maker's chip load validated."""
    tools: dict[str, dict] = {}
    reaches: dict[str, float | None] = {}
    for tool in plan.data.get("tools", []):
        where = f"tool {tool.get('id')!r}"
        if "axial_direction" in tool and tool["axial_direction"] not in _DIRECTIONS:
            raise CheckError(
                f"{where}.axial_direction: expected up, down or none (the flutes' "
                "helix force on the part: upcut, downcut or straight)"
            )
        if tool.get("axial_direction") == "none" and "helix_deg" in tool:
            raise CheckError(
                f"{where}: axial_direction none (straight flutes) contradicts its "
                f"helix_deg {tool['helix_deg']!r}"
            )
        if "axial_ratio" in tool:
            _positive(tool["axial_ratio"], f"{where}.axial_ratio")
        if (
            "helix_deg" in tool
            and _positive(tool["helix_deg"], f"{where}.helix_deg") >= 90
        ):
            raise CheckError(f"{where}.helix_deg: expected an angle below 90°")
        if "flute_length_mm" in tool:
            positive_mm(tool["flute_length_mm"], f"{where}.flute_length_mm")
        reach = reduced_shank_reach(tool, where)
        loads = tool.get("maker_chip_load_mm_per_tooth")
        source = tool.get("maker_chip_load_source")
        if (loads is None) != (source is None):
            raise CheckError(
                f"{where}: maker_chip_load_mm_per_tooth and maker_chip_load_source "
                "each require the other (the maker's figures and where they are "
                "published)"
            )
        if loads is not None:
            if not isinstance(source, str) or not source.strip():
                raise CheckError(f"{where}.maker_chip_load_source: expected text")
            if not isinstance(loads, dict) or not loads:
                raise CheckError(
                    f"{where}.maker_chip_load_mm_per_tooth: expected a table of "
                    "material = mm/tooth"
                )
            for material, load in loads.items():
                if material not in config["materials"]:
                    raise CheckError(
                        f"{where}.maker_chip_load_mm_per_tooth.{material}: must "
                        "name a configured material"
                    )
                _positive(load, f"{where}.maker_chip_load_mm_per_tooth.{material}")
        tool_id = tool.get("id")
        tools[tool_id] = tool
        reaches[tool_id] = reach
    return tools, reaches


def _configured(table: dict, where: str, config: dict) -> None:
    """A plan's, setup's or operation's milling_material, if it sets one,
    is a configured material."""
    material = table.get("milling_material")
    if material is not None and material not in config["materials"]:
        raise CheckError(
            f"{where}: milling_material {material!r} must select a configured material"
        )


def check(plan: LoadedPlan, config: dict) -> None:
    """Refuse missing coverage or excessive bending; emit nothing on a pass."""
    _configured(plan.data, "plan", config)
    tools, reaches = _tools(plan, config)
    context = {"config": config, "tools": tools, "reaches": reaches}
    operation_number = 0
    for index, setup in enumerate(plan.data["setups"], 1):
        where = f"setup {index} ({setup.get('title', 'untitled')})"
        machine = setup.get("machine_kind")
        if machine not in ("lathe", "other"):
            raise CheckError(f"{where}: machine_kind must declare lathe or other")
        numbered = []
        for operation in setup["operations"]:
            operation_number += 10
            numbered.append((f"{where}, Op {operation_number}", operation))
        # Every level's milling_material names a configured material, used or not.
        for table, at in ((setup, where), *((op, at) for at, op in numbered)):
            _configured(table, at, config)
        if machine == "lathe":
            if "beam" in setup or any(
                "milling_cuts" in op or "beam" in op for _, op in numbered
            ):
                raise CheckError(
                    f"{where}: lathe setups take no beam or milling_cuts "
                    "(turning_deflection covers them)"
                )
            continue
        if "beam" not in setup:
            raise CheckError(f'{where}: missing beam (a table, or "other")')
        setup_beam = setup["beam"]
        if setup_beam != "other":
            setup_beam = _beam(setup_beam, plan.shop_data, f"{where}.beam")
            _vise_link(
                setup_beam, setup, where, plan.shop_data, config, f"{where}.beam"
            )
        for op_where, operation in numbered:
            speed = operation.get("speed_kind")
            if "tool" in operation and speed not in ("spindle", "other"):
                raise CheckError(
                    f"{op_where}: speed_kind must declare spindle or other"
                )
            cuts = operation.get("milling_cuts")
            if speed != "spindle":
                if cuts is not None or "beam" in operation:
                    raise CheckError(
                        f"{op_where}: only spindle operations take milling_cuts or beam"
                    )
                continue
            if cuts is None:
                raise CheckError(
                    f'{op_where}: missing milling_cuts (cut tables, or "other" '
                    "when the spindle removes no material)"
                )
            if cuts == "other":
                if "beam" in operation:
                    raise CheckError(f'{op_where}: milling_cuts "other" takes no beam')
                continue
            if not isinstance(cuts, list) or not cuts:
                raise CheckError(
                    f'{op_where}.milling_cuts: expected cut tables or "other"'
                )
            if setup_beam == "other":
                raise CheckError(
                    f'{where}: beam "other" is only for setups that cut nothing '
                    f"with the spindle; {op_where} declares milling_cuts"
                )
            beam = setup_beam
            if "beam" in operation:
                beam = _beam(operation["beam"], plan.shop_data, f"{op_where}.beam")
                _vise_link(
                    beam, setup, where, plan.shop_data, config, f"{op_where}.beam"
                )
            # A cut's own material wins over the operation's milling_material.
            cut_context = {
                **context,
                "material": materials.resolve(
                    "milling_material", plan.data, setup, operation
                ),
            }
            for cut_index, cut in enumerate(cuts, 1):
                if not isinstance(cut, dict):
                    raise CheckError(f"{op_where}, cut {cut_index}: expected a table")
                name = cut.get("name")
                if not isinstance(name, str) or not name.strip():
                    raise CheckError(f"{op_where}, cut {cut_index}: missing name")
                try:
                    _check_cut(
                        cut,
                        beam,
                        operation,
                        cut_context,
                        (cuts, cut_index - 1),
                        f"{op_where}, cut {name!r}",
                    )
                except TurningError as error:
                    raise CheckError(f"{op_where}, cut {name!r}: {error}") from error
                except ArithmeticError as error:
                    raise CheckError(
                        f"{op_where}, cut {name!r}: numerical range exceeded ({error})"
                    ) from error
