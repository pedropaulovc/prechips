"""Availability: what each setup waits for, from the shop's inventory.

A shop whose ``[sheet]`` table names an ``inventory`` (a TOML file, or a
directory whose files merge as a shop directory's do) owns every status: a
record ``[<section>.<key>] status = "..."`` gives the status of the shop record
with the same key. Stock looks in the inventory's ``stock`` section; a tool,
gauge, holder or insert in any other section, where a key in two sections is
refused. With an inventory, no plan entry or shop record states a ``status``
of its own: one fact, one place.

A setup uses each tool an operation names in ``tool`` (an indexable tool's
holder and insert with it), each gauge its ``gauge_checks`` read, each plan
tool its own or an operation's ``uses`` lists (an item the text names but no
structured field does), and the plan's stock (its first setup). Each item not
on hand joins one row of the sheet's "This job" notes, by status, after the
plan's own rows: "To buy" (to order), "Bought, not received" and "To make",
the items grouped by the setups that use them (``Setups 2–5: ...``).

The ``availability`` check refuses a used item the inventory does not record,
a plan tool no setup uses, and a gauge not on hand that no plan tool names
(the sheet would have no name to print for it).
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from prechips.checks import CheckError

if TYPE_CHECKING:
    from prechips.traveler import LoadedPlan

# Row label per status, in the order rows print; "on_hand" prints no row.
ROWS = {
    "to_order": "To buy",
    "not_received": "Bought, not received",
    "to_make": "To make",
}
STATUSES = ("on_hand", *ROWS)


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
            if section != "stock" and isinstance(records, dict) and key in records
        ]
        if len(found) > 1:
            raise InventoryError(
                f"inventory: {key!r} is in both {found[0][0]} and {found[1][0]}"
            )
    record = found[0][1] if found else None
    if not isinstance(record, dict) or "status" not in record:
        return None
    value = record["status"]
    if value not in STATUSES:
        where = f"{'stock' if stock else found[0][0]}.{key}"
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


def derive(
    plan: dict,
    inventory: dict,
    tool_refs: dict[str, str],
    stock_keys: list[str],
) -> dict:
    """Bind every used item's inventory status into the plan and return
    ``{"items": [...], "unused": [...], "rows": [[label, text], ...]}``."""
    tools = {tool["id"]: tool for tool in plan.get("tools", [])}
    items: dict[str, Item] = {}
    used_tools: set[str] = set()

    def item(key: str, label: str | None, kind: str = "tool") -> Item:
        if key not in items:
            items[key] = Item(key, label, status(inventory, key, stock=kind == "stock"))
            items[key].kind = kind
        elif items[key].label is None:
            items[key].label = label
        return items[key]

    def tool_label(tool: dict) -> str:
        return tool.get("name") or tool["description"]

    def use_tool(tool_id: str, number: int) -> None:
        used_tools.add(tool_id)
        tool = tools[tool_id]
        if "insert" in tool:
            holder, insert = tool["holder"], tool["insert"]
            grade = f" {insert['grade']}" if "grade" in insert else ""
            named = f", {insert['name']}" if "name" in insert else ""
            item(
                holder["key"],
                f"{tool_label(tool)}'s holder ({holder.get('name') or holder['description']})",
            ).setups.add(number)
            item(
                insert["key"],
                f"{tool_label(tool)}'s insert ({insert['iso']}{grade}{named})",
            ).setups.add(number)
        elif tool_id in tool_refs:
            item(tool_refs[tool_id], tool_label(tool)).setups.add(number)
        else:
            # A plan's own tool has no inventory key: unrecorded.
            entry = items.setdefault(
                f"tool:{tool_id}", Item(tool_id, tool_label(tool), None)
            )
            entry.kind = "unkeyed"
            entry.setups.add(number)

    tool_ids = set(tools)
    by_ref = {ref: tool_id for tool_id, ref in tool_refs.items()}
    setups = plan.get("setups", [])
    for number, setup in enumerate(setups, 1):
        where = f"setups[{number}]"
        tables = [(setup, where)] + [
            (operation, f"{where}.operations[{index}]")
            for index, operation in enumerate(setup.get("operations", []), 1)
        ]
        for table, table_where in tables:
            if isinstance(table.get("tool"), str) and table["tool"] in tools:
                use_tool(table["tool"], number)
            for tool_id in uses(table, table_where, tool_ids):
                use_tool(tool_id, number)
            for gauge in _gauges(table):
                if gauge in by_ref:
                    use_tool(by_ref[gauge], number)
                else:
                    item(gauge, None, "gauge").setups.add(number)
    if setups:
        for key, record in zip(stock_keys, plan.get("stock_refs", []), strict=True):
            item(key, record.get("name") or record["description"], "stock").setups.add(
                1
            )

    # The tools table, its holder and insert lines and the stock marks print
    # the inventory's status.
    for tool_id, tool in tools.items():
        if "insert" in tool:
            for part in (tool["holder"], tool["insert"]):
                found = status(inventory, part["key"])
                if found is not None:
                    part["status"] = found
        elif tool_id in tool_refs:
            found = status(inventory, tool_refs[tool_id])
            if found is not None:
                tool["status"] = found
    for key, record in zip(stock_keys, plan.get("stock_refs", []), strict=True):
        found = status(inventory, key, stock=True)
        if found is not None:
            record["status"] = found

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


def check(plan: LoadedPlan) -> None:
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
            raise CheckError(
                f"gauge {entry.key!r} ({where}) is {entry.status.replace('_', ' ')}: "
                "list it in [[tools]] (ref = the gauge) so the sheet can name it"
            )
    if derived["unused"]:
        raise CheckError(
            f"tool {derived['unused'][0]!r} is used by no setup: name it in an "
            "operation's tool or a setup's or operation's uses"
        )
