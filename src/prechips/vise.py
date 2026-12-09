"""Milling-vise holding: opening, seating, grip depth, engagement and
squaring contact per hold."""

from __future__ import annotations

from math import isclose, isfinite, sqrt
from typing import TYPE_CHECKING

from prechips import lathe, shop
from prechips.checks import CheckError

if TYPE_CHECKING:
    from prechips.traveler import LoadedPlan

_POSITIVE = ("across_jaws_mm", "along_jaws_mm", "part_height_mm")
_NON_NEGATIVE = ("parallel_height_mm",)
_CHOICES = {
    "jaw_offset": ("centred", "balanced"),
    "fixed_jaw_face": ("machined", "as_bought", "sawn"),
    "moving_jaw_face": ("machined", "as_bought", "sawn"),
    "moving_jaw_contact": ("flat", "rod"),
}
_BALANCE = ("twin_part", "spacer")
# What the jaws grip: the part, a fixture plate the part is clamped or bonded
# to, or a fixture (such as a V-block or setup blocks) that carries or
# sandwiches the part; the hold's sizes and faces are what the jaws grip.
_GRIPS = ("part", "plate", "fixture")
# How the held piece seats on the parallels (or bed): flat on its bottom face,
# or a regular hex bar lying corner-up on the inner top edges of two equal
# parallels (one against each jaw), gripped across its two vertical flats.
_SEATINGS = ("flat", "hex_corner")
# What a machined fixed-jaw face's square rests on when the moving jaw bears
# flat on an as-bought face: the stock as bought, with the stated reason the
# cut need not be square to that face beyond what the stock holds.
_SQUARE_BASES = ("stock",)
_FIELDS = {"vise", "overhang_mm", *_POSITIVE, *_NON_NEGATIVE, *_CHOICES}
_OPTIONAL = {"grips", "seating", "square_basis", "square_basis_reason"}
# Authored overhangs are rounded to 0.01 mm; their sum with the gripped length
# may differ from along_jaws_mm by that much without contradicting it.
ROUNDING_MM = 0.01


def _number(value: object, where: str) -> float:
    if type(value) in (int, float):
        try:
            number = float(value)
        except OverflowError:  # TOML integers are unbounded
            raise CheckError(f"{where}: expected a finite number") from None
        if isfinite(number):
            return number
    raise CheckError(f"{where}: expected a finite number")


def _positive(value: object, where: str) -> float:
    number = _number(value, where)
    if number <= 0:
        raise CheckError(f"{where}: expected a positive number")
    return number


def _limit(shop_data: dict, key: str, at: str) -> float:
    limits = shop_data.get("limits")
    if isinstance(limits, dict) and key in limits:
        return shop.limit(shop_data, key)  # a bad value is a shop error
    try:
        return shop.limit(shop_data, key)
    except CheckError as error:
        raise CheckError(f"{at} needs {error}") from None


def _square_basis(value: dict, where: str) -> str | None:
    """The hold's declared squareness basis, or None when it declares none."""
    if "square_basis" not in value:
        if "square_basis_reason" in value:
            raise CheckError(f"{where}.square_basis_reason: needs square_basis")
        return None
    if value["square_basis"] not in _SQUARE_BASES:
        raise CheckError(f"{where}.square_basis: expected {' or '.join(_SQUARE_BASES)}")
    reason = value.get("square_basis_reason")
    if not isinstance(reason, str) or not reason.strip():
        raise CheckError(
            f"{where}.square_basis_reason: expected the stated justification"
        )
    return value["square_basis"]


def hold(shop_data: dict, value: object, where: str) -> dict:
    """One validated vise hold table; ``where`` names the table itself."""
    if not isinstance(value, dict):
        raise CheckError(f"{where}: expected a table")
    grips = value.get("grips", "part")
    if grips not in _GRIPS:
        raise CheckError(f"{where}.grips: expected part, plate or fixture")
    seating = value.get("seating", "flat")
    if seating not in _SEATINGS:
        raise CheckError(f"{where}.seating: expected {' or '.join(_SEATINGS)}")
    if grips == "plate" and seating != "flat":
        raise CheckError(f"{where}.seating: a fixture plate seats flat, not {seating}")
    fields = set(_FIELDS)
    if value.get("jaw_offset") == "balanced":
        fields.add("balance")
    if seating == "hex_corner":
        fields.add("parallel_thickness_mm")
    unknown = value.keys() - fields - _OPTIONAL
    if unknown:
        raise CheckError(f"{where}: unknown field(s): {', '.join(sorted(unknown))}")
    missing = fields - value.keys()
    if missing:
        raise CheckError(f"{where}: missing field(s): {', '.join(sorted(missing))}")
    held = {"grips": grips, "seating": seating}
    for key in _POSITIVE:
        held[key] = _positive(value[key], f"{where}.{key}")
    for key in _NON_NEGATIVE:
        held[key] = _number(value[key], f"{where}.{key}")
        if held[key] < 0:
            raise CheckError(f"{where}.{key}: must not be negative")
    if seating == "hex_corner":
        if held["parallel_height_mm"] <= 0:
            raise CheckError(
                f"{where}.parallel_height_mm: hex_corner seating requires "
                "parallels above the vise bed"
            )
        held["parallel_thickness_mm"] = _positive(
            value["parallel_thickness_mm"], f"{where}.parallel_thickness_mm"
        )
    overhang = value["overhang_mm"]
    if not isinstance(overhang, list) or len(overhang) != 2:
        raise CheckError(f"{where}.overhang_mm: expected [left, right]")
    if overhang.count("rest") > 1:
        raise CheckError(f'{where}.overhang_mm: at most one side may be "rest"')
    held["overhang_mm"] = [
        None if item == "rest" else _number(item, f"{where}.overhang_mm[{side}]")
        for side, item in zip(("left", "right"), overhang)
    ]
    for key, choices in _CHOICES.items():
        if value[key] not in choices:
            raise CheckError(f"{where}.{key}: expected {' or '.join(choices)}")
        held[key] = value[key]
    if "balance" in fields:
        if value["balance"] not in _BALANCE:
            raise CheckError(f"{where}.balance: expected {' or '.join(_BALANCE)}")
        held["balance"] = value["balance"]
    held["square_basis"] = _square_basis(value, where)
    held["vise"] = shop.record(shop_data, "workholding", value["vise"], f"{where}.vise")
    if shop.fact(held["vise"], "kind") != "vise":
        raise CheckError(f"{where}.vise: {held['vise']['where']} is not a vise")
    return held


def holds(shop_data: dict, setup: dict, where: str) -> list[dict]:
    """Return a setup's validated vise holds; none for lathes and ``"other"``.

    Every non-lathe setup declares ``vise_hold``: ``"other"`` (no milling vise),
    one hold table, or an array of tables for a setup that re-grips the part.
    """
    if setup.get("machine_kind") not in {"lathe", "other"}:
        raise CheckError(f"{where}: machine_kind must declare lathe or other")
    if setup.get("machine_kind") == "lathe":
        if "vise_hold" in setup:
            raise CheckError(f"{where}: lathe setups use lathe_hold, not vise_hold")
        return []
    if "vise_hold" not in setup:
        raise CheckError(f"{where}: missing vise_hold coverage")
    if setup["vise_hold"] == "other":
        return []
    return [hold(shop_data, value, at) for value, at in entries(setup, where)]


def entries(setup: dict, where: str) -> list[tuple[object, str]]:
    """A milling-vise setup's hold tables, unvalidated, each with its path.

    ``where`` names the setup; a single table is ``vise_hold``, an array's
    items ``vise_hold[N]`` from 1.
    """
    value = setup["vise_hold"]
    if isinstance(value, dict):
        return [(value, f"{where}.vise_hold")]
    if isinstance(value, list) and value:
        return [
            (item, f"{where}.vise_hold[{index}]") for index, item in enumerate(value, 1)
        ]
    raise CheckError(f'{where}.vise_hold: expected "other", a table or an array')


def overhangs(held: dict, at: str) -> tuple[float, float]:
    """Left and right overhang (mm) past the jaw sides, ``"rest"`` resolved.

    Along the jaws from the left jaw side the part spans [-left, width + right];
    a negative overhang is the part end's inset from that jaw side.
    """
    vise = held["vise"]
    width = shop.fact(vise, "jaw_width_mm")
    left, right = held["overhang_mm"]
    along = held["along_jaws_mm"]
    if left is None:
        return along - width - right, right
    if right is None:
        return left, along - width - left
    if abs(width + left + right - along) > ROUNDING_MM:
        raise CheckError(
            f"{at}: overhangs {left:g} + {right:g} mm and {vise['where']} jaw width "
            f"{width:g} mm contradict {along:g} mm along the jaws"
        )
    return left, right


def jaw_above_parallels(held: dict, at: str) -> tuple[float, float]:
    """Vise jaw height and parallel height (mm), with the parallels below the jaws."""
    vise = held["vise"]
    jaw = shop.fact(vise, "jaw_height_mm")
    parallel = held["parallel_height_mm"]
    if parallel >= jaw:
        raise CheckError(
            f"{at}: parallels {parallel:g} mm are not below "
            f"{vise['where']} jaw height {jaw:g} mm"
        )
    return jaw, parallel


def _grip(held: dict, at: str) -> tuple[float, float, bool]:
    """Gripped vertical contact (mm), total held height (mm) and whether the
    top stands out above the jaws."""
    if held["seating"] == "flat":
        jaw, parallel = jaw_above_parallels(held, at)
        height = held["part_height_mm"]
        return min(height, jaw - parallel), height, height > jaw - parallel

    # Regular hex bar lying corner-up on the inner top edges of two equal
    # parallels, one against each jaw, gripped on its two vertical flats.
    name = held["vise"]["where"]
    across = held["across_jaws_mm"]
    height = held["part_height_mm"]
    thick = held["parallel_thickness_mm"]
    flat_height = across / sqrt(3)
    ac = 2 * flat_height
    if abs(height - ac) > ROUNDING_MM:
        raise CheckError(
            f"{at}: part_height_mm {height:g} mm contradicts {across:g} mm across "
            f"flats (regular hex across corners is {ac:g} mm)"
        )
    gap = across - 2 * thick
    if gap <= 0 or isclose(2 * thick, across, rel_tol=1e-9, abs_tol=0.0):
        raise CheckError(
            f"{at}: two {thick:g} mm parallels leave no gap between the jaws "
            f"({across:g} mm across flats) for the lower corner"
        )
    jaw, parallel = jaw_above_parallels(held, at)
    drop = gap / (2 * sqrt(3))
    if parallel <= drop or isclose(parallel, drop, rel_tol=1e-9, abs_tol=0.0):
        raise CheckError(
            f"{at}: lower corner drops {drop:g} mm below parallels {parallel:g} mm "
            f"(gap {gap:g} mm) and does not clear the vise bed"
        )
    rise = thick / sqrt(3)
    flat_bottom = parallel + rise
    if flat_bottom >= jaw or isclose(flat_bottom, jaw, rel_tol=1e-9, abs_tol=0.0):
        raise CheckError(
            f"{at}: hex vertical flats start at {flat_bottom:g} mm "
            f"(parallels {parallel:g} mm + {rise:g} mm), not below {name} jaw "
            f"height {jaw:g} mm"
        )
    grip = min(flat_height, jaw - flat_bottom)
    top = parallel + ac - drop
    return grip, ac, top > jaw and not isclose(top, jaw, rel_tol=1e-9, abs_tol=0.0)


def _check(shop_data: dict, held: dict, at: str) -> None:
    vise = held["vise"]
    name = vise["where"]
    grips = held["grips"]
    across = held["across_jaws_mm"]
    opening = shop.fact(vise, "opening_mm")
    if across > opening:
        raise CheckError(
            f"{at}: {across:g} mm across the jaws exceeds {name} opening {opening:g} mm"
        )
    grip, height, stands_out = _grip(held, at)
    minimum = _limit(shop_data, "vise_grip_min_mm", f"{at}: grip depth {grip:g} mm")
    # The minimum guards a part standing out of the jaws; a part gripped over
    # its full height (top at or below the jaw top) is fully held (Pedro
    # 2026-11-16).
    if grip < minimum and stands_out:
        raise CheckError(
            f"{at}: grip depth {grip:g} mm is below vise_grip_min_mm {minimum:g} mm"
        )
    fraction = _limit(
        shop_data, "vise_grip_fraction_min", f"{at}: grip depth {grip:g} mm"
    )
    if grip < fraction * height:
        what = "hex height" if held["seating"] == "hex_corner" else f"{grips} height"
        raise CheckError(
            f"{at}: grip depth {grip:g} mm is below vise_grip_fraction_min "
            f"{fraction:g} × {what} {height:g} = {fraction * height:g} mm"
        )
    # Along the jaws from the left jaw side: the held piece spans [-left, width + right].
    width = shop.fact(vise, "jaw_width_mm")
    left, right = overhangs(held, at)
    start, end = max(0.0, -left), min(width, width + right)
    if end <= start:
        raise CheckError(f"{at}: the {grips} does not reach between the jaws")
    centre = width / 2
    if held["jaw_offset"] == "centred":
        off = abs((start + end) / 2 - centre)
        fraction = _limit(
            shop_data, "vise_centre_fraction_max", f"{at}: a centred hold"
        )
        if off > fraction * centre:
            raise CheckError(
                f"{at}: gripped {start:g}–{end:g} mm along the jaws is centred "
                f"{off:g} mm off the jaw centre, over vise_centre_fraction_max "
                f"{fraction:g} × jaw width {width:g} / 2 = {fraction * centre:g} mm; "
                f"centre the {grips} or declare it balanced"
            )
    # A twin part sits mirrored at the other jaw end; both fit only when this
    # held piece lies wholly on one side of the jaw centre.
    if held.get("balance") == "twin_part" and -left < centre < width + right:
        raise CheckError(
            f"{at}: the {grips} spans {-left:g}–{width + right:g} mm along the jaws, "
            f"across the jaw centre {centre:g} mm, so no twin fits at the other end"
        )
    fixed, moving = held["fixed_jaw_face"], held["moving_jaw_face"]
    if fixed == "sawn":
        raise CheckError(f"{at}: a sawn face must not seat against the fixed jaw")
    rod = held["moving_jaw_contact"] == "rod"
    if fixed != "machined" or moving == "machined" or rod:
        if held["square_basis"] is not None:
            raise CheckError(
                f"{at}: square_basis declares the stock as bought only for a machined "
                "fixed-jaw face against an as-bought moving-jaw face held flat"
            )
        return
    # Only an as-bought face carries the stock's own flatness and parallelism.
    if moving == "as_bought" and held["square_basis"] is not None:
        return
    waiver = (
        ", or square_basis = stock with its reason" if moving == "as_bought" else ""
    )
    raise CheckError(
        f"{at}: fixed-jaw face machined, moving-jaw face {moving} needs "
        f"moving_jaw_contact = rod{waiver}"
    )


def check(plan: LoadedPlan) -> None:
    for index, setup in enumerate(plan.data["setups"], 1):
        at = lathe.setup_label(index, setup)
        found = holds(plan.shop_data, setup, at)
        for number, held in enumerate(found, 1):
            _check(
                plan.shop_data, held, at if len(found) == 1 else f"{at} hold {number}"
            )
