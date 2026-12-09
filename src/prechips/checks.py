"""Declared-input checks: enforcement names and the plan fields each one owns."""

import math
from dataclasses import dataclass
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


@dataclass(frozen=True)
class Check:
    """One enforcement key; ``module`` exposes ``check(plan: LoadedPlan) -> None``.

    The named fields are accepted by the plan reader and keep exact numbers from
    whole-field bindings. Their contents are validated by the owning check.
    ``config`` names the coefficient file the check reads: ``"none"``, or
    ``"turning"`` to also receive the turning config the CLI parsed once
    (packaged defaults with any override).
    """

    module: str
    tool_fields: frozenset[str] = frozenset()
    setup_fields: frozenset[str] = frozenset()
    operation_fields: frozenset[str] = frozenset()
    config: str = "none"


# Enforced by both built-in profiles, in this order, after stock fit and turning.
CHECKS: dict[str, Check] = {
    "cutting_speeds": Check(
        module="prechips.speeds",
        operation_fields=frozenset({"speed_kind", "cut_diameter_mm"}),
    ),
    "tool_sizing": Check(
        module="prechips.sizing",
        tool_fields=frozenset({"diameter_mm", "tap_drill_mm", "flute_length_mm"}),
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
}


def fields(kind: str) -> frozenset[str]:
    """Plan fields of one kind (tool, setup or operation) owned by any check."""
    return frozenset().union(
        *(getattr(check, f"{kind}_fields") for check in CHECKS.values())
    )


def run(name: str, plan, turning_config: dict | None = None) -> None:
    """Run one check; a refusal names the check and its explicit opt-out."""
    check = CHECKS[name]
    module = import_module(check.module)
    arguments = (turning_config,) if check.config == "turning" else ()
    try:
        module.check(plan, *arguments)
    except CheckError as error:
        raise CheckError(
            f"{name}: {error}. Use --disable-check {name} or a custom profile "
            "to opt out."
        ) from error
