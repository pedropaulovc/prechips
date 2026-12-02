"""What a cut is made in: a plan's material fields, set per plan, setup or
operation.

Three fields name the material: ``material_key`` (the shop's settings and
cutting-fluid groups), ``turning_material`` (turning_deflection and
turning_inserts) and ``milling_material`` (milling_deflection; a milling cut's
own ``material`` still wins), the last two the turning config's names. Each
may sit on the plan, on a setup and on an operation; an operation's replaces
its setup's, which replaces the plan's. Every reader asks ``resolve``.
"""

FIELDS = ("material_key", "turning_material", "milling_material")


def resolve(
    field: str, plan: dict, setup: dict | None = None, operation: dict | None = None
) -> str | None:
    """``field`` as it applies to ``operation`` in ``setup`` (either may be
    None for plan-wide text), or None when no level sets it."""
    for table in (operation, setup, plan):
        if table is not None and field in table:
            return table[field]
    return None


def changed(plan: dict, setup: dict) -> tuple[str, str, str, str | None] | None:
    """Why the setup cuts another material than the plan's, if it does:
    ``(where, field, value, replaced)``, ``where`` being ``""`` for the setup
    itself or ``".operations[N]"``. A value differs from the one it replaces;
    where the plan sets none, every value set in a setup differs (``replaced``
    None) once the plan's operations are cut in two or more."""
    for field in FIELDS:
        outer = plan.get(field)
        own = setup.get(field, outer)
        if outer is not None and own != outer:
            return "", field, own, outer
        for index, operation in enumerate(setup["operations"], 1):
            value = operation.get(field, own)
            if own is not None and value != own:
                return f".operations[{index}]", field, value, own
        if outer is not None or len(_values(plan, field)) < 2:
            continue
        if own is not None:
            return "", field, own, None
        for index, operation in enumerate(setup["operations"], 1):
            if field in operation:
                return f".operations[{index}]", field, operation[field], None
    return None


def _values(plan: dict, field: str) -> set[str]:
    """Every value ``field`` takes on one of the plan's operations."""
    return {
        resolve(field, plan, setup, operation)
        for setup in plan["setups"]
        for operation in setup["operations"]
    } - {None}
