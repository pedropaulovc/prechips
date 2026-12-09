"""Structured drill-entry and open-side hole hazard checks.

A twist drill centres on its own point and is steadied by its margins all round
the hole. Two geometric situations make it wander unless mitigated:

- ``entry``: the drill enters a curved, angled, cornered or inclined face
  (e.g. a cross hole in round stock or across hex corners). Mitigations:
  ``spotted`` (a spot/centre drill runs earlier in the same setup), ``flat``
  (an end mill plunges a square flat earlier in the same setup), ``milled``
  (not cut with a twist drill), or ``accepted`` (explicit shop acceptance with
  ``reason``).
- ``side``: part of the hole's wall is already open on one side (breaking into
  another hole, bore, slot or edge). Mitigations: ``drilled_first`` (this twist
  drill runs strictly before every operation loading any tool in ``before``),
  ``plugged`` (the setup uses a ``plug`` tool filling the adjacent void),
  ``milled`` (not cut with a twist drill), or ``accepted`` (with ``reason``).

Hazards come from three deterministic, data-driven sources:

1. Explicit ``drill_entry`` declarations on operations (``"flat_solid"``, a
   hazard table, or a list of hazard tables), whose mitigation ordering and
   tool references are always verified against the plan.
2. Optional ``drill_hazards = ["entry" | "side", ...]`` exported on ``hole``
   or ``threaded_hole`` features (without ``made_at``) in a CAD manifest: every
   exported hazard must be answered by a matching ``drill_entry`` declaration
   on that part's route, and stale feature declarations are refused.
3. Setups declaring ``vise_hold.seating = "hex_corner"``: any twist-drill
   operation in such a setup enters a corner ridge and must either declare an
   ``entry`` mitigation or be preceded in the same setup by a non-twist-drill
   spindle operation (spot/centre drill or flat-plunging cutter).
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from prechips.checks import CheckError

if TYPE_CHECKING:
    from prechips.traveler import LoadedPlan

CONDITIONS = frozenset({"entry", "side"})
MITIGATIONS: dict[str, frozenset[str]] = {
    "spotted": frozenset({"entry"}),
    "flat": frozenset({"entry"}),
    "drilled_first": frozenset({"side"}),
    "plugged": frozenset({"side"}),
    "milled": frozenset({"entry", "side"}),
    "accepted": frozenset({"entry", "side"}),
}
_REQUIRED_BY_MITIGATION: dict[str, frozenset[str]] = {
    "spotted": frozenset({"spot"}),
    "flat": frozenset({"flat"}),
    "drilled_first": frozenset({"before"}),
    "plugged": frozenset({"plug"}),
    "milled": frozenset(),
    "accepted": frozenset({"reason"}),
}
_OPTIONAL_COMMON = frozenset({"feature", "reason", "part"})
_DRILLED_KINDS = frozenset({"hole", "threaded_hole"})


def _nonempty_str(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CheckError(f"{where}: expected a nonempty string")
    return value


def _tool_id(value: object, tool_ids: set[str], where: str) -> str:
    tool = _nonempty_str(value, where)
    if tool not in tool_ids:
        raise CheckError(f"{where}: unknown plan tool {tool!r}")
    return tool


def _has_hex_corner_seating(setup: dict) -> bool:
    hold = setup.get("vise_hold")
    if isinstance(hold, dict):
        return hold.get("seating") == "hex_corner"
    if isinstance(hold, list):
        return any(
            isinstance(item, dict) and item.get("seating") == "hex_corner"
            for item in hold
        )
    return False


def _manifest_features(source: Path) -> dict[str, dict] | None:
    """Read ``[features]`` from a CAD manifest TOML when present."""
    if not source.is_file():
        return None
    try:
        with source.open("rb") as handle:
            document = tomllib.load(handle)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        return None
    features = document.get("features")
    return features if isinstance(features, dict) else None


def _collect_manifest_hazards(
    plan: LoadedPlan,
) -> tuple[dict[str | None, dict[str, set[str]]], dict[str | None, set[str]]]:
    """Return ``(hazards_by_part, all_features_by_part)`` from CAD manifests.

    ``hazards_by_part[part_id][feature_name]`` holds the declared ``drill_hazards``
    conditions for features that specify ``drill_hazards``.
    """
    sources: list[tuple[str | None, Path]] = []
    if plan.parts:
        for part_id, (cad, _params) in plan.parts.items():
            sources.append((part_id, cad.source))
    elif plan.cad is not None:
        sources.append((None, plan.cad.source))

    hazards_by_part: dict[str | None, dict[str, set[str]]] = {}
    features_by_part: dict[str | None, set[str]] = {}
    for part_id, source in sources:
        features = _manifest_features(source)
        if features is None:
            continue
        features_by_part[part_id] = set(features)
        part_hazards: dict[str, set[str]] = {}
        for name, feature in features.items():
            if not isinstance(feature, dict):
                continue
            if "drill_hazards" not in feature:
                continue
            where = (
                f"CAD manifest {source.name} feature {name!r}.drill_hazards"
                if part_id is None
                else f"CAD manifest ({part_id}) feature {name!r}.drill_hazards"
            )
            raw = feature["drill_hazards"]
            if not isinstance(raw, list) or any(
                not isinstance(item, str) or item not in CONDITIONS for item in raw
            ):
                raise CheckError(f"{where}: expected an array of 'entry' and/or 'side'")
            if len(set(raw)) != len(raw):
                raise CheckError(f"{where}: duplicate condition")
            if (
                feature.get("kind") in _DRILLED_KINDS
                and "made_at" not in feature
                and raw
            ):
                part_hazards[name] = set(raw)
        hazards_by_part[part_id] = part_hazards
    return hazards_by_part, features_by_part


def _normalize_entries(raw: object, where: str) -> list[dict] | str:
    """Return ``"flat_solid"`` or a nonempty list of raw hazard tables."""
    if raw == "flat_solid":
        return "flat_solid"
    if isinstance(raw, dict):
        return [raw]
    if isinstance(raw, list) and raw and all(isinstance(item, dict) for item in raw):
        return raw
    raise CheckError(
        f'{where}.drill_entry: expected "flat_solid", a hazard table, or a '
        "nonempty array of hazard tables"
    )


def _route_ops(
    plan: LoadedPlan, part_id: str | None
) -> list[tuple[int, int, dict, dict]]:
    """``(op_number, setup_number, setup, operation)`` in route order for ``part_id``."""
    route: list[tuple[int, int, dict, dict]] = []
    op_num = 0
    for setup_num, setup in enumerate(plan.data["setups"], 1):
        setup_serves = part_id is None or part_id in setup.get(
            "serves", [setup.get("part", part_id)]
        )
        for operation in setup["operations"]:
            op_num += 10
            if not setup_serves:
                continue
            if (
                part_id is not None
                and "part" in operation
                and operation["part"] != part_id
            ):
                continue
            route.append((op_num, setup_num, setup, operation))
    return route


def _validate_entry(
    entry: dict,
    where: str,
    op_num: int,
    setup_num: int,
    setup: dict,
    operation: dict,
    tool_ids: set[str],
    part_ids: set[str],
    route: list[tuple[int, int, dict, dict]],
) -> tuple[str, str | None, str | None]:
    """Validate one ``drill_entry`` dict; return ``(condition, feature, part_id)``."""
    condition = entry.get("condition")
    if not isinstance(condition, str) or condition not in CONDITIONS:
        raise CheckError(f"{where}.condition: expected 'entry' or 'side'")
    mitigation = entry.get("mitigation")
    if not isinstance(mitigation, str) or mitigation not in MITIGATIONS:
        allowed = ", ".join(sorted(MITIGATIONS))
        raise CheckError(f"{where}.mitigation: expected one of {allowed}")
    if condition not in MITIGATIONS[mitigation]:
        raise CheckError(
            f"{where}: mitigation {mitigation!r} does not apply to "
            f"condition {condition!r}"
        )
    required = {"condition", "mitigation"} | _REQUIRED_BY_MITIGATION[mitigation]
    allowed_keys = required | _OPTIONAL_COMMON
    unknown = entry.keys() - allowed_keys
    if unknown:
        raise CheckError(f"{where}: unknown field(s): {', '.join(sorted(unknown))}")
    missing = required - entry.keys()
    if missing:
        raise CheckError(
            f"{where}: mitigation {mitigation!r} requires {', '.join(sorted(missing))}"
        )
    if "reason" in entry:
        _nonempty_str(entry["reason"], f"{where}.reason")
    feature = (
        _nonempty_str(entry["feature"], f"{where}.feature")
        if "feature" in entry
        else None
    )
    entry_part: str | None = None
    if "part" in entry:
        if not part_ids:
            raise CheckError(f"{where}.part: requires a family plan with [[parts]]")
        entry_part = _nonempty_str(entry["part"], f"{where}.part")
        if entry_part not in part_ids:
            raise CheckError(f"{where}.part: unknown part {entry_part!r}")
    elif part_ids:
        entry_part = operation.get("part") or setup.get("part")

    drill_tool = operation.get("tool")
    if not drill_tool:
        raise CheckError(f"{where}: drill_entry requires an operation tool")

    drilling = operation.get("drilling")
    if mitigation == "milled":
        if drilling == "twist_drill":
            raise CheckError(
                f"{where}: mitigation 'milled' cannot be used on a twist_drill operation"
            )
        return condition, feature, entry_part

    if mitigation == "accepted":
        return condition, feature, entry_part

    if drilling != "twist_drill":
        raise CheckError(
            f"{where}: mitigation {mitigation!r} applies to a twist_drill operation "
            f"(got drilling = {drilling!r})"
        )

    same_setup_before = [
        (n, o) for n, s_num, _s, o in route if s_num == setup_num and n < op_num
    ]
    if mitigation in ("spotted", "flat"):
        key = "spot" if mitigation == "spotted" else "flat"
        prep_tool = _tool_id(entry[key], tool_ids, f"{where}.{key}")
        if prep_tool == drill_tool:
            raise CheckError(
                f"{where}.{key}: {prep_tool!r} cannot be the same tool as the drill"
            )
        matched_prep = [
            n
            for n, o in same_setup_before
            if o.get("tool") == prep_tool and o.get("drilling") != "twist_drill"
        ]
        if not matched_prep:
            raise CheckError(
                f"{where}: no non-twist-drill operation before Op {op_num} in "
                f"Setup {setup_num} loads {key} tool {prep_tool!r}"
            )
        return condition, feature, entry_part

    if mitigation == "plugged":
        plug = _tool_id(entry["plug"], tool_ids, f"{where}.plug")
        if plug == drill_tool:
            raise CheckError(
                f"{where}.plug: {plug!r} cannot be the same tool as the drill"
            )
        used = plug in setup.get("uses", ()) or any(
            o.get("tool") == plug for _n, o in same_setup_before
        )
        if not used:
            raise CheckError(
                f"{where}: Setup {setup_num} does not use plug tool {plug!r} "
                f"(declare uses = [{plug!r}] or load it before Op {op_num})"
            )
        return condition, feature, entry_part

    # mitigation == "drilled_first"
    raw_before = entry["before"]
    if not isinstance(raw_before, list) or not raw_before:
        raise CheckError(f"{where}.before: expected a nonempty array of tool ids")
    seen_before: set[str] = set()
    for idx, item in enumerate(raw_before, 1):
        later_tool = _tool_id(item, tool_ids, f"{where}.before[{idx}]")
        if later_tool == drill_tool:
            raise CheckError(
                f"{where}.before[{idx}]: {later_tool!r} cannot be the drill itself"
            )
        if later_tool in seen_before:
            raise CheckError(f"{where}.before: duplicate tool {later_tool!r}")
        seen_before.add(later_tool)
        first_op = next(
            (n for n, _s_num, _s, o in route if o.get("tool") == later_tool),
            None,
        )
        if first_op is None:
            raise CheckError(
                f"{where}.before: no operation on this route loads tool {later_tool!r}"
            )
        if first_op <= op_num:
            raise CheckError(
                f"{where}: Op {first_op} ({later_tool!r}) runs before Op {op_num} "
                f"({drill_tool!r}); hole would be drilled beside an already-cut void"
            )
    return condition, feature, entry_part


def check(plan: LoadedPlan) -> None:
    """Enforce declared drill-entry/open-side mitigations and CAD/setup hazards."""
    tool_ids = {tool["id"] for tool in plan.data.get("tools", ())}
    part_ids = set(plan.parts)
    hazards_by_part, features_by_part = _collect_manifest_hazards(plan)

    # Precompute routes: None for single-part plans, each part id for family plans.
    routes: dict[str | None, list[tuple[int, int, dict, dict]]] = (
        {pid: _route_ops(plan, pid) for pid in part_ids}
        if part_ids
        else {None: _route_ops(plan, None)}
    )
    all_route = _route_ops(plan, None)

    answered: set[tuple[str | None, str, str]] = set()
    op_num = 0
    for setup_num, setup in enumerate(plan.data["setups"], 1):
        setup_where = f"setup {setup_num} ({setup.get('title', 'untitled')})"
        hex_corner = _has_hex_corner_seating(setup)
        setup_ops = setup["operations"]
        for idx, operation in enumerate(setup_ops):
            op_num += 10
            op_where = f"{setup_where}, Op {op_num}"
            covered_conditions: set[str] = set()
            explicit_flat_solid = False

            if "drill_entry" in operation:
                normalized = _normalize_entries(operation["drill_entry"], op_where)
                if normalized == "flat_solid":
                    explicit_flat_solid = True
                    if not operation.get("tool"):
                        raise CheckError(
                            f"{op_where}.drill_entry: requires an operation tool"
                        )
                else:
                    for e_idx, entry in enumerate(normalized, 1):
                        e_where = (
                            f"{op_where}.drill_entry"
                            if len(normalized) == 1
                            else f"{op_where}.drill_entry[{e_idx}]"
                        )
                        # Pick the route to verify ordering against: if the entry
                        # or op/setup scopes to one part, check that part's route;
                        # for a shared family op, check every serving part's route.
                        target_parts: list[str | None]
                        if not part_ids:
                            target_parts = [None]
                        elif (
                            isinstance(entry.get("part"), str)
                            and entry["part"] in part_ids
                        ):
                            named_part = entry["part"]
                            if not any(
                                n == op_num for n, _sn, _s, _o in routes[named_part]
                            ):
                                raise CheckError(
                                    f"{e_where}.part: Op {op_num} does not serve "
                                    f"part {named_part!r}"
                                )
                            target_parts = [named_part]
                        else:
                            serving = [
                                pid
                                for pid, r in routes.items()
                                if any(n == op_num for n, _sn, _s, _o in r)
                            ]
                            target_parts = serving or [None]

                        condition = ""
                        feature = None
                        for pid in target_parts:
                            route = routes.get(pid, all_route)
                            condition, feature, _ = _validate_entry(
                                entry,
                                e_where,
                                op_num,
                                setup_num,
                                setup,
                                operation,
                                tool_ids,
                                part_ids,
                                route,
                            )
                            covered_conditions.add(condition)
                            if feature is not None:
                                _check_feature_ref(
                                    e_where,
                                    pid,
                                    feature,
                                    condition,
                                    hazards_by_part,
                                    features_by_part,
                                )
                                answered.add((pid, feature, condition))

            # Structured hex-corner entry check: a twist drill in a corner-up
            # hex vise hold enters a corner ridge.
            if hex_corner and operation.get("drilling") == "twist_drill":
                if explicit_flat_solid:
                    raise CheckError(
                        f'{op_where}: vise_hold seating is "hex_corner" (corner '
                        'ridge entry), cannot declare drill_entry = "flat_solid"'
                    )
                if "entry" not in covered_conditions:
                    has_preceding_prep = any(
                        prev.get("tool")
                        and prev.get("drilling") != "twist_drill"
                        and prev.get("speed_kind", "spindle") == "spindle"
                        for prev in setup_ops[:idx]
                    )
                    if not has_preceding_prep:
                        raise CheckError(
                            f"{op_where}: twist drill in a hex_corner vise setup "
                            "enters a corner ridge without a preceding spot/flat "
                            "spindle operation or explicit drill_entry mitigation"
                        )

    # Every CAD-manifest-exported drill hazard must be answered by the plan.
    unanswered: list[str] = []
    for part_id, part_hazards in hazards_by_part.items():
        for feature, conditions in sorted(part_hazards.items()):
            for condition in sorted(conditions):
                if (part_id, feature, condition) not in answered:
                    prefix = f"{part_id}:" if part_id is not None else ""
                    unanswered.append(
                        f"CAD feature {prefix}{feature!r} declares {condition!r} "
                        "drill hazard with no matching drill_entry mitigation"
                    )
    if unanswered:
        raise CheckError("; ".join(unanswered))


def _check_feature_ref(
    where: str,
    part_id: str | None,
    feature: str,
    condition: str,
    hazards_by_part: dict[str | None, dict[str, set[str]]],
    features_by_part: dict[str | None, set[str]],
) -> None:
    if part_id not in features_by_part:
        return
    if feature not in features_by_part[part_id]:
        raise CheckError(
            f"{where}.feature: {feature!r} is not a feature in the CAD manifest"
        )
    part_hazards = hazards_by_part.get(part_id, {})
    if part_hazards and condition not in part_hazards.get(feature, set()):
        raise CheckError(
            f"{where}: CAD manifest feature {feature!r} has no {condition!r} "
            "drill hazard; remove the stale declaration"
        )
