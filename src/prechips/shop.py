"""Shared shop records read by declared-input checks.

Values are used as authored: the shop file is the source for machine,
workholding, gauge and bond facts, and only records a plan actually references
are validated.
"""

from itertools import pairwise
from math import isclose, isfinite

from prechips.checks import CheckError


def _as_finite(value: object) -> float | None:
    if type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if isfinite(number) else None


def _positive(value: object, where: str) -> float:
    number = _as_finite(value)
    if number is None or number <= 0:
        raise CheckError(f"{where}: expected a positive number")
    return number


def _nonnegative(value: object, where: str) -> float:
    number = _as_finite(value)
    if number is None or number < 0:
        raise CheckError(f"{where}: expected a nonnegative number")
    return number


def _angle_positive(value: object, where: str) -> float:
    number = _positive(value, where)
    if number > 360:
        raise CheckError(f"{where}: expected an angle up to 360 deg")
    return number


def _fraction(value: object, where: str) -> float:
    if type(value) not in (int, float) or not 0 < value <= 1:
        raise CheckError(f"{where}: expected a fraction above 0, at most 1")
    return float(value)


def _count(value: object, where: str) -> int:
    if type(value) is not int or value < 1:
        raise CheckError(f"{where}: expected a positive integer")
    return value


def _pair(value: object, where: str) -> tuple[float, float]:
    if not isinstance(value, list) or len(value) != 2:
        raise CheckError(f"{where}: expected [low, high]")
    low, high = _as_finite(value[0]), _as_finite(value[1])
    if low is None or high is None:
        raise CheckError(f"{where}: expected two finite numbers")
    if low < 0 or low > high:
        raise CheckError(f"{where}: expected 0 <= low <= high")
    return low, high


def _angle_pair(value: object, where: str) -> tuple[float, float]:
    low, high = _pair(value, where)
    if high > 360:
        raise CheckError(f"{where}: expected 0 <= low <= high <= 360")
    return low, high


def _ranges(value: object, where: str) -> list[tuple[float, float]]:
    if not isinstance(value, list) or not value:
        raise CheckError(f"{where}: expected a nonempty array of [low, high]")
    ranges = [_pair(item, f"{where}[{index}]") for index, item in enumerate(value, 1)]
    if any(later[0] < earlier[1] for earlier, later in pairwise(ranges)):
        raise CheckError(f"{where}: expected ascending ranges")
    return ranges


def _sizes(value: object, where: str) -> list[float]:
    if not isinstance(value, list) or not value:
        raise CheckError(f"{where}: expected a nonempty array of sizes")
    return [_positive(item, f"{where}[{index}]") for index, item in enumerate(value, 1)]


def _angle_sizes(value: object, where: str) -> list[float]:
    if not isinstance(value, list) or not value:
        raise CheckError(f"{where}: expected a nonempty array of sizes")
    return [
        _angle_positive(item, f"{where}[{index}]")
        for index, item in enumerate(value, 1)
    ]


def _axes(value: object, where: str) -> dict[str, float]:
    if not isinstance(value, dict) or value.keys() != {"x", "y", "z"}:
        raise CheckError(f"{where}: expected x, y and z")
    return {axis: _positive(item, f"{where}.{axis}") for axis, item in value.items()}


def _plates(value: object, where: str) -> dict[str, list[int]]:
    if not isinstance(value, dict) or not value:
        raise CheckError(f"{where}: expected named hole-circle lists")
    plates = {}
    for name, circles in value.items():
        if not isinstance(circles, list) or not circles:
            raise CheckError(f"{where}.{name}: expected a nonempty array of counts")
        plates[name] = [
            _count(item, f"{where}.{name}[{index}]")
            for index, item in enumerate(circles, 1)
        ]
    return plates


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CheckError(f"{where}: expected nonempty text")
    return value


def _texts(value: object, where: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise CheckError(f"{where}: expected a nonempty array of text")
    return [_text(item, f"{where}[{index}]") for index, item in enumerate(value, 1)]


def _feed_chart(value: object, where: str) -> list[dict]:
    """Rows of a lathe's feed chart: the motion, its feed per revolution and
    the selection that gives it, in the operator's words."""
    if not isinstance(value, list) or not value:
        raise CheckError(f"{where}: expected a nonempty array of feeds")
    rows = []
    for index, row in enumerate(value, 1):
        row_where = f"{where}[{index}]"
        if not isinstance(row, dict) or row.keys() != {
            "motion",
            "feed_mm_rev",
            "setting",
        }:
            raise CheckError(f"{row_where}: expected motion, feed_mm_rev and setting")
        motion = _MOTION(row["motion"], f"{row_where}.motion")
        feed = _positive(row["feed_mm_rev"], f"{row_where}.feed_mm_rev")
        if any(
            other["motion"] == motion and isclose(other["feed_mm_rev"], feed)
            for other in rows
        ):
            raise CheckError(f"{row_where}: a second {motion} row at {feed:g} mm/rev")
        rows.append(
            {
                "motion": motion,
                "feed_mm_rev": feed,
                "setting": _text(row["setting"], f"{row_where}.setting"),
            }
        )
    return rows


# A thread chart row's lead: threads per inch, or a metric pitch.
THREAD_LEADS = ("tpi", "pitch_mm")


def _thread_chart(value: object, where: str) -> list[dict]:
    """Rows of a lathe's thread chart: one lead, threads per inch or a metric
    pitch, and the selection that cuts it, in the operator's words."""
    if not isinstance(value, list) or not value:
        raise CheckError(f"{where}: expected a nonempty array of threads")
    rows = []
    for index, row in enumerate(value, 1):
        row_where = f"{where}[{index}]"
        leads = row.keys() - {"setting"} if isinstance(row, dict) else set()
        if (
            not isinstance(row, dict)
            or "setting" not in row
            or len(leads) != 1
            or not leads <= set(THREAD_LEADS)
        ):
            raise CheckError(f"{row_where}: expected tpi or pitch_mm, and setting")
        (lead,) = leads
        size = _positive(row[lead], f"{row_where}.{lead}")
        if any(other["lead"] == lead and isclose(other[lead], size) for other in rows):
            raise CheckError(f"{row_where}: a second row at {lead} {size:g}")
        rows.append(
            {
                "lead": lead,
                lead: size,
                "setting": _text(row["setting"], f"{row_where}.setting"),
            }
        )
    return rows


def _choice(*choices: str):
    def validate(value: object, where: str) -> str:
        if value not in choices:
            raise CheckError(f"{where}: expected {' or '.join(choices)}")
        return value

    return validate


# A lathe's power-feed motions: along the bed, or across it.
_MOTION = _choice("longitudinal", "cross")


# Ownership of a shop item: tools, gauges, workholding, bonds and stock may
# record it ("to_make": a shop-made item not yet made). Absent means not recorded.
STATUSES = ("on_hand", "not_received", "to_order", "to_make")

# Optional gauge classification: linear (default when range_mm/resolution_mm or
# sizes_mm is declared), angular (*_deg), radius (mm leaves/range), or go_nogo
# (fixed attribute or discrete-size limit gauge).
GAUGE_KINDS = ("linear", "angular", "radius", "go_nogo")
_GAUGE_LINEAR_SCALE = frozenset({"range_mm", "resolution_mm"})
_GAUGE_ANGULAR_SCALE = frozenset({"range_deg", "resolution_deg"})
_GAUGE_LINEAR_FIELDS = _GAUGE_LINEAR_SCALE | {"sizes_mm"}
_GAUGE_ANGULAR_FIELDS = _GAUGE_ANGULAR_SCALE | {"sizes_deg"}

# A shop bond record's strength basis: data-sheet strengths derated by a
# fraction, or shop-accepted strengths naming who accepted them.
_BOND_BASIS = frozenset({"derating", "accepted_by"})

_RECORDS = {
    "machines": {
        "kind": _choice("mill", "lathe", "dividing_head"),
        "rpm_ranges": _ranges,
        "rpm_range_settings": _texts,
        "feed_chart": _feed_chart,
        "feed_chart_fallback": _text,
        "thread_chart": _thread_chart,
        "travel_mm": _axes,
        "spindle_to_table_mm": _pair,
        "swing_over_bed_mm": _positive,
        "swing_over_cross_slide_mm": _positive,
        "between_centres_mm": _positive,
        "spindle_bore_mm": _positive,
        "worm_ratio": _count,
        "plate_holes": _plates,
        "direct_index_positions": _count,
    },
    "workholding": {
        "kind": _choice("chuck", "collet", "vise"),
        "jaws": _choice("three_scroll", "four_scroll", "four_independent"),
        "grip_range_mm": _pair,
        "grip_sizes_mm": _sizes,
        "through_bore_mm": _positive,
        "body_diameter_mm": _positive,
        "body_length_mm": _positive,
        "jaw_width_mm": _positive,
        "jaw_height_mm": _positive,
        "opening_mm": _positive,
        "bed_height_mm": _positive,
        "status": _choice(*STATUSES),
    },
    "gauges": {
        "kind": _choice(*GAUGE_KINDS),
        "range_mm": _pair,
        "resolution_mm": _positive,
        "sizes_mm": _sizes,
        "range_deg": _angle_pair,
        "resolution_deg": _angle_positive,
        "sizes_deg": _angle_sizes,
        "status": _choice(*STATUSES),
    },
    "bonds": {
        "name": _text,
        "description": _text,
        "shear_mpa": _positive,
        "tensile_mpa": _positive,
        "derating": _fraction,
        "accepted_by": _text,
        "thickness_mm": _nonnegative,
        "thickness_min_mm": _nonnegative,
        "thickness_max_mm": _nonnegative,
        "status": _choice(*STATUSES),
    },
}
RECORD_SECTIONS = frozenset(_RECORDS)
_LIMITS = {
    "stickout_ld_max": _positive,
    "tool_change_clearance_mm": _positive,
    "vise_grip_min_mm": _positive,
    "vise_grip_fraction_min": _fraction,
    "vise_centre_fraction_max": _fraction,
    "max_work_lines": _count,
    "max_check_lines": _count,
}


def _validate_gauge(result: dict, name: str) -> None:
    keys = result.keys()
    has_mm = bool(_GAUGE_LINEAR_FIELDS & keys)
    has_deg = bool(_GAUGE_ANGULAR_FIELDS & keys)
    if has_mm and has_deg:
        raise CheckError(f"{name}: cannot mix mm and deg fields on one gauge")
    if "sizes_mm" in keys and (_GAUGE_LINEAR_SCALE & keys):
        raise CheckError(
            f"{name}: declare sizes_mm or range_mm/resolution_mm, not both"
        )
    if "sizes_deg" in keys and (_GAUGE_ANGULAR_SCALE & keys):
        raise CheckError(
            f"{name}: declare sizes_deg or range_deg/resolution_deg, not both"
        )
    kind = result.get("kind")
    if kind in ("linear", "radius") and has_deg:
        raise CheckError(f'{name}: kind "{kind}" cannot declare deg fields')
    if kind == "angular" and has_mm:
        raise CheckError(f'{name}: kind "angular" cannot declare mm fields')
    if kind == "go_nogo" and ((_GAUGE_LINEAR_SCALE | _GAUGE_ANGULAR_SCALE) & keys):
        raise CheckError(
            f'{name}: kind "go_nogo" cannot declare range or resolution '
            "(use sizes_mm/sizes_deg or omit range/resolution)"
        )


def _validate_bond(result: dict, name: str) -> None:
    missing = [key for key in ("shear_mpa", "tensile_mpa") if key not in result]
    if missing:
        raise CheckError(f"{name}: missing {', '.join(missing)}")
    if len(_BOND_BASIS & result.keys()) != 1:
        raise CheckError(
            f"{name}: declare derating (data-sheet strengths) or accepted_by "
            "(strengths the shop accepts), exactly one"
        )
    low = result.get("thickness_min_mm")
    nominal = result.get("thickness_mm")
    high = result.get("thickness_max_mm")
    if low is not None and high is not None and low > high:
        raise CheckError(
            f"{name}: thickness_min_mm ({low:g}) exceeds thickness_max_mm ({high:g})"
        )
    if low is not None and nominal is not None and low > nominal:
        raise CheckError(
            f"{name}: thickness_min_mm ({low:g}) exceeds thickness_mm ({nominal:g})"
        )
    if nominal is not None and high is not None and nominal > high:
        raise CheckError(
            f"{name}: thickness_mm ({nominal:g}) exceeds thickness_max_mm ({high:g})"
        )


def record(shop: dict, section: str, key: object, where: str) -> dict:
    """Return one referenced record with every authored field validated."""
    records = shop.get(section, {})
    if not isinstance(records, dict):
        raise CheckError(f"shop.{section}: expected a table")
    if not isinstance(key, str) or key not in records:
        raise CheckError(f"{where}: unknown shop {section} reference {key!r}")
    source = records[key]
    name = f"shop.{section}.{key}"
    if not isinstance(source, dict):
        raise CheckError(f"{name}: expected a table")
    unknown = source.keys() - _RECORDS[section].keys()
    if unknown:
        raise CheckError(f"{name}: unknown field(s): {', '.join(sorted(unknown))}")
    result = {
        field: _RECORDS[section][field](value, f"{name}.{field}")
        for field, value in source.items()
    }
    settings = result.get("rpm_range_settings")
    if settings is not None and len(settings) != len(result.get("rpm_ranges", [])):
        raise CheckError(
            f"{name}.rpm_range_settings: expected one per rpm_ranges entry"
        )
    lathe_only = {
        "feed_chart",
        "feed_chart_fallback",
        "thread_chart",
        "spindle_bore_mm",
    } & result.keys()
    if lathe_only and result.get("kind") != "lathe":
        raise CheckError(f'{name}.{min(lathe_only)}: requires kind = "lathe"')
    if "jaws" in result and result.get("kind") != "chuck":
        raise CheckError(f'{name}.jaws: requires kind = "chuck"')
    if "through_bore_mm" in result and result.get("kind") not in {"chuck", "collet"}:
        raise CheckError(f'{name}.through_bore_mm: requires kind = "chuck" or "collet"')
    if section == "gauges":
        _validate_gauge(result, name)
    elif section == "bonds":
        _validate_bond(result, name)
    result["where"] = name
    return result


def fact(record_: dict, field: str):
    """Return a field a check depends on; missing data is never assumed."""
    if field not in record_:
        raise CheckError(f"{record_['where']}.{field}: required but not declared")
    return record_[field]


def limit(shop: dict, key: str) -> float:
    """Return one shop-wide limit from ``[limits]``."""
    limits = shop.get("limits", {})
    if not isinstance(limits, dict):
        raise CheckError("shop.limits: expected a table")
    unknown = limits.keys() - _LIMITS.keys()
    if unknown:
        raise CheckError(f"shop.limits: unknown field(s): {', '.join(sorted(unknown))}")
    if key not in limits:
        raise CheckError(f"shop.limits.{key}: required but not declared")
    return _LIMITS[key](limits[key], f"shop.limits.{key}")


def optional_limit(shop: dict, key: str) -> float | int | None:
    """Return one optional shop-wide limit from ``[limits]``, or ``None``."""
    if "limits" not in shop:
        return None
    limits = shop["limits"]
    if not isinstance(limits, dict):
        raise CheckError("shop.limits: expected a table")
    unknown = limits.keys() - _LIMITS.keys()
    if unknown:
        raise CheckError(f"shop.limits: unknown field(s): {', '.join(sorted(unknown))}")
    if key not in limits:
        return None
    return _LIMITS[key](limits[key], f"shop.limits.{key}")
