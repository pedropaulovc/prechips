"""Gauge capability: every declared inspection check fits its named gauge.

A setup or operation with ``inspection`` text declares ``gauge_checks``: either
``"other"`` (non-dimensional acceptance such as finish, fit-up or visual) or a
nonempty array of tables naming a shop ``gauge`` and one mutually exclusive
check mode:

- **Absolute band** — ``band_mm`` or ``band_deg`` as ``[low, high]``. On a
  graduated gauge (``range_*`` + ``resolution_*``), the range must contain both
  ends and the resolution must not exceed ``high - low``. On a discrete-size
  gauge (``sizes_*``, such as individual radius leaves or a GO/NO-GO pin pair),
  at least two distinct sizes must lie inside ``[low, high]``.
- **Relative / mate-offset band** — ``band_width_mm`` (positive width) or
  ``offset_band_mm`` (``[low, high]`` offset pair, width ``high - low``), with
  optional ``nominal_mm`` (and the matching ``*_deg`` fields for angles). On a
  graduated gauge, the span must cover the width, the resolution must not exceed
  the width, and any declared ``nominal_*`` must lie within ``range_*``.
  Discrete-size gauges cannot check an arbitrary floating offset band.
- **One-sided bound** — ``max_mm`` or ``min_mm`` (or ``max_deg`` / ``min_deg``),
  positive finite limit (e.g. TIR ``<= limit`` or minimum thickness). On a
  graduated gauge, ``range_*`` must contain the limit and ``resolution_*`` must
  not exceed it; on a discrete-size gauge, the limit must lie within
  ``min(sizes)`` to ``max(sizes)``.
- **Sized GO / NO-GO** — ``go_mm`` and/or ``nogo_mm`` (or ``go_deg`` /
  ``nogo_deg``), positive sizes; when both are declared they must differ
  (internal ``go < nogo`` and external ``go > nogo`` are both accepted). On a
  discrete-size gauge, every declared size must match a member of ``sizes_*``;
  on a graduated gauge, every size must lie in ``range_*`` and ``resolution_*``
  must not exceed ``abs(nogo - go)`` (or the declared size when only one is
  given).
- **Fixed attribute GO / NO-GO** — ``kind = "go_nogo"`` alone, accepted only for
  shop gauges declared ``kind = "go_nogo"`` without numeric ``sizes_*`` (such as
  a thread plug gauge or custom alignment bar).
"""

from __future__ import annotations

from math import inf, isclose, isfinite
from typing import TYPE_CHECKING

from prechips import shop
from prechips.checks import CheckError

if TYPE_CHECKING:
    from prechips.traveler import LoadedPlan

_SHAPE = 'expected "other" or a nonempty array of gauge check tables'
_SIZE_TOLERANCE = 1e-6


def _unit_shapes(unit: str) -> frozenset[frozenset[str]]:
    return frozenset(
        {
            frozenset({f"band_{unit}"}),
            frozenset({f"band_width_{unit}"}),
            frozenset({f"band_width_{unit}", f"nominal_{unit}"}),
            frozenset({f"offset_band_{unit}"}),
            frozenset({f"offset_band_{unit}", f"nominal_{unit}"}),
            frozenset({f"max_{unit}"}),
            frozenset({f"min_{unit}"}),
            frozenset({f"go_{unit}"}),
            frozenset({f"nogo_{unit}"}),
            frozenset({f"go_{unit}", f"nogo_{unit}"}),
        }
    )


_VALID_SHAPES = {unit: _unit_shapes(unit) for unit in ("mm", "deg")}
_UNIT_KEYS = {
    unit: frozenset().union(*shapes) for unit, shapes in _VALID_SHAPES.items()
}
_KNOWN_KEYS = _UNIT_KEYS["mm"] | _UNIT_KEYS["deg"] | {"kind"}


def _close(a: float, b: float) -> bool:
    return isclose(a, b, rel_tol=1e-9, abs_tol=_SIZE_TOLERANCE)


def _in_band(value: float, low: float, high: float) -> bool:
    return (low <= value <= high) or _close(value, low) or _close(value, high)


def _finite(value: object, where: str, unit: str) -> float:
    if type(value) in (int, float):
        try:
            number = float(value)
        except OverflowError:  # TOML integers are unbounded
            number = inf
        if isfinite(number):
            return number
    raise CheckError(f"{where}: expected a finite number in {unit}")


def _positive(value: object, where: str, unit: str) -> float:
    if type(value) in (int, float):
        try:
            number = float(value)
        except OverflowError:  # TOML integers are unbounded
            number = inf
        if isfinite(number) and number > 0:
            return number
    raise CheckError(f"{where}: expected a positive number in {unit}")


def _band(value: object, where: str, unit: str) -> tuple[float, float]:
    if not isinstance(value, list) or len(value) != 2:
        raise CheckError(
            f"{where}: expected [low, high] as two finite numbers in {unit}"
        )
    try:
        low = _finite(value[0], where, unit)
        high = _finite(value[1], where, unit)
    except CheckError:
        raise CheckError(
            f"{where}: expected [low, high] as two finite numbers in {unit}"
        ) from None
    if low > high:
        raise CheckError(f"{where}: expected low <= high")
    return low, high


def _classify(item: object, where: str) -> str:
    """Validate entry keys and return ``"go_nogo"``, ``"mm"`` or ``"deg"``."""
    if not isinstance(item, dict) or "gauge" not in item:
        raise CheckError(f"{where}: expected a table with gauge and a check mode")
    rest = frozenset(item.keys() - {"gauge"})
    unknown = rest - _KNOWN_KEYS
    if unknown:
        raise CheckError(f"{where}: unknown field(s): {', '.join(sorted(unknown))}")
    if not rest:
        raise CheckError(f"{where}: missing check mode")
    if rest == {"kind"}:
        return "go_nogo"
    mm = rest & _UNIT_KEYS["mm"]
    deg = rest & _UNIT_KEYS["deg"]
    if "kind" in rest or (mm and deg):
        raise CheckError(
            f"{where}: conflicting check fields: {', '.join(sorted(rest))}"
        )
    unit = "mm" if mm else "deg"
    if rest == {f"min_{unit}", f"max_{unit}"}:
        raise CheckError(
            f"{where}: declare band_{unit} instead of both min_{unit} and max_{unit}"
        )
    if rest == {f"nominal_{unit}"}:
        raise CheckError(
            f"{where}: nominal_{unit} requires band_width_{unit} or offset_band_{unit}"
        )
    if rest not in _VALID_SHAPES[unit]:
        raise CheckError(
            f"{where}: conflicting check fields: {', '.join(sorted(rest))}"
        )
    return unit


def _check_attribute_go_nogo(item: dict, gauge: dict, where: str) -> None:
    if item["kind"] != "go_nogo":
        raise CheckError(f'{where}.kind: expected "go_nogo"')
    if gauge.get("kind") != "go_nogo":
        raise CheckError(
            f'{where}: {gauge["where"]} is not kind = "go_nogo" '
            "(declare numeric bounds or sizes for this gauge)"
        )
    for unit in ("mm", "deg"):
        if f"sizes_{unit}" in gauge:
            raise CheckError(
                f"{where}: {gauge['where']} declares sizes_{unit}; "
                f"state go_{unit}, nogo_{unit}, band_{unit}, min_{unit} or max_{unit}"
            )


def _check_unit_match(gauge: dict, unit: str, where: str) -> None:
    other = "deg" if unit == "mm" else "mm"
    has_other = any(
        f"{field}_{other}" in gauge for field in ("range", "resolution", "sizes")
    )
    kind = gauge.get("kind")
    if unit == "mm" and (kind == "angular" or has_other):
        raise CheckError(f"{where}: {gauge['where']} is an angular gauge (use *_deg)")
    if unit == "deg" and (kind in ("linear", "radius") or has_other):
        label = "radius" if kind == "radius" else "linear"
        raise CheckError(f"{where}: {gauge['where']} is a {label} gauge (use *_mm)")
    if kind == "go_nogo" and f"sizes_{unit}" not in gauge:
        raise CheckError(
            f"{where}: {gauge['where']} is a fixed go_nogo gauge with no "
            f'sizes_{unit}; use kind = "go_nogo"'
        )


def _check_band(item: dict, gauge: dict, unit: str, where: str) -> None:
    low, high = _band(item[f"band_{unit}"], f"{where}.band_{unit}", unit)
    sizes_key = f"sizes_{unit}"
    if sizes_key in gauge:
        if low < 0 or (unit == "deg" and high > 360):
            bound = "0–360 deg" if unit == "deg" else "non-negative mm"
            raise CheckError(
                f"{where}: band {low:g}–{high:g} {unit} is outside {bound}"
            )
        inside = [size for size in gauge[sizes_key] if _in_band(size, low, high)]
        if len(inside) < 2 or _close(min(inside), max(inside)):
            raise CheckError(
                f"{where}: {gauge['where']} needs at least two distinct sizes "
                f"inside band {low:g}–{high:g} {unit}"
            )
        return
    span_low, span_high = shop.fact(gauge, f"range_{unit}")
    resolution = shop.fact(gauge, f"resolution_{unit}")
    if low < span_low or high > span_high:
        raise CheckError(
            f"{where}: band {low:g}–{high:g} {unit} is outside {gauge['where']} "
            f"range {span_low:g}–{span_high:g} {unit}"
        )
    width = high - low
    # Floating-point noise in high - low must not decide an exact tie.
    if resolution > width and not isclose(resolution, width):
        raise CheckError(
            f"{where}: {gauge['where']} resolution {resolution:g} {unit} exceeds "
            f"band {low:g}–{high:g} {unit} width {width:g} {unit}"
        )


def _check_relative(item: dict, gauge: dict, unit: str, where: str) -> None:
    if f"sizes_{unit}" in gauge:
        raise CheckError(
            f"{where}: {gauge['where']} has discrete sizes_{unit} and cannot "
            "check a relative band"
        )
    width_key = f"band_width_{unit}"
    if width_key in item:
        width = _positive(item[width_key], f"{where}.{width_key}", unit)
        desc = f"band width {width:g} {unit}"
    else:
        offset_key = f"offset_band_{unit}"
        low, high = _band(item[offset_key], f"{where}.{offset_key}", unit)
        width = high - low
        desc = f"offset band {low:g}–{high:g} {unit} width {width:g} {unit}"
    span_low, span_high = shop.fact(gauge, f"range_{unit}")
    resolution = shop.fact(gauge, f"resolution_{unit}")
    nominal_key = f"nominal_{unit}"
    if nominal_key in item:
        nominal = _finite(item[nominal_key], f"{where}.{nominal_key}", unit)
        if nominal < span_low or nominal > span_high:
            raise CheckError(
                f"{where}: nominal {nominal:g} {unit} is outside {gauge['where']} "
                f"range {span_low:g}–{span_high:g} {unit}"
            )
    span = span_high - span_low
    if width > span and not isclose(width, span):
        raise CheckError(
            f"{where}: {desc} exceeds {gauge['where']} span {span:g} {unit}"
        )
    if resolution > width and not isclose(resolution, width):
        raise CheckError(
            f"{where}: {gauge['where']} resolution {resolution:g} {unit} exceeds {desc}"
        )


def _check_bound(item: dict, gauge: dict, unit: str, bound: str, where: str) -> None:
    key = f"{bound}_{unit}"
    limit = _positive(item[key], f"{where}.{key}", unit)
    sizes_key = f"sizes_{unit}"
    if sizes_key in gauge:
        low, high = min(gauge[sizes_key]), max(gauge[sizes_key])
        if not _in_band(limit, low, high):
            raise CheckError(
                f"{where}: {bound} limit {limit:g} {unit} is outside "
                f"{gauge['where']} sizes {low:g}–{high:g} {unit}"
            )
        return
    span_low, span_high = shop.fact(gauge, f"range_{unit}")
    resolution = shop.fact(gauge, f"resolution_{unit}")
    if limit < span_low or limit > span_high:
        raise CheckError(
            f"{where}: {bound} limit {limit:g} {unit} is outside {gauge['where']} "
            f"range {span_low:g}–{span_high:g} {unit}"
        )
    if resolution > limit and not isclose(resolution, limit):
        raise CheckError(
            f"{where}: {gauge['where']} resolution {resolution:g} {unit} exceeds "
            f"{bound} limit {limit:g} {unit}"
        )


def _check_sized_go_nogo(item: dict, gauge: dict, unit: str, where: str) -> None:
    targets: list[tuple[str, float]] = []
    for label in ("go", "nogo"):
        key = f"{label}_{unit}"
        if key in item:
            targets.append((label, _positive(item[key], f"{where}.{key}", unit)))
    if len(targets) == 2 and _close(targets[0][1], targets[1][1]):
        raise CheckError(
            f"{where}: go_{unit} and nogo_{unit} must differ ({targets[0][1]:g} {unit})"
        )
    sizes_key = f"sizes_{unit}"
    if sizes_key in gauge:
        sizes = gauge[sizes_key]
        for label, value in targets:
            if not any(_close(value, size) for size in sizes):
                listed = ", ".join(f"{size:g}" for size in sizes)
                raise CheckError(
                    f"{where}: {label}_{unit} {value:g} {unit} is not a "
                    f"{gauge['where']} size ({listed} {unit})"
                )
        return
    span_low, span_high = shop.fact(gauge, f"range_{unit}")
    resolution = shop.fact(gauge, f"resolution_{unit}")
    for label, value in targets:
        if value < span_low or value > span_high:
            raise CheckError(
                f"{where}: {label}_{unit} {value:g} {unit} is outside "
                f"{gauge['where']} range {span_low:g}–{span_high:g} {unit}"
            )
    if len(targets) == 2:
        go_val, nogo_val = targets[0][1], targets[1][1]
        width = abs(nogo_val - go_val)
        if resolution > width and not isclose(resolution, width):
            raise CheckError(
                f"{where}: {gauge['where']} resolution {resolution:g} {unit} exceeds "
                f"go/nogo span {go_val:g}–{nogo_val:g} {unit} width {width:g} {unit}"
            )
        return
    label, value = targets[0]
    if resolution > value and not isclose(resolution, value):
        raise CheckError(
            f"{where}: {gauge['where']} resolution {resolution:g} {unit} exceeds "
            f"{label}_{unit} {value:g} {unit}"
        )


def _capable(item: object, shop_data: dict, where: str) -> None:
    mode = _classify(item, where)
    assert isinstance(item, dict)
    gauge = shop.record(shop_data, "gauges", item["gauge"], f"{where}.gauge")
    if mode == "go_nogo":
        _check_attribute_go_nogo(item, gauge, where)
        return
    _check_unit_match(gauge, mode, where)
    if f"band_{mode}" in item:
        _check_band(item, gauge, mode, where)
        return
    if f"band_width_{mode}" in item or f"offset_band_{mode}" in item:
        _check_relative(item, gauge, mode, where)
        return
    if f"max_{mode}" in item:
        _check_bound(item, gauge, mode, "max", where)
        return
    if f"min_{mode}" in item:
        _check_bound(item, gauge, mode, "min", where)
        return
    _check_sized_go_nogo(item, gauge, mode, where)


def _declared(owner: dict, shop_data: dict, where: str) -> None:
    inspected = bool(owner.get("inspection"))
    if "gauge_checks" not in owner:
        if inspected:
            raise CheckError(f"{where}: inspection has no gauge_checks")
        return
    if not inspected:
        raise CheckError(f"{where}: gauge_checks without inspection")
    declared = owner["gauge_checks"]
    if declared == "other":
        return
    if not isinstance(declared, list) or not declared:
        raise CheckError(f"{where}.gauge_checks: {_SHAPE}")
    for index, item in enumerate(declared, 1):
        _capable(item, shop_data, f"{where}.gauge_checks[{index}]")


def check(plan: LoadedPlan) -> None:
    operation_number = 0
    for setup_index, setup in enumerate(plan.data["setups"], 1):
        where = f"setup {setup_index} ({setup.get('title', 'untitled')})"
        _declared(setup, plan.shop_data, where)
        for operation in setup["operations"]:
            operation_number += 10
            _declared(operation, plan.shop_data, f"{where}, Op {operation_number}")
