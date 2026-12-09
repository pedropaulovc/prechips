"""Lathe workholding: grip capacity, through-bore clearance and unsupported
stick-out per setup."""

from __future__ import annotations

from dataclasses import dataclass
from math import hypot, inf, isclose, isfinite
from typing import TYPE_CHECKING

from prechips import shop
from prechips.checks import CheckError, positive_mm
from prechips.turning import CUT_KINDS, step_sequence

if TYPE_CHECKING:
    from prechips.traveler import LoadedPlan

_REQUIRED = frozenset({"chuck", "stickout_mm", "minimum_diameter_mm", "support"})
_ALLOWED = _REQUIRED | frozenset(
    {
        "grips",
        "grip_diameter_mm",
        "grip_section_mm",
        "stock_diameter_mm",
        "stock_section_mm",
        "packing_mm",
        "load_diameter_mm",
        "rear",
    }
)
_SUPPORTS = ("none", "tailstock", "steady_rest")
# What the chuck jaws grip: the part directly, a round split bush surrounding
# it, or a mandrel / arbor / backing plate / fixture carrying it.
_GRIPS = ("part", "split_bush", "mandrel")
# How far the rear of the held work extends behind the jaws: not past them,
# into the chuck's through-bore, or on through the lathe's spindle bore.
_REARS = ("none", "chuck", "spindle")
# Non-longitudinal active cut kinds that load the workpiece under a step-turned hold.
_ACTIVE_CUT_KINDS = CUT_KINDS - {"longitudinal_turning", "other"}
# Cut kinds incompatible with an engaged tailstock centre.
_TAILSTOCK_BLOCKED_CUT_KINDS = frozenset({"boring", "parting"})
# turning_support.kind -> the lathe_hold.support it implies.
_TURNING_SUPPORT = {
    "chuck_only": "none",
    "tailstock": "tailstock",
    "follower": "tailstock",
}


def setup_label(index: int, setup: dict) -> str:
    return f"setup {index} ({setup.get('title', 'untitled')})"


@dataclass(frozen=True)
class _Round:
    diameter: float

    @property
    def minimum(self) -> float:
        return self.diameter

    @property
    def enclosing(self) -> float:
        return self.diameter


@dataclass(frozen=True)
class _Rect:
    a: float
    b: float
    enclosing: float

    @property
    def minimum(self) -> float:
        return min(self.a, self.b)

    @property
    def pair(self) -> tuple[float, float]:
        return (self.a, self.b)


def _diagonal(a: float, b: float, where: str) -> float:
    value = hypot(a, b)
    if not isfinite(value):
        raise CheckError(f"{where}: numerical range exceeded")
    return value


def _in_range(value: float, low: float, high: float) -> bool:
    return (
        low <= value <= high
        or isclose(value, low, rel_tol=1e-9, abs_tol=1e-9)
        or isclose(value, high, rel_tol=1e-9, abs_tol=1e-9)
    )


def _section(value: object, where: str) -> _Rect:
    """A square or rectangular cross-section [a, b] in mm, both positive."""
    if not isinstance(value, list) or len(value) != 2:
        raise CheckError(f"{where}: expected [a, b] in mm")
    a = positive_mm(value[0], f"{where}[1]")
    b = positive_mm(value[1], f"{where}[2]")
    return _Rect(a, b, _diagonal(a, b, where))


def _parse_stock(value: dict, grips: str, where: str) -> _Round | _Rect:
    has_dia = "stock_diameter_mm" in value
    has_sec = "stock_section_mm" in value
    if has_dia and has_sec:
        raise CheckError(
            f"{where}: declare stock_diameter_mm or stock_section_mm, not both"
        )
    if not has_dia and not has_sec:
        if grips == "split_bush":
            raise CheckError(f"{where}: missing field(s): stock_diameter_mm")
        raise CheckError(f"{where}: declare stock_diameter_mm or stock_section_mm")
    if has_sec:
        if grips == "split_bush":
            raise CheckError(
                f"{where}.stock_section_mm: a split bush holds round stock "
                "(stock_diameter_mm)"
            )
        return _section(value["stock_section_mm"], f"{where}.stock_section_mm")
    return _Round(positive_mm(value["stock_diameter_mm"], f"{where}.stock_diameter_mm"))


def _parse_grip(
    value: dict,
    grips: str,
    stock: _Round | _Rect,
    where: str,
) -> _Round | _Rect:
    has_dia = "grip_diameter_mm" in value
    has_sec = "grip_section_mm" in value
    if has_dia and has_sec:
        raise CheckError(
            f"{where}: declare grip_diameter_mm or grip_section_mm, not both"
        )
    if grips == "split_bush":
        if has_sec:
            raise CheckError(
                f"{where}.grip_section_mm: a split bush is round (grip_diameter_mm)"
            )
        if not has_dia:
            raise CheckError(f"{where}: missing field(s): grip_diameter_mm")
        return _Round(
            positive_mm(value["grip_diameter_mm"], f"{where}.grip_diameter_mm")
        )
    if grips == "mandrel":
        if not has_dia and not has_sec:
            raise CheckError(
                f"{where}: grips mandrel requires grip_diameter_mm or grip_section_mm"
            )
        if has_dia:
            return _Round(
                positive_mm(value["grip_diameter_mm"], f"{where}.grip_diameter_mm")
            )
        return _section(value["grip_section_mm"], f"{where}.grip_section_mm")
    if isinstance(stock, _Round):
        if has_sec:
            raise CheckError(
                f"{where}.grip_section_mm: rectangular grip requires "
                "stock_section_mm or grips = mandrel"
            )
        if not has_dia:
            raise CheckError(f"{where}: missing field(s): grip_diameter_mm")
        return _Round(
            positive_mm(value["grip_diameter_mm"], f"{where}.grip_diameter_mm")
        )
    if has_dia:
        raise CheckError(
            f"{where}.grip_diameter_mm: rectangular stock_section_mm uses "
            "grip_section_mm (or omit it to grip stock_section_mm)"
        )
    if not has_sec:
        return stock
    section = _section(value["grip_section_mm"], f"{where}.grip_section_mm")
    g_low, g_high = sorted(section.pair)
    s_low, s_high = sorted(stock.pair)
    if g_low > s_low or g_high > s_high:
        raise CheckError(
            f"{where}: grip_section_mm {section.a:g} × {section.b:g} mm "
            f"exceeds stock_section_mm {stock.a:g} × {stock.b:g} mm"
        )
    return section


def _grip_swing(grip: _Round | _Rect, packing: float, where: str) -> float:
    if packing == 0.0:
        return grip.enclosing
    if isinstance(grip, _Round):
        swing = grip.diameter + 2 * packing
        if not isfinite(swing):
            raise CheckError(f"{where}.packing_mm: numerical range exceeded")
        return swing
    return _diagonal(
        grip.a + 2 * packing,
        grip.b + 2 * packing,
        f"{where}.packing_mm",
    )


def _swing_label(
    grips: str,
    stock: _Round | _Rect,
    grip: _Round | _Rect,
    grip_swing: float,
    packing: float,
) -> tuple[float, str]:
    swing = max(stock.enclosing, grip_swing)
    if grip_swing > stock.enclosing:
        if grips == "split_bush":
            return swing, f"split-bush swing Ø{swing:g} mm"
        if grips == "mandrel":
            if isinstance(grip, _Rect) and packing == 0.0:
                label = (
                    f"mandrel swing Ø{swing:g} mm ({grip.a:g} × {grip.b:g} mm diagonal)"
                )
                return swing, label
            return swing, f"mandrel swing Ø{swing:g} mm"
        return swing, f"work swing Ø{swing:g} mm"
    if isinstance(stock, _Round):
        return swing, f"stock Ø{swing:g} mm"
    label = f"stock swing Ø{swing:g} mm ({stock.a:g} × {stock.b:g} mm diagonal)"
    return swing, label


def _rear_geometry(
    grips: str,
    stock: _Round | _Rect,
    grip: _Round | _Rect,
) -> tuple[float, str]:
    profile = grip if grips == "mandrel" else stock
    if isinstance(profile, _Round):
        return profile.diameter, f"Ø{profile.diameter:g} mm"
    return (
        profile.enclosing,
        f"Ø{profile.enclosing:g} mm ({profile.a:g} × {profile.b:g} mm diagonal)",
    )


def _check_sizes(
    grips: str,
    stock: _Round | _Rect,
    grip: _Round | _Rect,
    minimum: float,
    where: str,
) -> None:
    if grips == "part":
        if isinstance(stock, _Round):
            largest = max(grip.minimum, minimum)
            if stock.diameter < largest:
                raise CheckError(
                    f"{where}: stock_diameter_mm {stock.diameter:g} "
                    f"mm is smaller than grip or minimum diameter {largest:g} mm"
                )
            return
        if minimum > stock.minimum:
            raise CheckError(
                f"{where}: minimum_diameter_mm {minimum:g} mm exceeds "
                f"the smaller stock flat {stock.minimum:g} mm"
            )
        return
    if grips == "split_bush":
        if minimum >= grip.minimum:
            raise CheckError(
                f"{where}: minimum_diameter_mm {minimum:g} mm must be "
                f"smaller than split-bush grip_diameter_mm {grip.minimum:g} mm"
            )
        if minimum > stock.minimum:
            raise CheckError(
                f"{where}: stock_diameter_mm {stock.minimum:g} mm is smaller "
                f"than minimum_diameter_mm {minimum:g} mm"
            )
        return
    if minimum > stock.minimum:
        raise CheckError(
            f"{where}: minimum_diameter_mm {minimum:g} mm exceeds "
            f"stock size {stock.minimum:g} mm"
        )
    if minimum > grip.minimum:
        raise CheckError(
            f"{where}: minimum_diameter_mm {minimum:g} mm exceeds "
            f"mandrel grip size {grip.minimum:g} mm"
        )


def _parse_load(
    value: dict,
    grips: str,
    stock: _Round | _Rect,
    grip: _Round | _Rect,
    minimum: float,
    support: str,
    where: str,
) -> float:
    load = positive_mm(value["load_diameter_mm"], f"{where}.load_diameter_mm")
    if support != "none":
        raise CheckError(
            f"{where}.load_diameter_mm: a step-turned hold is unsupported (support none)"
        )
    if grips == "split_bush":
        if load >= grip.minimum:
            raise CheckError(
                f"{where}.load_diameter_mm: must be smaller than "
                f"split-bush grip_diameter_mm {grip.minimum:g} mm"
            )
        if stock.minimum >= grip.minimum:
            if load < minimum:
                raise CheckError(
                    f"{where}.load_diameter_mm: expected at least "
                    f"minimum_diameter_mm ({minimum:g} mm) and smaller than "
                    f"split-bush grip_diameter_mm ({grip.minimum:g} mm)"
                )
            return load
        if not minimum <= load <= stock.minimum:
            raise CheckError(
                f"{where}.load_diameter_mm: expected between "
                f"minimum_diameter_mm ({minimum:g} mm) and {stock.minimum:g} mm"
            )
        return load
    upper = min(grip.minimum, stock.minimum) if grips == "mandrel" else stock.minimum
    if not minimum <= load <= upper:
        if grips == "part" and isinstance(stock, _Round):
            raise CheckError(
                f"{where}.load_diameter_mm: expected between "
                "minimum_diameter_mm and stock_diameter_mm"
            )
        raise CheckError(
            f"{where}.load_diameter_mm: expected between "
            f"minimum_diameter_mm ({minimum:g} mm) and {upper:g} mm"
        )
    return load


def hold(shop_data: dict, setup: dict, where: str) -> dict | None:
    """Return a lathe setup's validated hold, or None when not applicable.

    Non-lathe setups and the explicit ``lathe_hold = "other"`` opt-out return
    None; a lathe setup without ``lathe_hold`` is refused. The returned table
    has float numbers, derived swing/rear envelopes, and ``chuck`` resolved to
    its shop workholding record.
    """
    kind = setup.get("machine_kind")
    if kind not in ("lathe", "other"):
        raise CheckError(f"{where}: machine_kind must declare lathe or other")
    if kind == "other":
        if "lathe_hold" in setup:
            raise CheckError(f"{where}: machine_kind other contradicts lathe_hold")
        return None
    if "lathe_hold" not in setup:
        raise CheckError(f"{where}: missing lathe_hold coverage")
    value = setup["lathe_hold"]
    if value == "other":
        return None
    if not isinstance(value, dict):
        raise CheckError(f'{where}.lathe_hold: expected "other" or a table')
    hold_where = f"{where}.lathe_hold"
    unknown = value.keys() - _ALLOWED
    if unknown:
        raise CheckError(
            f"{hold_where}: unknown field(s): {', '.join(sorted(unknown))}"
        )
    missing = _REQUIRED - value.keys()
    if missing:
        raise CheckError(
            f"{hold_where}: missing field(s): {', '.join(sorted(missing))}"
        )
    grips = value.get("grips", "part")
    if grips not in _GRIPS:
        raise CheckError(f"{hold_where}.grips: expected part, split_bush or mandrel")
    rear = value.get("rear", "none")
    if rear not in _REARS:
        raise CheckError(f"{hold_where}.rear: expected none, chuck or spindle")
    support = value["support"]
    if support not in _SUPPORTS:
        raise CheckError(
            f"{hold_where}.support: expected none, tailstock or steady_rest"
        )
    stickout = positive_mm(value["stickout_mm"], f"{hold_where}.stickout_mm")
    minimum = positive_mm(
        value["minimum_diameter_mm"], f"{hold_where}.minimum_diameter_mm"
    )
    stock = _parse_stock(value, grips, hold_where)
    grip = _parse_grip(value, grips, stock, hold_where)
    packing = 0.0
    if "packing_mm" in value:
        if grips == "split_bush":
            raise CheckError(
                f"{hold_where}.packing_mm: packing strips are not used with a split bush"
            )
        packing = positive_mm(value["packing_mm"], f"{hold_where}.packing_mm")
    _check_sizes(grips, stock, grip, minimum, hold_where)
    chuck = shop.record(shop_data, "workholding", value["chuck"], f"{hold_where}.chuck")
    chuck_kind = shop.fact(chuck, "kind")
    if chuck_kind not in ("chuck", "collet"):
        raise CheckError(
            f"{hold_where}.chuck: {chuck['where']} is not a chuck or collet"
        )
    grip_swing = _grip_swing(grip, packing, hold_where)
    swing_diameter, swing_label = _swing_label(
        grips,
        stock,
        grip,
        grip_swing,
        packing,
    )
    rear_diameter, rear_label = _rear_geometry(grips, stock, grip)
    result: dict = {
        "grips": grips,
        "rear": rear,
        "support": support,
        "stickout_mm": stickout,
        "minimum_diameter_mm": minimum,
        "packing_mm": packing,
        "stock_shape": "round" if isinstance(stock, _Round) else "rectangular",
        "grip_shape": "round" if isinstance(grip, _Round) else "rectangular",
        "swing_diameter_mm": swing_diameter,
        "swing_label": swing_label,
        "rear_diameter_mm": rear_diameter,
        "rear_label": rear_label,
        "chuck": chuck,
    }
    if isinstance(stock, _Round):
        result["stock_diameter_mm"] = stock.diameter
    else:
        result["stock_section_mm"] = stock.pair
    if isinstance(grip, _Round):
        result["grip_diameter_mm"] = grip.diameter
    else:
        result["grip_section_mm"] = grip.pair
    if "load_diameter_mm" in value:
        result["load_diameter_mm"] = _parse_load(
            value,
            grips,
            stock,
            grip,
            minimum,
            support,
            hold_where,
        )
    return result


def _number(value: object, where: str) -> float:
    if type(value) in (int, float):
        try:
            number = float(value)
        except OverflowError:  # TOML integers are unbounded
            number = inf
        if isfinite(number):
            return number
    raise CheckError(f"{where}: expected a finite number")


def _turning_load(operation: dict, load: float, chuck_z: float, at: str) -> None:
    """A turning operation under a step-turned hold loads no thinner section.

    A stepped operation names its load section and runs toward the chuck; a
    plain pass is judged at its own model section, the smaller of its end
    and minimum diameters, so a pass over the finished length refuses.
    """
    cuts = operation.get("turning_cuts")
    if not isinstance(cuts, list) or not cuts:
        raise CheckError(f"{at}: missing nonempty turning_cuts")
    step = operation.get("turning_step")
    if step is not None:
        if not isinstance(step, dict):
            raise CheckError(f"{at}.turning_step: expected a table")
        section = positive_mm(
            step.get("load_diameter_mm"), f"{at}.turning_step.load_diameter_mm"
        )
        if section < load:
            raise CheckError(
                f"{at}: turning_step loads Ø{section:g} mm, under the hold's "
                f"Ø{load:g} mm load section"
            )
        problem = step_sequence(cuts, section)
        if problem is not None:
            raise CheckError(f"{at}.{problem}")
    for index, cut in enumerate(cuts, 1):
        if not isinstance(cut, dict):
            raise CheckError(f"{at}, cut {index}: expected a table")
        where = f"{at}, cut {cut.get('name', index)!r}"
        if step is not None:
            start = _number(cut.get("start_z_mm"), f"{where}.start_z_mm")
            end = _number(cut.get("end_z_mm"), f"{where}.end_z_mm")
            if abs(start - chuck_z) <= abs(end - chuck_z):
                raise CheckError(
                    f"{where}: runs away from the chuck, a return pass over the "
                    "step-turned length"
                )
            continue
        section = min(
            positive_mm(cut.get(key), f"{where}.{key}")
            for key in ("end_diameter_mm", "minimum_diameter_mm")
        )
        if section < load:
            raise CheckError(
                f"{where}: a plain pass at Ø{section:g} mm loads less than the "
                f"hold's Ø{load:g} mm load section; turn it in steps toward the "
                "chuck (turning_step)"
            )


def _step_support_chuck_z(setup: dict, operation: dict | None, where: str) -> float:
    """Validate ``chuck_only`` turning_support for a step-turned hold and return chuck_z_mm."""
    support = (
        operation["turning_support"]
        if operation is not None and "turning_support" in operation
        else setup.get("turning_support")
    )
    if not isinstance(support, dict) or support.get("kind") != "chuck_only":
        raise CheckError(
            f"{where}: a step-turned hold (lathe_hold.load_diameter_mm) needs "
            "turning_support chuck_only"
        )
    return _number(support.get("chuck_z_mm"), f"{where}.turning_support.chuck_z_mm")


def _operation_loads(setup: dict, held: dict | None, at: str, first: int) -> None:
    """Refuse a step-turned hold whose operations load a thinner section.

    Under ``lathe_hold.load_diameter_mm`` every operation with a tool states
    the least section between the jaws and its cut (``load_diameter_mm``;
    turning operations through their cuts), so a later cut on the finished
    slender length, such as a chamfer or a single-point thread, refuses.
    """
    load = held.get("load_diameter_mm") if held is not None else None
    setup_has_support = "turning_support" in setup
    if load is not None and setup_has_support:
        _step_support_chuck_z(setup, None, at)
    saw_support = setup_has_support
    for offset, operation in enumerate(setup.get("operations", [])):
        op_at = f"{at}, Op {first + 10 * (offset + 1)}"
        declared = "load_diameter_mm" in operation
        if load is None:
            if declared:
                raise CheckError(
                    f"{op_at}: load_diameter_mm needs a step-turned hold "
                    "(lathe_hold.load_diameter_mm)"
                )
            continue
        if operation.get("cut_kind") == "longitudinal_turning":
            if declared:
                raise CheckError(
                    f"{op_at}: a turning operation states its load section in "
                    "turning_step, not load_diameter_mm"
                )
            sup_where = op_at if "turning_support" in operation else at
            chuck_z = _step_support_chuck_z(setup, operation, sup_where)
            saw_support = True
            _turning_load(operation, load, chuck_z, op_at)
            continue
        if "turning_support" in operation:
            _step_support_chuck_z(setup, operation, op_at)
            saw_support = True
        active_cut = operation.get("cut_kind") in _ACTIVE_CUT_KINDS
        if "tool" not in operation and not active_cut:
            if declared:
                raise CheckError(f"{op_at}: load_diameter_mm without a tool")
            continue
        if not declared:
            raise CheckError(
                f"{op_at}: missing load_diameter_mm, the least section between "
                "the jaws and this operation's cut under a step-turned hold"
            )
        section = positive_mm(
            operation["load_diameter_mm"], f"{op_at}.load_diameter_mm"
        )
        if section < load:
            raise CheckError(
                f"{op_at}: cuts through Ø{section:g} mm, under the hold's "
                f"Ø{load:g} mm load section: the step-turned length would be cut "
                "again"
            )
    if load is not None and not saw_support:
        raise CheckError(
            f"{at}: a step-turned hold (lathe_hold.load_diameter_mm) needs "
            "turning_support chuck_only"
        )


def _check_grip(held: dict, at: str) -> None:
    chuck = held["chuck"]
    chuck_kind = shop.fact(chuck, "kind")
    grips = held["grips"]
    packing = held["packing_mm"]
    prefix = {
        "part": "grip",
        "split_bush": "split-bush grip",
        "mandrel": "mandrel grip",
    }[grips]
    if held["grip_shape"] == "round":
        grip = held["grip_diameter_mm"]
        if chuck_kind == "collet":
            if packing > 0:
                raise CheckError(
                    f"{at}: packing strips cannot be used in collet {chuck['where']}"
                )
            sizes = shop.fact(chuck, "grip_sizes_mm")
            if not any(abs(grip - size) <= 1e-6 for size in sizes):
                listed = ", ".join(f"{size:g}" for size in sizes)
                raise CheckError(
                    f"{at}: {prefix} Ø{grip:g} mm is not a {chuck['where']} size "
                    f"({listed} mm)"
                )
            return
        low, high = shop.fact(chuck, "grip_range_mm")
        effective = grip + 2 * packing
        if not _in_range(effective, low, high):
            if packing > 0:
                raise CheckError(
                    f"{at}: {prefix} Ø{effective:g} mm (Ø{grip:g} mm with "
                    f"{packing:g} mm packing) is outside {chuck['where']} grip "
                    f"range {low:g}–{high:g} mm"
                )
            raise CheckError(
                f"{at}: {prefix} Ø{grip:g} mm is outside {chuck['where']} grip "
                f"range {low:g}–{high:g} mm"
            )
        return

    ga, gb = held["grip_section_mm"]
    if chuck_kind == "collet":
        raise CheckError(
            f"{at}: non-round {prefix} {ga:g} × {gb:g} mm cannot be held in "
            f"collet {chuck['where']}"
        )
    jaws = chuck.get("jaws")
    square = isclose(ga, gb, rel_tol=0.0, abs_tol=1e-6)
    if jaws is None:
        needed = (
            '"four_independent" or "four_scroll"' if square else '"four_independent"'
        )
        raise CheckError(
            f"{at}: non-round {prefix} {ga:g} × {gb:g} mm requires "
            f"{chuck['where']} to declare jaws = {needed}"
        )
    if jaws == "three_scroll":
        raise CheckError(
            f"{at}: non-round {prefix} {ga:g} × {gb:g} mm cannot be held in "
            f"three_scroll chuck {chuck['where']}"
        )
    if jaws == "four_scroll" and not square:
        raise CheckError(
            f"{at}: rectangular {prefix} {ga:g} × {gb:g} mm requires "
            f"four_independent jaws, not four_scroll ({chuck['where']})"
        )
    low, high = shop.fact(chuck, "grip_range_mm")
    eff_a, eff_b = ga + 2 * packing, gb + 2 * packing
    if not (_in_range(eff_a, low, high) and _in_range(eff_b, low, high)):
        if packing > 0:
            raise CheckError(
                f"{at}: {prefix} {eff_a:g} × {eff_b:g} mm ({ga:g} × {gb:g} mm "
                f"with {packing:g} mm packing) is outside {chuck['where']} grip "
                f"range {low:g}–{high:g} mm"
            )
        raise CheckError(
            f"{at}: {prefix} {ga:g} × {gb:g} mm is outside {chuck['where']} "
            f"grip range {low:g}–{high:g} mm"
        )


def _check_rear_chuck(held: dict, at: str) -> None:
    rear = held["rear"]
    if rear == "none":
        return
    chuck = held["chuck"]
    if rear == "spindle" and "through_bore_mm" not in chuck:
        return
    bore = shop.fact(chuck, "through_bore_mm")
    if held["rear_diameter_mm"] > bore:
        raise CheckError(
            f"{at}: rear enclosing {held['rear_label']} exceeds {chuck['where']} "
            f"through-bore {bore:g} mm"
        )


def check(plan: LoadedPlan) -> None:
    operation_number = 0
    for index, setup in enumerate(plan.data["setups"], 1):
        at = setup_label(index, setup)
        first = operation_number
        operation_number += 10 * len(setup.get("operations", []))
        held = hold(plan.shop_data, setup, at)
        _operation_loads(setup, held, at, first)
        if held is None:
            continue
        _check_grip(held, at)
        _check_rear_chuck(held, at)
        turning = setup.get("turning_support")
        implied = (
            _TURNING_SUPPORT.get(turning.get("kind"))
            if isinstance(turning, dict)
            else None
        )
        if implied is not None and implied != held["support"]:
            raise CheckError(
                f"{at}: lathe_hold.support {held['support']} contradicts "
                f"turning_support.kind {turning['kind']}"
            )
        operations = setup.get("operations", [])
        op_supports: list[str] = []
        for offset, operation in enumerate(operations):
            op_at = f"{at}, Op {first + 10 * (offset + 1)}"
            op_turning = operation.get("turning_support")
            op_implied = (
                _TURNING_SUPPORT.get(op_turning.get("kind"))
                if isinstance(op_turning, dict)
                else None
            )
            if op_implied is not None:
                op_supports.append(op_implied)
                if op_implied != "none" and op_implied != held["support"]:
                    raise CheckError(
                        f"{op_at}: lathe_hold.support {held['support']} contradicts "
                        f"operation turning_support.kind {op_turning['kind']}"
                    )
            cut_kind = operation.get("cut_kind")
            if (
                held["support"] == "tailstock"
                and cut_kind in _TAILSTOCK_BLOCKED_CUT_KINDS
                and op_implied != "none"
            ):
                raise CheckError(
                    f"{op_at}: {cut_kind} contradicts lathe_hold.support tailstock; "
                    "withdraw the tailstock and declare operation turning_support "
                    "chuck_only"
                )
        all_ops_chuck_only = (
            bool(operations)
            and len(op_supports) == len(operations)
            and all(kind == "none" for kind in op_supports)
        )
        only_chuck_only_without_setup = (
            implied is None
            and bool(op_supports)
            and all(kind == "none" for kind in op_supports)
        )
        if held["support"] != "none" and (
            all_ops_chuck_only or only_chuck_only_without_setup
        ):
            raise CheckError(
                f"{at}: lathe_hold.support {held['support']} contradicts "
                "operations declaring only turning_support chuck_only"
            )
        if held["support"] != "none":
            continue
        ratio = shop.limit(plan.shop_data, "stickout_ld_max")
        if "load_diameter_mm" in held:
            load = held["load_diameter_mm"]
            allowed = ratio * load
            stickout = held["stickout_mm"]
            if stickout > allowed:
                raise CheckError(
                    f"{at}: unsupported stickout {stickout:g} mm exceeds "
                    f"{ratio:g} × Ø{load:g} = {allowed:g} mm (the step-turned "
                    "hold's load section)"
                )
            continue
        minimum = held["minimum_diameter_mm"]
        allowed = ratio * minimum
        stickout = held["stickout_mm"]
        if stickout > allowed:
            raise CheckError(
                f"{at}: unsupported stickout {stickout:g} mm exceeds "
                f"{ratio:g} × Ø{minimum:g} = {allowed:g} mm"
            )
