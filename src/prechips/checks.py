"""Declared-input checks: enforcement names and the plan fields each one owns."""

import math
from dataclasses import dataclass
from enum import Enum
from importlib import import_module


class CheckError(ValueError):
    """Declared plan or shop data is missing, unusable or outside a limit."""


def positive_mm(value: object, where: str) -> float:
    """A finite positive TOML number in mm; huge integers refuse, not overflow."""
    if type(value) in (int, float):
        try:
            number = float(value)
        except OverflowError:  # TOML integers are unbounded
            number = math.inf
        if math.isfinite(number) and number > 0:
            return number
    raise CheckError(f"{where}: expected a positive number in mm")


# Relative slack on flute-reach limits: exact inch-to-mm arithmetic
# (e.g. 0.1 * 25.4 + 0.2 * 25.4 vs 0.3 * 25.4) can overshoot by one ULP.
FLUTE_REACH_SLACK = 1e-9


def flute_reach(
    depth_mm: float,
    flute_length_mm: float,
    tool_id: object,
    where: str,
    what: str = "cut",
) -> None:
    """Refuse when ``depth_mm`` exceeds ``flute_length_mm``."""
    if depth_mm <= flute_length_mm * (1 + FLUTE_REACH_SLACK):
        return
    raise CheckError(
        f"{where}: tool {tool_id!r} flutes {flute_length_mm:.6g} mm are shorter than "
        f"the {depth_mm:.6g} mm {what}"
    )


def tool_reach(
    depth_mm: float,
    reach_mm: float,
    tool_id: object,
    where: str,
    what: str = "cut",
) -> None:
    """Refuse when ``depth_mm`` exceeds a reduced-shank tool's ``reach_mm``."""
    if depth_mm <= reach_mm * (1 + FLUTE_REACH_SLACK):
        return
    raise CheckError(
        f"{where}: tool {tool_id!r} reach {reach_mm:.6g} mm is shorter than "
        f"the {depth_mm:.6g} mm {what}"
    )


def reduced_shank_reach(tool: dict, where: str) -> float | None:
    """Validate optional ``shank_diameter_mm`` and ``reach_mm`` on ``tool``.

    Returns the validated ``reach_mm`` when declared, or ``None`` when absent.
    Declaring ``reach_mm`` requires a genuinely reduced shank
    (``shank_diameter_mm < diameter_mm``) so full-shank tools cannot bypass
    ``flute_length_mm``, and requires ``flute_length_mm`` with
    ``reach_mm >= flute_length_mm`` so single-pass axial depth and drill checks
    always have the flute length on record.
    """
    shank = (
        positive_mm(tool["shank_diameter_mm"], f"{where}.shank_diameter_mm")
        if "shank_diameter_mm" in tool
        else None
    )
    if "reach_mm" not in tool:
        return None
    reach = positive_mm(tool["reach_mm"], f"{where}.reach_mm")
    if shank is None:
        raise CheckError(
            f"{where}.reach_mm: requires shank_diameter_mm smaller than diameter_mm"
        )
    if "diameter_mm" not in tool:
        raise CheckError(
            f"{where}.reach_mm: requires diameter_mm to verify shank_diameter_mm "
            "is reduced"
        )
    diameter = positive_mm(tool["diameter_mm"], f"{where}.diameter_mm")
    if shank >= diameter * (1 - FLUTE_REACH_SLACK):
        raise CheckError(
            f"{where}.reach_mm: shank_diameter_mm {shank:.6g} mm must be smaller "
            f"than diameter_mm {diameter:.6g} mm"
        )
    if "flute_length_mm" not in tool:
        raise CheckError(
            f"{where}.reach_mm: requires flute_length_mm to bound cutting length"
        )
    flutes = positive_mm(tool["flute_length_mm"], f"{where}.flute_length_mm")
    if reach < flutes * (1 - FLUTE_REACH_SLACK):
        raise CheckError(
            f"{where}.reach_mm: {reach:.6g} mm is shorter than "
            f"flute_length_mm {flutes:.6g} mm"
        )
    return reach


class Stage(Enum):
    """When a check runs relative to rendering the traveler HTML."""

    PRE_RENDER = "pre_render"
    POST_RENDER = "post_render"


@dataclass(frozen=True)
class Check:
    """One enforcement key; ``module`` exposes ``check(plan: LoadedPlan, ...) -> None``.

    The named fields are accepted by the plan reader and keep exact numbers from
    whole-field bindings. Their contents are validated by the owning check.
    ``config`` names the extra input the check reads: ``"none"``, ``"turning"``
    (the turning config parsed once by the CLI), or ``"profile"`` (the active
    ``Profile``). ``feature`` names a rendering feature (such as
    ``"setup_diagrams"``) that must be enabled when the check is enforced.
    ``stage`` selects whether the check runs before or after rendering HTML.
    """

    module: str
    tool_fields: frozenset[str] = frozenset()
    setup_fields: frozenset[str] = frozenset()
    operation_fields: frozenset[str] = frozenset()
    config: str = "none"
    feature: str | None = None
    stage: Stage = Stage.PRE_RENDER


# Registered checks, run in this order: pre-render checks after stock fit and
# turning, then post-render checks on the rendered HTML before writing output.
# Checks with ``feature=None`` are enforced by both built-in profiles; checks
# declaring a ``feature`` (e.g. ``"setup_diagrams"``) join profiles with it.
CHECKS: dict[str, Check] = {
    "cutting_speeds": Check(
        module="prechips.speeds",
        operation_fields=frozenset({"speed_kind", "cut_diameter_mm"}),
    ),
    "tool_sizing": Check(
        module="prechips.sizing",
        tool_fields=frozenset(
            {
                "diameter_mm",
                "tap_drill_mm",
                "flute_length_mm",
                "shank_diameter_mm",
                "reach_mm",
            }
        ),
        operation_fields=frozenset({"sizing"}),
    ),
    "indexing": Check(module="prechips.indexing", setup_fields=frozenset({"indexing"})),
    "gauge_capability": Check(
        module="prechips.gauges",
        setup_fields=frozenset({"gauge_checks"}),
        operation_fields=frozenset({"gauge_checks"}),
    ),
    "lathe_holding": Check(
        module="prechips.lathe",
        setup_fields=frozenset({"lathe_hold"}),
        operation_fields=frozenset({"load_diameter_mm"}),
    ),
    "vise_holding": Check(
        module="prechips.vise", setup_fields=frozenset({"vise_hold"})
    ),
    "milling_deflection": Check(
        module="prechips.milling",
        tool_fields=frozenset(
            {
                "helix_deg",
                "axial_ratio",
                "axial_direction",
                "maker_chip_load_mm_per_tooth",
                "maker_chip_load_source",
            }
        ),
        setup_fields=frozenset({"beam"}),
        operation_fields=frozenset({"beam", "milling_cuts"}),
        config="turning",
    ),
    "machine_capacity": Check(
        module="prechips.capacity", setup_fields=frozenset({"envelope"})
    ),
    "drill_pecking": Check(
        module="prechips.pecking",
        operation_fields=frozenset(
            {"drilling", "hole_depth_mm", "peck", "peck_reason"}
        ),
        config="turning",
    ),
    "turning_inserts": Check(module="prechips.inserts", config="turning"),
    "availability": Check(
        module="prechips.availability",
        setup_fields=frozenset({"uses"}),
        operation_fields=frozenset({"uses"}),
    ),
    "op_references": Check(module="prechips.op_refs"),
    "drill_entry": Check(
        module="prechips.drill_entry",
        operation_fields=frozenset({"drill_entry"}),
    ),
    "work_lines": Check(module="prechips.work_lines", config="profile"),
    "diagram_clipping": Check(
        module="prechips.diagram_clip",
        feature="setup_diagrams",
        stage=Stage.POST_RENDER,
    ),
}


def fields(kind: str) -> frozenset[str]:
    """Plan fields of one kind (tool, setup or operation) owned by any check."""
    return frozenset().union(
        *(getattr(check, f"{kind}_fields") for check in CHECKS.values())
    )


def run(
    name: str,
    plan,
    turning_config: dict | None = None,
    *,
    profile=None,
    html: str | None = None,
) -> None:
    """Run one check; a refusal names the check and its explicit opt-out."""
    check = CHECKS[name]
    module = import_module(check.module)
    arguments: list = []
    if check.config == "turning":
        arguments.append(turning_config)
    elif check.config == "profile":
        arguments.append(profile)
    if check.stage is Stage.POST_RENDER:
        arguments.append(html)
    try:
        module.check(plan, *arguments)
    except CheckError as error:
        raise CheckError(
            f"{name}: {error}. Use --disable-check {name} or a custom profile "
            "to opt out."
        ) from error
