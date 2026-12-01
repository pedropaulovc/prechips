"""Shared shop records read by declared-input checks.

Values are used as authored: the shop file is the source for machine, workholding
and gauge facts, and only records a plan actually references are validated.
"""

from itertools import pairwise
from math import isclose, isfinite

from prechips.checks import CheckError


def _positive(value: object, where: str) -> float:
    if type(value) not in (int, float) or not isfinite(value) or value <= 0:
        raise CheckError(f"{where}: expected a positive number")
    return float(value)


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
    low, high = (float(item) if type(item) in (int, float) else None for item in value)
    if low is None or high is None or not isfinite(low) or not isfinite(high):
        raise CheckError(f"{where}: expected two finite numbers")
    if low < 0 or low > high:
        raise CheckError(f"{where}: expected 0 <= low <= high")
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


# Ownership of a shop item: tools, gauges, workholding and stock may record it
# ("to_make": a shop-made item not yet made). Absent means not recorded.
STATUSES = ("on_hand", "not_received", "to_order", "to_make")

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
        "worm_ratio": _count,
        "plate_holes": _plates,
        "direct_index_positions": _count,
    },
    "workholding": {
        "kind": _choice("chuck", "collet", "vise"),
        "grip_range_mm": _pair,
        "grip_sizes_mm": _sizes,
        "body_diameter_mm": _positive,
        "body_length_mm": _positive,
        "jaw_width_mm": _positive,
        "jaw_height_mm": _positive,
        "opening_mm": _positive,
        "bed_height_mm": _positive,
        "status": _choice(*STATUSES),
    },
    "gauges": {
        "range_mm": _pair,
        "resolution_mm": _positive,
        "status": _choice(*STATUSES),
    },
}
_LIMITS = {
    "stickout_ld_max": _positive,
    "tool_change_clearance_mm": _positive,
    "vise_grip_min_mm": _positive,
    "vise_grip_fraction_min": _fraction,
    "vise_centre_fraction_max": _fraction,
}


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
    charted = {"feed_chart", "feed_chart_fallback", "thread_chart"} & result.keys()
    if charted and result.get("kind") != "lathe":
        raise CheckError(f'{name}.{min(charted)}: requires kind = "lathe"')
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
