"""Tool sizing: declared operation tool diameters against drawing bands or tap drills.

Every operation with a tool declares ``sizing``: ``"other"`` or a table. The
check compares the selected tool only; it never searches for a nearer tool.
A ``band`` holds the tool's diameter inside a drawing band. A ``ref`` is a
hole the drawing prints at the size of the tool that makes it, with no band
(a reamer's size, accepted by trying the hole's mate): the tool's diameter
must be that size (``ref_mm``, within ``REF_TOLERANCE_MM``).
Either may also declare the cut's ``depth_mm``: the tool's ``flute_length_mm``
must reach it so a full-size shank never enters the hole it cuts, unless the
tool declares a reduced-shank ``reach_mm`` (requiring ``shank_diameter_mm <
diameter_mm`` and ``flute_length_mm <= reach_mm``) on a non-twist-drill
operation (``drilling != "twist_drill"``). Twist drills always check
``flute_length_mm``.
"""

from prechips.checks import (
    CheckError,
    flute_reach,
    positive_mm,
    reduced_shank_reach,
    tool_reach,
)
from prechips.traveler import LoadedPlan

# Archived op_chain criterion: tap-drill lengths agree within absolute 1e-6 mm.
TAP_DRILL_TOLERANCE_MM = 1e-6
# A tool's size against a size the drawing prints to .0001 in: they agree to
# far finer than that (manifest and shop both convert from inches).
REF_TOLERANCE_MM = 1e-3


def _keys(table: dict, allowed: set[str], where: str) -> None:
    unknown = table.keys() - allowed
    if unknown:
        raise CheckError(f"{where}: unknown field(s): {', '.join(sorted(unknown))}")


def _tool_size(tool: dict, field: str, where: str) -> float:
    if field not in tool:
        raise CheckError(f"{where}: tool {tool['id']!r} {field} is not declared")
    return tool[field]


def check(plan: LoadedPlan) -> None:
    tools = {tool["id"]: tool for tool in plan.data["tools"]}
    reaches: dict[str, float | None] = {}
    for tool_id, tool in tools.items():
        for field in ("diameter_mm", "tap_drill_mm", "flute_length_mm"):
            if field in tool:
                positive_mm(tool[field], f"tool {tool_id!r} {field}")
        reaches[tool_id] = reduced_shank_reach(tool, f"tool {tool_id!r}")
    number = 0
    for setup_index, setup in enumerate(plan.data["setups"], 1):
        where = f"setup {setup_index} ({setup['title']})"
        for operation in setup["operations"]:
            number += 10
            op_where = f"{where}, Op {number}"
            tool_id = operation.get("tool")
            sizing = operation.get("sizing")
            if not tool_id:
                if sizing is not None:
                    raise CheckError(f"{op_where}: sizing declared without a tool")
                continue
            if sizing is None:
                raise CheckError(
                    f"{op_where}: tool {tool_id!r} requires sizing "
                    '("other", band, ref or tap_drill)'
                )
            if sizing == "other":
                continue
            if not isinstance(sizing, dict):
                raise CheckError(f'{op_where}: sizing must be "other" or a table')
            _check_sizing(
                sizing,
                tools[tool_id],
                tools,
                reaches[tool_id],
                operation.get("drilling"),
                f"{op_where}, sizing",
            )


def _check_depth(
    sizing: dict, tool: dict, reach: float | None, drilling: str | None, where: str
) -> None:
    """A sized tool's reach (or a twist drill's flutes) over ``depth_mm``."""
    if "depth_mm" not in sizing:
        return
    depth = positive_mm(sizing["depth_mm"], f"{where}.depth_mm")
    if reach is not None and drilling != "twist_drill":
        tool_reach(depth, reach, tool["id"], where)
        return
    flutes = _tool_size(tool, "flute_length_mm", where)
    flute_reach(depth, flutes, tool["id"], where)


def _check_sizing(
    sizing: dict,
    tool: dict,
    tools: dict,
    reach: float | None,
    drilling: str | None,
    where: str,
) -> None:
    kind = sizing.get("kind")
    if kind == "band":
        _keys(sizing, {"kind", "band_mm", "depth_mm"}, where)
        band = sizing.get("band_mm")
        if not isinstance(band, list) or len(band) != 2:
            raise CheckError(f"{where}.band_mm: expected [low, high] in mm")
        low = positive_mm(band[0], f"{where}.band_mm")
        high = positive_mm(band[1], f"{where}.band_mm")
        if low > high:
            raise CheckError(f"{where}.band_mm: reversed band {low:.6g}–{high:.6g} mm")
        diameter = _tool_size(tool, "diameter_mm", where)
        if not low <= diameter <= high:
            raise CheckError(
                f"{where}: tool {tool['id']!r} diameter {diameter:.6g} mm is "
                f"outside band {low:.6g}–{high:.6g} mm"
            )
        _check_depth(sizing, tool, reach, drilling, where)
        return
    if kind == "ref":
        _keys(sizing, {"kind", "ref_mm", "depth_mm"}, where)
        size = positive_mm(sizing.get("ref_mm"), f"{where}.ref_mm")
        diameter = _tool_size(tool, "diameter_mm", where)
        if abs(diameter - size) > REF_TOLERANCE_MM:
            raise CheckError(
                f"{where}: tool {tool['id']!r} diameter {diameter:.6g} mm is "
                f"not the {size:.6g} mm the drawing prints"
            )
        _check_depth(sizing, tool, reach, drilling, where)
        return
    if kind == "tap_drill":
        _keys(sizing, {"kind", "tap"}, where)
        tap_id = sizing.get("tap")
        if not isinstance(tap_id, str) or tap_id not in tools:
            raise CheckError(f"{where}.tap: unknown tool {tap_id!r}")
        tap_drill = _tool_size(tools[tap_id], "tap_drill_mm", where)
        diameter = _tool_size(tool, "diameter_mm", where)
        if abs(diameter - tap_drill) <= TAP_DRILL_TOLERANCE_MM:
            return
        raise CheckError(
            f"{where}: tool {tool['id']!r} diameter {diameter:.6g} mm does not "
            f"match tap {tap_id!r} tap drill {tap_drill:.6g} mm"
        )
    raise CheckError(f"{where}.kind: expected band, ref or tap_drill")
