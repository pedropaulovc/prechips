"""Calculated spindle speeds and feeds, and the ``cutting_speeds`` check.

Shared settings may declare surface speed instead of a literal rpm and a feed
per revolution or per tooth instead of literal feed text. The arithmetic
follows the archived speeds_feeds rule: rpm = 12*sfm/(pi*D_in), rounded to the
nearest 50 with ties to even, clamped to the machine's limits, and dropped to
the top of the range below when it falls in a gap between spindle ranges.

A machine may name how each spindle range is selected (``rpm_range_settings``)
and the feeds its gearbox gives (``feed_chart``, or ``feed_chart_fallback``
while the chart is not recorded); an operation fed per revolution then prints
the selection to make, never a feed the machine cannot give. A lathe's
``thread_chart`` likewise gives the selection for a threading setting's lead
(``thread_tpi`` or ``thread_pitch_mm``), which must be one of its rows.
"""

from math import ceil, floor, isclose, isfinite, pi

from prechips import shop
from prechips.checks import CheckError

# Shared-setting fields beyond the literal ``rpm`` and ``feed``.
SETTING_FIELDS = frozenset(
    {
        "sfm",
        "feed_mm_rev",
        "chip_load_mm_per_tooth",
        "flutes",
        "feed_unit",
        "thread_tpi",
        "thread_pitch_mm",
    }
)

# A threading setting's lead fields, each with its thread_chart row key.
THREAD_FIELDS = {"thread_tpi": "tpi", "thread_pitch_mm": "pitch_mm"}


def _positive(value: object, where: str) -> float:
    if type(value) not in (int, float) or not isfinite(value) or value <= 0:
        raise CheckError(f"{where}: expected a positive number")
    return float(value)


# The operator's words for each power-feed motion an operation declares.
FEED_MOTIONS = {"longitudinal": "longitudinal power feed", "cross": "cross power feed"}


def calculated_rpm(raw_rpm: float, ranges: list[tuple[float, float]]) -> int:
    """Round to the nearest 50 (ties to even), then fit to ascending spindle ranges."""
    rpm = round(raw_rpm / 50) * 50
    rpm = max(ceil(ranges[0][0]), min(floor(ranges[-1][1]), rpm))
    if any(low <= rpm <= high for low, high in ranges):
        return rpm
    return floor(max(high for _, high in ranges if high < rpm))


def _ranges_text(ranges: list[tuple[float, float]]) -> str:
    return ", ".join(f"{low:g}–{high:g}" for low, high in ranges) + " rpm"


def range_setting(rpm: float, machine: dict) -> str | None:
    """How the machine selects the first spindle range holding ``rpm``."""
    for (low, high), setting in zip(
        machine.get("rpm_ranges", []), machine.get("rpm_range_settings", [])
    ):
        if low <= rpm <= high:
            return setting
    return None


def per_rev_text(feed_mm_rev: float, unit: str, where: str) -> str:
    """A feed per revolution as printed: ``0.05 mm/rev`` or ``.004 in/rev``."""
    if unit == "mm/rev":
        return f"{feed_mm_rev:g} mm/rev"
    inches = round(feed_mm_rev / 25.4, 4)
    if inches == 0:
        raise CheckError(f"{where}: rounds to 0 in/rev at four places")
    printed = f"{inches:.4f}".rstrip("0").rstrip(".")
    return (
        f"{printed.removeprefix('0') if printed.startswith('0.') else printed} in/rev"
    )


def per_rev_feed(
    shared: dict, where: str, operation: dict, op_where: str, machine: dict | None
) -> str:
    """The feed text a per-revolution setting prints for one operation.

    On a machine with a feed chart the operation declares ``power_feed`` (a
    hand-fed operation authors its own feed text instead); a power feed prints the chart's nearest feed not above the setting's and its
    selection, or the machine's fallback while no chart row covers the motion.
    """
    unit = shared.get("feed_unit", "mm/rev")
    text = per_rev_text(shared["feed_mm_rev"], unit, f"{where}.feed_mm_rev")
    motion = operation.get("power_feed")
    charted = machine is not None and bool(
        {"feed_chart", "feed_chart_fallback"} & machine.keys()
    )
    if motion is None:
        if charted:
            raise CheckError(
                f"{op_where}.power_feed: required by {machine['where']}'s feed "
                "chart (longitudinal or cross; a hand-fed operation authors its feed)"
            )
        return text
    if not charted:
        raise CheckError(
            f"{op_where}.power_feed: requires the setup machine's feed_chart "
            "or feed_chart_fallback"
        )
    if not isinstance(motion, str) or motion not in FEED_MOTIONS:
        raise CheckError(f"{op_where}.power_feed: expected longitudinal or cross")
    label = FEED_MOTIONS[motion]
    rows = [row for row in machine.get("feed_chart", []) if row["motion"] == motion]
    if not rows:
        if "feed_chart_fallback" not in machine:
            raise CheckError(
                f"{op_where}: {machine['where']}.feed_chart has no {motion} feed "
                "and the machine no feed_chart_fallback"
            )
        return f"{text} {label}: {machine['feed_chart_fallback']}"
    fits = [
        row for row in rows if row["feed_mm_rev"] <= shared["feed_mm_rev"] * (1 + 1e-9)
    ]
    if not fits:
        finest = min(row["feed_mm_rev"] for row in rows)
        raise CheckError(
            f"{op_where}: {where}.feed_mm_rev {shared['feed_mm_rev']:g} is finer "
            f"than {machine['where']}.feed_chart's finest {motion} feed, "
            f"{finest:g} mm/rev"
        )
    row = max(fits, key=lambda item: item["feed_mm_rev"])
    chosen = per_rev_text(row["feed_mm_rev"], unit, f"{machine['where']}.feed_chart")
    return f"{chosen} {label}: {row['setting']}"


def chip_load_feed(shared: dict, rpm: float) -> tuple[str, float]:
    """The feed a chip-load setting prints, and that printed feed in mm/min.

    The deflection analysis reads the printed figure the operator sets, not
    the unrounded product.
    """
    feed = rpm * shared["flutes"] * shared["chip_load_mm_per_tooth"]
    if shared.get("feed_unit") == "in/min":
        inches = round(feed / 25.4, 1)
        return f"{inches:g} in/min", inches * 25.4
    millimetres = round(feed)
    return f"{millimetres} mm/min", float(millimetres)


def thread_feed(shared: dict, where: str, op_where: str, machine: dict | None) -> str:
    """The feed text a threading setting prints: its lead and the selection
    the machine's ``thread_chart`` gives for it, then any authored feed text.

    The lead must be a chart row; a thread is never cut at a nearby lead.
    """
    ((field, lead),) = [item for item in THREAD_FIELDS.items() if item[0] in shared]
    size = _positive(shared[field], f"{where}.{field}")
    label = f"{size:g} TPI" if lead == "tpi" else f"{size:g} mm pitch"
    if machine is None:
        raise CheckError(f"{op_where}: {where}.{field} requires setup machine_ref")
    if "thread_chart" not in machine:
        raise CheckError(
            f"{op_where}: {where}.{field} requires the setup machine's thread_chart"
        )
    rows = [
        row
        for row in machine["thread_chart"]
        if row["lead"] == lead and isclose(row[lead], size)
    ]
    if not rows:
        raise CheckError(
            f"{op_where}: {where}.{field} {size:g} is not a row of "
            f"{machine['where']}.thread_chart"
        )
    text = f"{label}: {rows[0]['setting']}"
    return f"{text}; {shared['feed']}" if "feed" in shared else text


def setting_values(
    shared: dict,
    where: str,
    operation: dict,
    op_where: str,
    machine_ref: str | None,
    shop_data: dict,
) -> dict:
    """Return the rpm and feed text one shared setting supplies to an operation.

    Literal values pass through. ``sfm`` needs the operation's
    ``cut_diameter_mm`` and the setup's machine; per-tooth feeds use the
    operation's resolved rpm; a per-revolution feed reads the machine's feed
    chart (:func:`per_rev_feed`) and a thread lead its thread chart
    (:func:`thread_feed`). Values the operation authors are not calculated.
    """
    if "rpm" in shared and "sfm" in shared:
        raise CheckError(f"{where}: declare rpm or sfm, not both")
    feeds = {"feed", "feed_mm_rev", "chip_load_mm_per_tooth"} & shared.keys()
    if len(feeds) > 1:
        raise CheckError(f"{where}: declare only one of {', '.join(sorted(feeds))}")
    chip_load = "chip_load_mm_per_tooth" in shared
    per_rev = "feed_mm_rev" in shared
    leads = THREAD_FIELDS.keys() & shared.keys()
    if len(leads) > 1:
        raise CheckError(f"{where}: declare only one of {', '.join(sorted(leads))}")
    if leads and (per_rev or chip_load):
        raise CheckError(
            f"{where}.{min(leads)}: a thread's lead is its feed; "
            "no feed_mm_rev or chip_load_mm_per_tooth beside it"
        )
    for field in leads:
        _positive(shared[field], f"{where}.{field}")
    if "flutes" in shared and not chip_load:
        raise CheckError(f"{where}.flutes: requires chip_load_mm_per_tooth")
    if "feed_unit" in shared and not (chip_load or per_rev):
        raise CheckError(
            f"{where}.feed_unit: requires chip_load_mm_per_tooth or feed_mm_rev"
        )
    if chip_load:
        _positive(shared["chip_load_mm_per_tooth"], f"{where}.chip_load_mm_per_tooth")
        flutes = shared.get("flutes")
        if type(flutes) is not int or flutes < 1:
            raise CheckError(f"{where}.flutes: expected a positive integer")
        if shared.get("feed_unit", "mm/min") not in ("mm/min", "in/min"):
            raise CheckError(f"{where}.feed_unit: expected mm/min or in/min")
    if "sfm" in shared:
        _positive(shared["sfm"], f"{where}.sfm")
    if per_rev:
        _positive(shared["feed_mm_rev"], f"{where}.feed_mm_rev")
        if shared.get("feed_unit", "mm/rev") not in ("mm/rev", "in/rev"):
            raise CheckError(f"{where}.feed_unit: expected mm/rev or in/rev")
    if "power_feed" in operation and (not per_rev or "feed" in operation):
        raise CheckError(
            f"{op_where}.power_feed: requires a feed_mm_rev setting's feed, "
            "not an authored one"
        )

    values = {}
    machine = None
    if machine_ref is not None and (
        ("sfm" in shared and "rpm" not in operation)
        or ((per_rev or leads) and "feed" not in operation)
    ):
        machine = shop.record(
            shop_data, "machines", machine_ref, f"{op_where}.machine_ref"
        )
    rpm = operation.get("rpm", shared.get("rpm"))
    if "rpm" not in operation and "sfm" in shared:
        if "cut_diameter_mm" not in operation:
            raise CheckError(f"{op_where}.cut_diameter_mm: required by {where}.sfm")
        diameter = _positive(
            operation["cut_diameter_mm"], f"{op_where}.cut_diameter_mm"
        )
        if machine is None:
            raise CheckError(f"{op_where}: {where}.sfm requires setup machine_ref")
        ranges = shop.fact(machine, "rpm_ranges")
        rpm = calculated_rpm(12 * shared["sfm"] / (pi * diameter / 25.4), ranges)
    if rpm is not None:
        values["rpm"] = rpm
    if "feed" in shared and not leads:
        values["feed"] = shared["feed"]
    if per_rev and "feed" not in operation:
        values["feed"] = per_rev_feed(shared, where, operation, op_where, machine)
    if leads and "feed" not in operation:
        values["feed"] = thread_feed(shared, where, op_where, machine)
    if chip_load and "feed" not in operation:
        if rpm is None:
            raise CheckError(
                f"{op_where}: {where}.chip_load_mm_per_tooth requires an rpm or sfm"
            )
        values["feed"] = chip_load_feed(shared, rpm)[0]
    return values


def check(plan) -> None:
    """Every tooled operation declares its speed kind; spindle speeds fit the machine."""
    operation_number = 0
    for setup_index, setup in enumerate(plan.data["setups"], 1):
        where = f"setup {setup_index} ({setup['title']})"
        for operation in setup["operations"]:
            operation_number += 10
            op_where = f"{where}, Op {operation_number}"
            kind = operation.get("speed_kind")
            rpm = operation.get("rpm")
            if "tool" not in operation:
                if kind is not None:
                    raise CheckError(f"{op_where}: speed_kind requires a tool")
                if rpm is not None:
                    raise CheckError(f"{op_where}: {rpm} rpm without a tool")
                continue
            if kind not in {"spindle", "other"}:
                raise CheckError(
                    f"{op_where}: speed_kind must declare spindle or other"
                )
            if kind == "other":
                if rpm is not None:
                    raise CheckError(
                        f"{op_where}: speed_kind other contradicts {rpm} rpm"
                    )
                continue
            if rpm is None:
                raise CheckError(f"{op_where}: spindle operation has no rpm")
            if "machine_ref" not in setup:
                raise CheckError(f"{op_where}: spindle operation requires machine_ref")
            machine = shop.record(
                plan.shop_data, "machines", setup["machine_ref"], f"{where}.machine_ref"
            )
            ranges = shop.fact(machine, "rpm_ranges")
            if not any(low <= rpm <= high for low, high in ranges):
                raise CheckError(
                    f"{op_where}: {rpm} rpm is outside {machine['where']} "
                    f"rpm_ranges {_ranges_text(ranges)}"
                )
