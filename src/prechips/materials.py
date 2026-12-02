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


def changed(plan: dict, setup: dict) -> tuple[str, str, str] | None:
    """The first field the setup, or one of its operations, sets to another
    value than the one it replaces: ``(field, value, replaced)``. A level that
    sets a field nothing above it sets replaces nothing."""
    for field in FIELDS:
        outer = plan.get(field)
        own = setup.get(field, outer)
        if outer is not None and own != outer:
            return field, own, outer
        for operation in setup["operations"]:
            value = operation.get(field, own)
            if own is not None and value != own:
                return field, value, own
    return None
