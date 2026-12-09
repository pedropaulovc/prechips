"""Availability: what each setup waits for, from the shop's inventory.

A shop whose ``[sheet]`` table names an ``inventory`` (a TOML file, or a
directory whose files merge as a shop directory's do) owns every status: a
record ``[<section>.<key>] status = "..."`` gives the status of the shop record
with the same key. Stock looks in the inventory's ``stock`` section; a tool,
gauge, holder, insert or cutting fluid in any other section, where a key in
two sections is refused. With an inventory, no plan entry or shop record
states a ``status`` of its own: one fact, one place.

A setup uses each tool an operation names in ``tool`` (an indexable tool's
holder and insert with it), each gauge its ``gauge_checks`` read, each shop
bond its ``beam.bond.ref`` references, each plan
tool its own or an operation's ``uses`` lists (an item the text names but no
structured field does), each non-dry cutting fluid its operations' ``fluid``
(else their settings') and its text and pictures name (text outside any setup
counts toward the first), and the plan's stock (its first setup). Each item
not on hand joins one row of the sheet's "This job" notes, by status, after the
plan's own rows: "To buy" (to order), "Bought, not received" and "To make",
the items grouped by the setups that use them (``Setups 2–5: ...``).

The ``availability`` check verifies referenced shop bond keys exist in
``shop.bonds``, refuses a used item the inventory does not record,
a plan tool no setup uses, and a gauge or bond not on hand without a printable
name (the sheet would have no name to print for it).
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from prechips import shop as shop_records
from prechips.checks import CheckError
from prechips.shop import STATUSES

if TYPE_CHECKING:
    from prechips.traveler import LoadedPlan

# Row label per status, in the order rows print; "on_hand" prints no row.
ROWS = {
    "to_order": "To buy",
    "not_received": "Bought, not received",
    "to_make": "To make",
}
assert set(STATUSES) == {"on_hand", *ROWS}


# Inventory sections that hold no item statuses: stock is looked up apart,
# and measured_cuts keys name cutting settings (the traveler's proven marks).
NOT_ITEMS = frozenset({"stock", "measured_cuts"})


class InventoryError(ValueError):
    """The inventory cannot be read, or holds a key twice."""


@dataclass
class Item:
    """One inventory key a setup uses; ``status`` is None when unrecorded."""

    key: str
    label: str | None
    status: str | None
    setups: set[int] = field(default_factory=set)
    kind: str = "tool"


def load_inventory(path: Path) -> tuple[dict, list[Path]]:
    """Section -> key -> record over one file or a directory's ``*.toml``
    (names starting with ``.`` skipped); a key in two files is refused, as a
    shop directory refuses it."""
    if path.is_dir():
        files = sorted(
            file
            for file in path.glob("*.toml")
            if file.is_file() and not file.name.startswith(".")
        )
        if not files:
            raise InventoryError(f"inventory {path}: no .toml files in the directory")
    elif path.is_file():
        files = [path]
    else:
        raise InventoryError(f"inventory {path}: no such file or directory")
    merged: dict[str, dict] = {}
    first: dict[tuple[str, str], Path] = {}
    for file in files:
        try:
            document = tomllib.loads(file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
            raise InventoryError(f"inventory {file}: {error}") from error
        for section, records in document.items():
            if not isinstance(records, dict):
                raise InventoryError(
                    f"inventory {file.name}: {section} is not a table of records"
                )
            table = merged.setdefault(section, {})
            for key, record in records.items():
                seen = first.setdefault((section, key), file)
                if seen != file:
                    raise InventoryError(
                        f"inventory {section}.{key}: in both {seen.name} and {file.name}"
                    )
                table[key] = record
    return merged, files


def status(inventory: dict, key: str, *, stock: bool = False) -> str | None:
    """The status the inventory records under ``key``, or None."""
    if stock:
        found = [("stock", inventory.get("stock", {}).get(key))]
    else:
        found = [
            (section, records[key])
            for section, records in inventory.items()
            if section not in NOT_ITEMS and isinstance(records, dict) and key in records
        ]
        if len(found) > 1:
            raise InventoryError(
                f"inventory: {key!r} is in both {found[0][0]} and {found[1][0]}"
            )
    record = found[0][1] if found else None
    if record is None:
        return None
    where = f"{found[0][0]}.{key}"
    if not isinstance(record, dict):
        raise InventoryError(f"inventory {where}: expected a table")
    if "status" not in record:
        return None
    value = record["status"]
    if value not in STATUSES:
        raise InventoryError(
            f"inventory {where}.status: expected {', '.join(STATUSES)}, not {value!r}"
        )
    return value


def setups_phrase(numbers: set[int]) -> str:
    """``Setup 3``, ``Setups 2 and 3``, ``Setups 2–5``, ``Setups 2, 3, 6 and 7``."""
    ordered = sorted(numbers)
    if len(ordered) == 1:
        return f"Setup {ordered[0]}"
    runs: list[list[int]] = []
    for number in ordered:
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    parts = [
        f"{run[0]}–{run[-1]}" if len(run) >= 3 else ", ".join(map(str, run))
        for run in runs
    ]
    text = ", ".join(parts)
    if "," in text:
        head, _, tail = text.rpartition(", ")
        text = f"{head} and {tail}"
    return f"Setups {text}"


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def uses(table: dict, where: str, tool_ids: set[str]) -> list[str]:
    from prechips.traveler import PlanError

    names = table.get("uses", [])
    if not isinstance(names, list) or any(
        not isinstance(name, str) or not name.strip() for name in names
    ):
        raise PlanError(f"{where}.uses: expected an array of tool ids")
    for name in names:
        if name not in tool_ids:
            raise PlanError(f"{where}.uses: unknown tool {name!r}")
    if len(set(names)) != len(names):
        raise PlanError(f"{where}.uses: a tool is listed twice")
    return names


def _gauges(table: dict) -> list[str]:
    checks = table.get("gauge_checks")
    if not isinstance(checks, list):
        return []
    return [
        check["gauge"]
        for check in checks
        if isinstance(check, dict) and isinstance(check.get("gauge"), str)
    ]


def _bonds(table: dict) -> list[str]:
    beam = table.get("beam")
    if not isinstance(beam, dict):
        return []
    bond = beam.get("bond")
    if isinstance(bond, dict) and isinstance(bond.get("ref"), str):
        return [bond["ref"]]
    return []


def derive(
    plan: dict,
    inventory: dict,
    tool_refs: dict[str, str],
    stock_keys: list[str],
    fluids: list[tuple[int, str, str]],
    shop: dict | None = None,
) -> dict:
    """Bind every plan tool's and stock record's inventory status into the
    plan and return ``{"items": [...], "unused": [...], "rows": [[label,
    text], ...]}``. Stock keys and the other sections' keys are apart, as the
    inventory keeps them; a plan tool without a ``ref`` is its own item.
    ``fluids`` holds each non-dry fluid a setup uses: (setup, key, name)."""
    tools = {tool["id"]: tool for tool in plan.get("tools", [])}
    items: dict[tuple[str, str], Item] = {}
    statuses: dict[tuple[str, str], str | None] = {}
    used_tools: set[str] = set()
    indexable_parts: dict[str, str] = {}

    def lookup(space: str, key: str) -> str | None:
        if (space, key) not in statuses:
            statuses[space, key] = (
                None
                if space == "unkeyed"
                else status(inventory, key, stock=space == "stock")
            )
        return statuses[space, key]

    def item(
        space: str,
        key: str,
        label: str | None,
        kind: str,
        plain: str | None = None,
        *,
        part_role: str | None = None,
    ) -> Item:
        """The item under ``key``; ``plain`` names it when two tools that
        share it (one holder, two inserts) would name it apart."""
        entry = items.get((space, key))
        if entry is not None and (kind == "fluid") != (entry.kind == "fluid"):
            raise InventoryError(
                f"{key!r} is the key of both a cutting fluid and a tool, gauge or bond"
            )
        if entry is not None and {kind, entry.kind} == {"gauge", "bond"}:
            raise InventoryError(f"{key!r} is the key of both a gauge and a bond")
        if space == "shop":
            if kind in ("gauge", "bond") and key in indexable_parts:
                raise InventoryError(
                    f"{key!r} is the key of both a turning {indexable_parts[key]} and a {kind}"
                )
            if (
                part_role is not None
                and entry is not None
                and entry.kind in ("gauge", "bond")
            ):
                raise InventoryError(
                    f"{key!r} is the key of both a turning {part_role} and a {entry.kind}"
                )
            if part_role is not None:
                indexable_parts[key] = part_role
        if entry is None:
            entry = items[space, key] = Item(key, label, lookup(space, key), kind=kind)
        elif entry.label is None:
            entry.label = label
        elif label is not None and entry.label != label and plain is not None:
            entry.label = plain
        if kind in ("gauge", "bond"):
            # A gauge or bond stays one whichever field or setup reached it first.
            entry.kind = kind
        return entry

    def tool_label(tool: dict) -> str:
        return tool.get("name") or tool["description"]

    def use_tool(tool_id: str, number: int, kind: str = "tool") -> None:
        used_tools.add(tool_id)
        tool = tools[tool_id]
        if "insert" in tool:
            holder, insert = tool["holder"], tool["insert"]
            held = holder.get("name") or holder["description"]
            grade = f" {insert['grade']}" if "grade" in insert else ""
            named = f", {insert['name']}" if "name" in insert else ""
            cut = f"{insert['iso']}{grade}{named}"
            item(
                "shop",
                holder["key"],
                f"{tool_label(tool)}'s holder ({held})",
                kind,
                held,
                part_role="holder",
            ).setups.add(number)
            item(
                "shop",
                insert["key"],
                f"{tool_label(tool)}'s insert ({cut})",
                kind,
                f"Insert ({cut})",
                part_role="insert",
            ).setups.add(number)
        elif tool_id in tool_refs:
            item("shop", tool_refs[tool_id], tool_label(tool), kind).setups.add(number)
        else:
            item("unkeyed", tool_id, tool_label(tool), "unkeyed").setups.add(number)

    by_ref: dict[str, list[str]] = {}
    for tool_id, ref in tool_refs.items():
        # An indexable tool's own key is never an inventory item.
        if "insert" not in tools[tool_id]:
            by_ref.setdefault(ref, []).append(tool_id)
    bonds_table = shop.get("bonds") if isinstance(shop, dict) else None
    setups = plan.get("setups", [])
    for number, setup in enumerate(setups, 1):
        for table in (setup, *setup.get("operations", [])):
            if isinstance(table.get("tool"), str) and table["tool"] in tools:
                use_tool(table["tool"], number)
            for tool_id in table.get("uses", []):
                use_tool(tool_id, number)
            for gauge in _gauges(table):
                for tool_id in by_ref.get(gauge, []):
                    use_tool(tool_id, number, "gauge")
                if gauge not in by_ref:
                    item("shop", gauge, None, "gauge").setups.add(number)
            for bond_ref in _bonds(table):
                if bond_ref in by_ref:
                    for tool_id in by_ref[bond_ref]:
                        use_tool(tool_id, number, "bond")
                    continue
                record = (
                    bonds_table.get(bond_ref) if isinstance(bonds_table, dict) else None
                )
                label = next(
                    (
                        text
                        for field in ("name", "description")
                        if isinstance(record, dict)
                        and isinstance(text := record.get(field), str)
                        and text.strip()
                    ),
                    None,
                )
                item("shop", bond_ref, label, "bond").setups.add(number)
    for number, key, name in fluids:
        item("shop", key, name, "fluid").setups.add(number)
    if setups:
        for key, record in zip(stock_keys, plan.get("stock_refs", []), strict=True):
            label = record.get("name") or record["description"]
            item("stock", key, label, "stock").setups.add(1)

    # The tools table, its holder and insert lines and the stock marks print
    # the inventory's status.
    for tool_id, tool in tools.items():
        if "insert" in tool:
            for part in (tool["holder"], tool["insert"]):
                found = lookup("shop", part["key"])
                if found is not None:
                    part["status"] = found
        elif tool_id in tool_refs:
            found = lookup("shop", tool_refs[tool_id])
            if found is not None:
                tool["status"] = found
    stock = plan.get("stock_refs", [])
    for index, key in enumerate(stock_keys):
        found = lookup("stock", key)
        if found is not None:
            # A copy: the shop's own record holds no status.
            stock[index] = stock[index] | {"status": found}

    rows = []
    for state, label in ROWS.items():
        groups: dict[tuple[int, ...], list[str]] = {}
        for entry in items.values():
            if entry.status == state and entry.label is not None:
                groups.setdefault(tuple(sorted(entry.setups)), []).append(entry.label)
        if groups:
            text = "; ".join(
                f"{setups_phrase(set(numbers))}: {_and(names)}"
                for numbers, names in sorted(groups.items())
            )
            rows.append([label, f"{text}."])
    return {
        "items": list(items.values()),
        "unused": [tool_id for tool_id in tools if tool_id not in used_tools],
        "rows": rows,
    }


def _check_bond_refs(plan: LoadedPlan) -> None:
    """Verify every referenced ``beam.bond.ref`` names a valid shop bond record."""
    operation_number = 0
    for index, setup in enumerate(plan.data.get("setups", []), 1):
        where = f"setup {index} ({setup.get('title', 'untitled')})"
        tables = [(setup, where)]
        for operation in setup.get("operations", []):
            operation_number += 10
            tables.append((operation, f"{where}, Op {operation_number}"))
        for table, at in tables:
            beam = table.get("beam")
            if not isinstance(beam, dict):
                continue
            bond = beam.get("bond")
            if isinstance(bond, dict) and "ref" in bond:
                shop_records.record(
                    plan.shop_data, "bonds", bond["ref"], f"{at}.beam.bond.ref"
                )


def check(plan: LoadedPlan) -> None:
    _check_bond_refs(plan)
    derived = plan.data.get("availability")
    if derived is None:
        return
    for entry in derived["items"]:
        where = setups_phrase(entry.setups)
        if entry.kind == "unkeyed":
            raise CheckError(
                f"tool {entry.key!r} ({where}) names no shop record, so the "
                "inventory gives it no status: give it a ref"
            )
        if entry.status is None:
            raise CheckError(
                f"{entry.kind} {entry.key!r} ({where}) has no status in the inventory"
            )
        if entry.label is None and entry.status != "on_hand":
            if entry.kind == "bond":
                raise CheckError(
                    f"bond {entry.key!r} ({where}) is {entry.status.replace('_', ' ')}: "
                    f"set name or description on shop.bonds.{entry.key} "
                    "(or list it in [[tools]]) so the sheet can name it"
                )
            raise CheckError(
                f"gauge {entry.key!r} ({where}) is {entry.status.replace('_', ' ')}: "
                "list it in [[tools]] (ref = the gauge, with a shop [tools.<gauge>] "
                "record) so the sheet can name it"
            )
    if derived["unused"]:
        raise CheckError(
            f"tool {derived['unused'][0]!r} is used by no setup: name it in an "
            "operation's tool or a setup's or operation's uses"
        )
