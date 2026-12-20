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
  the width, and any declared ``nominal_*`` must lie within ``range_*``. For
  ``offset_band_*``, when ``nominal_*`` is declared both ``nominal + low`` and
  ``nominal + high`` must also lie within ``range_*``; without ``nominal_*``,
  ``max(abs(low), abs(high))`` must not exceed the gauge's span. Discrete-size
  gauges cannot check an arbitrary floating offset band.
- **One-sided bound** — ``max_mm`` or ``min_mm`` (or ``max_deg`` / ``min_deg``),
  positive finite limit (e.g. TIR ``<= limit`` or minimum thickness). On a
  graduated gauge, ``range_*`` must contain the limit and ``resolution_*`` must
  not exceed it; on a discrete-size gauge, the limit must match a declared size
  in ``sizes_*``.
- **Sized GO / NO-GO** — ``go_mm`` and/or ``nogo_mm`` (or ``go_deg`` /
  ``nogo_deg``), positive sizes; when both are declared they must differ
  (internal ``go < nogo`` and external ``go > nogo`` are both accepted). On a
  discrete-size gauge, every declared size must match a member of ``sizes_*``
  (and paired GO/NO-GO sizes must match two distinct discrete sizes); on a
  graduated gauge, every size must lie in ``range_*`` and ``resolution_*`` must
  not exceed ``abs(nogo - go)`` (or the declared size when only one is given).
- **Fixed attribute GO / NO-GO** — ``kind = "go_nogo"`` alone, accepted only for
  shop gauges declared ``kind = "go_nogo"`` without numeric ``sizes_*`` (such as
  a thread plug gauge or custom alignment bar).
- **The mate** — ``mate`` alone, naming the part a hole or diameter is
  accepted by trying it on, by feel (a hole printed at its tool's size with no
  band, a diameter made to fit its mate): no gauge and no band. When the plan
  binds CAD, the name must be a mate such a feature is tried on
  (``<feature>_tried_on``) in every manifest the table's scope covers: a
  banded or measured fit's mate is gauged, never tried in its place.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from math import isclose, isfinite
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


def _as_finite(value: object) -> float | None:
    if type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except OverflowError:  # TOML integers are unbounded
        return None
    return number if isfinite(number) else None


def _finite(value: object, where: str, unit: str) -> float:
    number = _as_finite(value)
    if number is None:
        raise CheckError(f"{where}: expected a finite number in {unit}")
    return number


def _positive(value: object, where: str, unit: str) -> float:
    number = _as_finite(value)
    if number is None or number <= 0:
        raise CheckError(f"{where}: expected a positive number in {unit}")
    return number


def _band(value: object, where: str, unit: str) -> tuple[float, float]:
    if not isinstance(value, list) or len(value) != 2:
        raise CheckError(
            f"{where}: expected [low, high] as two finite numbers in {unit}"
        )
    low, high = _as_finite(value[0]), _as_finite(value[1])
    if low is None or high is None:
        raise CheckError(
            f"{where}: expected [low, high] as two finite numbers in {unit}"
        )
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
        if _close(low, high):
            raise CheckError(
                f"{where}: band {low:g}–{high:g} {unit} has zero width; "
                f"{gauge['where']} needs two distinct sizes"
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
    offset: tuple[float, float] | None = None
    if width_key in item:
        width = _positive(item[width_key], f"{where}.{width_key}", unit)
        desc = f"band width {width:g} {unit}"
    else:
        offset_key = f"offset_band_{unit}"
        low, high = _band(item[offset_key], f"{where}.{offset_key}", unit)
        offset = (low, high)
        width = high - low
        desc = f"offset band {low:g}–{high:g} {unit} width {width:g} {unit}"
    span_low, span_high = shop.fact(gauge, f"range_{unit}")
    resolution = shop.fact(gauge, f"resolution_{unit}")
    span = span_high - span_low
    nominal_key = f"nominal_{unit}"
    if nominal_key in item:
        nominal = _finite(item[nominal_key], f"{where}.{nominal_key}", unit)
        if nominal < span_low or nominal > span_high:
            raise CheckError(
                f"{where}: nominal {nominal:g} {unit} is outside {gauge['where']} "
                f"range {span_low:g}–{span_high:g} {unit}"
            )
        if offset is not None:
            target_low = nominal + offset[0]
            target_high = nominal + offset[1]
            if (
                target_low < span_low
                and not isclose(target_low, span_low, rel_tol=1e-9, abs_tol=1e-12)
            ) or (
                target_high > span_high
                and not isclose(target_high, span_high, rel_tol=1e-9, abs_tol=1e-12)
            ):
                raise CheckError(
                    f"{where}: target band {target_low:g}–{target_high:g} {unit} "
                    f"(nominal {nominal:g} + offset {offset[0]:g}–{offset[1]:g}) is "
                    f"outside {gauge['where']} range {span_low:g}–{span_high:g} {unit}"
                )
    elif offset is not None:
        reach = max(abs(offset[0]), abs(offset[1]))
        if reach > span and not isclose(reach, span):
            raise CheckError(
                f"{where}: offset band {offset[0]:g}–{offset[1]:g} {unit} "
                f"offset {reach:g} {unit} exceeds {gauge['where']} span "
                f"{span:g} {unit}"
            )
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
        sizes = gauge[sizes_key]
        if not any(_close(limit, size) for size in sizes):
            listed = ", ".join(f"{size:g}" for size in sizes)
            raise CheckError(
                f"{where}: {bound} limit {limit:g} {unit} is not a "
                f"{gauge['where']} size ({listed} {unit})"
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
        matches: list[list[float]] = []
        for label, value in targets:
            found = [size for size in sizes if _close(value, size)]
            if not found:
                listed = ", ".join(f"{size:g}" for size in sizes)
                raise CheckError(
                    f"{where}: {label}_{unit} {value:g} {unit} is not a "
                    f"{gauge['where']} size ({listed} {unit})"
                )
            matches.append(found)
        if len(matches) == 2 and not any(
            not _close(go_size, nogo_size)
            for go_size in matches[0]
            for nogo_size in matches[1]
        ):
            raise CheckError(
                f"{where}: go_{unit} and nogo_{unit} match the same "
                f"{gauge['where']} size ({matches[0][0]:g} {unit})"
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


def _check_mate(item: dict, mates: set[str] | None, where: str) -> None:
    if item.keys() != {"mate"}:
        extra = ", ".join(sorted(item.keys() - {"mate"}))
        raise CheckError(f"{where}: a mate acceptance takes no gauge or band ({extra})")
    mate = item["mate"]
    if not isinstance(mate, str) or not mate.strip():
        raise CheckError(f"{where}.mate: expected the mate's name")
    if mates is not None and mate not in mates:
        raise CheckError(
            f"{where}.mate: {mate!r} accepts no feature the drawing prints with no band"
        )


def _tried_mates(plan: LoadedPlan, *tables: dict) -> set[str] | None:
    """The mates the manifests in the tables' scope accept a no-band feature
    on (each ``<feature>_tried_on``, and each name of one joined with ``, ``):
    a mate every scoped manifest names. None without CAD."""
    sources = [cad for cad, _parameters in plan.scopes(*tables) if cad is not None]
    if not sources:
        return None
    named = []
    for cad in sources:
        mates: set[str] = set()
        for key, value in cad.values.items():
            if key.endswith("_tried_on") and isinstance(value, str):
                mates.add(value)
                mates.update(value.split(", "))
        named.append(mates)
    return set.intersection(*named)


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


def _declared(
    owner: dict, shop_data: dict, mates: Callable[[], set[str] | None], where: str
) -> None:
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
    tried = None
    for index, item in enumerate(declared, 1):
        at = f"{where}.gauge_checks[{index}]"
        if isinstance(item, dict) and "mate" in item:
            if tried is None:
                tried = (mates(),)
            _check_mate(item, tried[0], at)
        else:
            _capable(item, shop_data, at)


def check(plan: LoadedPlan) -> None:
    operation_number = 0
    for setup_index, setup in enumerate(plan.data["setups"], 1):
        where = f"setup {setup_index} ({setup.get('title', 'untitled')})"
        _declared(setup, plan.shop_data, partial(_tried_mates, plan, setup), where)
        for operation in setup["operations"]:
            operation_number += 10
            _declared(
                operation,
                plan.shop_data,
                partial(_tried_mates, plan, operation, setup),
                f"{where}, Op {operation_number}",
            )
