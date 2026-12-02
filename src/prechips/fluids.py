"""Cutting fluids: the shop's products and its material × operation table.

A shop's ``[fluids.<key>]`` records name each product (``name``, and
``status`` as tools record it); each ``[cutting_fluids.<group>]`` lists its
``materials`` (``material_key`` values, the plan's, a setup's or an
operation's, and setting ``material`` values) and,
under every other key, an operation's fluid: a ``[fluids]`` key or ``"dry"``.
A plan names a fluid only by reference, ``"<operation>"`` through the group
holding the material or ``"<group>.<operation>"``, never by product. The
whole table is validated once, when the first reference is resolved.
"""

import re

from prechips.shop import STATUSES

DRY = "dry"
_NAME = re.compile(r"[a-z][a-z0-9_]*")
_REF = re.compile(r"(?:([a-z][a-z0-9_]*)\.)?([a-z][a-z0-9_]*)")


class FluidError(ValueError):
    """A fluid reference or the shop's fluid tables cannot be used."""


def _table(shop: dict, section: str) -> dict:
    table = shop.get(section, {})
    if not isinstance(table, dict):
        raise FluidError(f"shop.{section}: expected a table")
    return table


def _read(shop: dict) -> tuple[dict[str, str], dict[str, dict[str, str]], dict]:
    """Each fluid's name, each group's operations and each material's group."""
    names = {}
    for key, record in _table(shop, "fluids").items():
        where = f"shop.fluids.{key}"
        if key == DRY:
            raise FluidError(f'{where}: "dry" means no fluid; name the product')
        if not isinstance(record, dict):
            raise FluidError(f"{where}: expected a table")
        unknown = record.keys() - {"name", "status"}
        if unknown:
            raise FluidError(f"{where}: unknown field(s): {', '.join(sorted(unknown))}")
        name = record.get("name")
        if not isinstance(name, str) or not name.strip():
            raise FluidError(f"{where}.name: expected a nonempty string")
        if "status" in record and record["status"] not in STATUSES:
            raise FluidError(f"{where}.status: expected {' or '.join(STATUSES)}")
        names[key] = name
    groups: dict[str, dict[str, str]] = {}
    owners: dict[str, str] = {}
    table = _table(shop, "cutting_fluids")
    if not table:
        raise FluidError("shop.cutting_fluids: the shop has no cutting fluid table")
    for group, record in table.items():
        where = f"shop.cutting_fluids.{group}"
        if not _NAME.fullmatch(group):
            raise FluidError(
                f"{where}: expected a lower-case name of letters, digits and _"
            )
        if not isinstance(record, dict):
            raise FluidError(f"{where}: expected a table")
        materials = record.get("materials")
        if (
            not isinstance(materials, list)
            or not materials
            or any(not isinstance(item, str) or not item.strip() for item in materials)
            or len(set(materials)) != len(materials)
        ):
            raise FluidError(
                f"{where}.materials: expected a nonempty array of distinct material keys"
            )
        for material in materials:
            if material in owners:
                raise FluidError(
                    f"{where}.materials: {material!r} is also in "
                    f"cutting_fluids.{owners[material]}; a material is in one group"
                )
            owners[material] = group
        operations = {}
        for operation, value in record.items():
            if operation == "materials":
                continue
            if not _NAME.fullmatch(operation):
                raise FluidError(
                    f"{where}.{operation}: expected an operation name of "
                    "lower-case letters, digits and _"
                )
            if value != DRY and (not isinstance(value, str) or value not in names):
                raise FluidError(
                    f'{where}.{operation}: expected "dry" or a [fluids] key, not {value!r}'
                )
            operations[operation] = value
        groups[group] = operations
    return names, groups, owners


class Fluids:
    """A shop's fluid tables, read on the first reference."""

    def __init__(self, shop: dict | None) -> None:
        # None: the plan names no shop, so any reference is refused.
        self._shop = shop
        self._tables: tuple | None = None

    def resolve(self, ref: object, material: str | None, where: str) -> tuple[str, str]:
        """``(key, printed)`` for a reference: the fluid's key and name, or
        ``("dry", "dry")``."""
        if self._shop is None:
            raise FluidError(f"{where}: fluid {ref!r} requires plan.shop")
        if self._tables is None:
            self._tables = _read(self._shop)
        names, groups, owners = self._tables
        match = _REF.fullmatch(ref) if isinstance(ref, str) else None
        if match is None:
            raise FluidError(
                f"{where}: expected an operation or group.operation, not {ref!r}"
            )
        group, operation = match.groups()
        if group is None:
            if not material:
                raise FluidError(
                    f"{where}: fluid {ref!r} names no group and there is no "
                    f"material_key to find one by; write group.{operation}"
                )
            if material not in owners:
                raise FluidError(
                    f"{where}: fluid {ref!r}: material {material!r} is in no "
                    "cutting_fluids group"
                )
            group = owners[material]
        elif group not in groups:
            raise FluidError(
                f"{where}: fluid {ref!r}: unknown cutting_fluids group {group!r}"
            )
        if operation not in groups[group]:
            raise FluidError(
                f"{where}: fluid {ref!r}: cutting_fluids.{group} has no "
                f"operation {operation!r}"
            )
        key = groups[group][operation]
        return key, DRY if key == DRY else names[key]
