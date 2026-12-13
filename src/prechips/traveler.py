"""Read the small process-plan format and render a self-contained print sheet."""

import base64
import copy
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from functools import cache
from html import escape
from importlib import metadata
from math import floor, isfinite
from pathlib import Path
from xml.etree import ElementTree

from prechips import availability, indexing, materials, palette, speeds, turning
from prechips import shop as shop_records
from prechips.cad import (
    Agreed,
    CadData,
    CadError,
    FluidToken,
    bind_data,
    bind_text,
    fluid_refs,
    load_cad,
)
from prechips.checks import CheckError, positive_mm
from prechips.checks import fields as check_fields
from prechips.fluids import DRY, FluidError, Fluids
from prechips.profiles import PRO, Profile
from prechips.shop import STATUSES


class PlanError(ValueError):
    """An authored plan has a missing or unusable field."""


# The only parameters that are lists of names, not numbers: flat_bar's and
# drilled_block's blank groups and drilled_block's unchecked oblique holes.
# Every other parameter stays a finite number.
_NAME_LISTS = re.compile(
    r"blank_groups|unchecked_oblique_holes"
    r"|[a-z][a-z0-9_]*_blank_(features|size_fields|dia_fields|length_fields)"
)


def _keys(table: dict, allowed: set[str], where: str) -> None:
    unknown = table.keys() - allowed
    if unknown:
        raise PlanError(f"{where}: unknown field(s): {', '.join(sorted(unknown))}")


def _text(table: dict, key: str, where: str, *, optional: bool = False) -> str:
    if optional and key not in table:
        return ""
    value = table.get(key)
    if not isinstance(value, str) or not value.strip():
        raise PlanError(f"{where}.{key}: expected a nonempty string")
    return value


_ZERO_AXES = ("x", "y", "z")


def _zero(setup: dict, where: str) -> None:
    """A setup's work zero: where each axis's zero is set, one row per axis."""
    if "zero" not in setup:
        return
    zero = setup["zero"]
    where = f"{where}.zero"
    if not isinstance(zero, dict):
        raise PlanError(f"{where}: expected a table")
    _keys(zero, {"offset", *_ZERO_AXES}, where)
    if not any(axis in zero for axis in _ZERO_AXES):
        raise PlanError(f"{where}: expected at least one of x, y, z")
    for key in ("offset", *_ZERO_AXES):
        _text(zero, key, where, optional=True)


def _zero_html(zero: dict) -> str:
    """The zero table: the offset (or Axis) heads the axis column."""
    head = _inline(zero["offset"]) if "offset" in zero else "Axis"
    rows = "".join(
        f"<tr><td>{axis.upper()}0</td><td>{_inline(zero[axis])}</td></tr>"
        for axis in _ZERO_AXES
        if axis in zero
    )
    return (
        f'<table class="zero"><thead><tr><th scope="col">{head}</th>'
        '<th scope="col">Zero at</th></tr>'
        f"</thead><tbody>{rows}</tbody></table>"
    )


def _tables(table: dict, key: str, where: str) -> list[dict]:
    value = table.get(key)
    if not isinstance(value, list) or not value:
        raise PlanError(f"{where}.{key}: expected a nonempty array of tables")
    if any(not isinstance(item, dict) for item in value):
        raise PlanError(f"{where}.{key}: expected an array of tables")
    return value


def _shop_record(shop: dict, section: str, key: str, where: str) -> dict:
    records = shop.get(section, {})
    if not isinstance(records, dict):
        raise PlanError(f"shop.{section}: expected a table")
    if key not in records:
        raise PlanError(f"{where}: unknown shared {section} reference {key!r}")
    record = records[key]
    if not isinstance(record, dict):
        raise PlanError(f"shop.{section}.{key}: expected a table")
    return record


# A turning tool's hand: right-hand cuts toward the chuck, left-hand toward
# the tailstock, neutral either way.
HANDS = {"right": "RH", "left": "LH", "neutral": "neutral"}
# A turning tool is one piece (a ground bit or blade: ``hand``) or a holder
# with an insert (``holder`` and ``insert``, both shop tool records).
_TURNING_FIELDS = {"hand", "holder", "insert"}
_HOLDER_FIELDS = {"name", "description", "status", "hand", "inserts"}
_INSERT_FIELDS = {
    "name",
    "description",
    "status",
    "iso",
    "ansi",
    "grade",
    "coating",
    "materials",
}


def _turning_form(table: dict, where: str) -> None:
    """A one-piece tool states a valid ``hand``; an insert tool names both
    ``holder`` and ``insert`` and takes its hand from the holder."""
    if "holder" not in table and "insert" not in table:
        _choice(table, "hand", set(HANDS), where)
        return
    for key in ("holder", "insert"):
        if key not in table:
            raise PlanError(f"{where}.{key}: a holder and its insert go together")
        _text(table, key, where)
    if "hand" in table:
        raise PlanError(f"{where}.hand: an insert tool takes its holder's hand")


def _turning(tool: dict, shop: dict, shop_path, where: str) -> None:
    """Resolve a turning tool's ``holder`` and ``insert`` shop records in
    place; a one-piece tool states only its ``hand``."""
    _turning_form(tool, where)
    if "holder" not in tool:
        return
    if shop_path is None:
        raise PlanError(f"{where}.holder: requires plan.shop")
    for key, allowed in (("holder", _HOLDER_FIELDS), ("insert", _INSERT_FIELDS)):
        ref = tool[key]
        record = _shop_record(shop, "tools", ref, f"{where}.{key}")
        record_where = f"shop.tools.{ref}"
        _keys(record, allowed, record_where)
        _text(record, "description", record_where)
        _text(record, "name", record_where, optional=True)
        _choice(record, "status", set(STATUSES), record_where)
        if key == "holder":
            _choice(record, "hand", set(HANDS), record_where, optional=False)
            _names(record, "inserts", record_where, optional=False)
        else:
            for field_name in ("iso", "coating"):
                _text(record, field_name, record_where)
            for field_name in ("ansi", "grade"):
                _text(record, field_name, record_where, optional=True)
            _names(record, "materials", record_where, optional=False)
        tool[key] = {"key": ref, **record}


NOTE_KINDS = {"stop"}


def _note_block(block: dict, where: str) -> None:
    """A titled block at the sheet's head: a list of ``items`` or two-column
    ``rows`` (label, text), exactly one; ``kind = "stop"`` sets it apart."""
    _keys(block, {"title", "kind", "items", "rows"}, where)
    _text(block, "title", where)
    _choice(block, "kind", NOTE_KINDS, where)
    if ("items" in block) == ("rows" in block):
        raise PlanError(f"{where}: declare items or rows, not both or neither")
    if "items" in block:
        items = block["items"]
        if (
            not isinstance(items, list)
            or not items
            or any(not isinstance(item, str) or not item.strip() for item in items)
        ):
            raise PlanError(f"{where}.items: expected a nonempty array of strings")
        return
    rows = block["rows"]
    if (
        not isinstance(rows, list)
        or not rows
        or any(
            not isinstance(row, list)
            or len(row) != 2
            or any(not isinstance(cell, str) or not cell.strip() for cell in row)
            for row in rows
        )
    ):
        raise PlanError(f"{where}.rows: expected a nonempty array of [label, text]")


def _notes(plan: dict, shop: dict, shop_path: Path | None) -> list[dict]:
    """The plan's ``notes`` in order, each shop ``ref`` replaced by its record."""
    notes = []
    refs: list[str] = []
    for index, block in enumerate(_tables(plan, "notes", "plan"), 1):
        where = f"notes[{index}]"
        if "ref" not in block:
            _note_block(block, where)
            notes.append(block)
            continue
        _keys(block, {"ref"}, where)
        ref = _text(block, "ref", where)
        if shop_path is None:
            raise PlanError(f"{where}.ref: requires plan.shop")
        if ref in refs:
            raise PlanError(f"{where}: duplicate notes reference {ref!r}")
        refs.append(ref)
        shared = _shop_record(shop, "notes", ref, where)
        _note_block(shared, f"shop.notes.{ref}")
        notes.append(shared)
    return notes


def _standing(shop: dict, where: str) -> dict:
    """The shop's ``[standing]`` page: its title, optional ``intro``, the
    ``pointer`` a sheet opting in prints, an optional full picture ``legend``
    and its ``notes`` (keys of shop ``[notes.<key>]`` blocks, in order),
    returned with each key replaced by its block."""
    page = shop.get("standing")
    if not isinstance(page, dict):
        raise PlanError(f"{where}: the shop has no [standing] table")
    _keys(page, {"title", "intro", "pointer", "legend", "notes"}, "shop.standing")
    _text(page, "title", "shop.standing")
    _text(page, "intro", "shop.standing", optional=True)
    _text(page, "pointer", "shop.standing")
    if not isinstance(page.get("legend", False), bool):
        raise PlanError("shop.standing.legend: expected true or false")
    keys = page.get("notes")
    if (
        not isinstance(keys, list)
        or not keys
        or any(not isinstance(key, str) or not key.strip() for key in keys)
        or len(set(keys)) != len(keys)
    ):
        raise PlanError(
            "shop.standing.notes: expected a nonempty array of distinct keys"
        )
    blocks = []
    for key in keys:
        block = _shop_record(shop, "notes", key, "shop.standing.notes")
        _note_block(block, f"shop.notes.{key}")
        blocks.append(block)
    return page | {"notes": blocks}


def load_standing(path: Path) -> tuple[dict, list[Path]]:
    """The standing page of the shop file or directory at ``path``, and the
    shop files it was read from."""
    shop, files = load_shop(path)
    return _standing(shop, f"shop {path}") | {"project": _project(shop)}, files


def _project(shop: dict) -> str:
    """The shop's ``[sheet] project``: the project title every printed page
    carries in its running header, as the drawings' title block prints it."""
    sheet = shop.get("sheet")
    if sheet is None:
        return ""
    if not isinstance(sheet, dict):
        raise PlanError("shop.sheet: expected a table")
    _keys(
        sheet,
        {"project", "inventory", "unproven_note", "all_unproven_note"},
        "shop.sheet",
    )
    if not sheet:
        raise PlanError("shop.sheet: expected project, inventory or both")
    _text(sheet, "inventory", "shop.sheet", optional=True)
    _text(sheet, "unproven_note", "shop.sheet", optional=True)
    # An empty all_unproven_note prints nothing on a sheet with no ✓.
    if sheet.get("all_unproven_note") != "":
        _text(sheet, "all_unproven_note", "shop.sheet", optional=True)
    # The notes' text is checked here, for every sheet and the standing page.
    if "unproven_note" in sheet and PROVEN_MARK not in sheet["unproven_note"]:
        raise PlanError(
            f"shop.sheet.unproven_note: explains the {PROVEN_MARK} mark, "
            "so it holds the mark"
        )
    if "all_unproven_note" in sheet:
        if "unproven_note" not in sheet:
            raise PlanError(
                "shop.sheet.all_unproven_note: replaces unproven_note on a sheet "
                "with no proven cell, so it needs unproven_note"
            )
        if PROVEN_MARK in sheet["all_unproven_note"]:
            raise PlanError(
                f"shop.sheet.all_unproven_note: prints where no {PROVEN_MARK} "
                "does, so it does not mention the mark"
            )
    return _text(sheet, "project", "shop.sheet", optional=True)


def _own_key(table: dict, where: str) -> str | None:
    """A setup's or operation's own ``material_key``, taken out of it."""
    if "material_key" not in table:
        return None
    key = _text(table, "material_key", where)
    del table["material_key"]
    return key


def _fluid(
    fluids: Fluids, ref: object, material: str | None, where: str
) -> tuple[str, str]:
    try:
        return fluids.resolve(ref, material, where)
    except FluidError as error:
        raise PlanError(str(error)) from error


def _derive_availability(
    plan: dict,
    inventory: dict,
    tool_refs: dict[str, str],
    stock_keys: list[str],
    fluids: list[tuple[int, str, str]],
    shop: dict,
) -> None:
    """Bind the inventory's statuses and add the derived availability rows to
    the sheet's "This job" notes (a new first block if it has none)."""
    labels = set(availability.ROWS.values())
    for index, block in enumerate(plan.get("notes", []), 1):
        if block.get("title") == "This job" and "items" in block:
            raise PlanError(
                f'notes[{index}]: a "This job" block takes the derived availability '
                "rows, so it is rows, not items"
            )
        for label, _ in block.get("rows", []):
            if label in labels:
                raise PlanError(
                    f"notes[{index}].rows: {label!r} is derived from the inventory; "
                    "the plan does not write it"
                )
    try:
        derived = availability.derive(
            plan, inventory, tool_refs, stock_keys, fluids, shop
        )
    except availability.InventoryError as error:
        raise PlanError(str(error)) from error
    plan["availability"] = derived
    if not derived["rows"]:
        return
    notes = plan.setdefault("notes", [])
    for index, block in enumerate(notes):
        if block.get("title") == "This job":
            notes[index] = block | {"rows": [*block["rows"], *derived["rows"]]}
            return
    notes.insert(0, {"title": "This job", "rows": derived["rows"]})


def _inventory(
    shop: dict, shop_path: Path
) -> tuple[dict | None, Path | None, list[Path]]:
    """The inventory the shop's ``[sheet] inventory`` names (a path relative to
    the shop directory, or to a shop file's folder), its path and its files."""
    sheet = shop.get("sheet")
    if not isinstance(sheet, dict) or "inventory" not in sheet:
        return None, None, []
    base = shop_path if shop_path.is_dir() else shop_path.parent
    path = (base / _text(sheet, "inventory", "shop.sheet")).resolve()
    try:
        inventory, files = availability.load_inventory(path)
    except availability.InventoryError as error:
        raise PlanError(str(error)) from error
    # One status per item, in the inventory: no shop record states its own.
    for section, records in shop.items():
        if isinstance(records, dict):
            for key, record in records.items():
                if isinstance(record, dict) and "status" in record:
                    raise PlanError(
                        f"shop.{section}.{key}.status: the inventory "
                        f"({path.name}) holds every status"
                    )
    return inventory, path, files


# The mark a proven feed and speed carries in its operation's settings cell.
PROVEN_MARK = "✓"


def _measured(shop: dict, inventory: dict | None) -> set[str] | None:
    """The shop settings proven on the machine: the keys of the inventory's
    ``measured_cuts`` records (prechips reads nothing else of them). The shop
    opts in with ``[sheet] unproven_note``, the footnote that explains the
    mark (``all_unproven_note`` in its place on a sheet with no mark);
    without it, None: the sheet marks nothing."""
    sheet = shop.get("sheet")
    if not isinstance(sheet, dict) or "unproven_note" not in sheet:
        return None
    if inventory is None:
        raise PlanError(
            "shop.sheet.unproven_note: requires an inventory, whose measured_cuts "
            "name the proven settings"
        )
    settings = shop.get("settings", {})
    if not isinstance(settings, dict):
        raise PlanError("shop.settings: expected a table")
    for key, record in inventory.get("measured_cuts", {}).items():
        if not isinstance(record, dict):
            raise PlanError(f"inventory measured_cuts.{key}: expected a table")
        if not isinstance(settings.get(key), dict):
            raise PlanError(f"inventory measured_cuts.{key}: names no shop setting")
    return set(inventory.get("measured_cuts", {}))


@cache
def _version() -> str:
    try:
        return metadata.version("prechips")
    except metadata.PackageNotFoundError:
        return "unknown"


def _css_string(text: str) -> str:
    """A CSS string inside ``<style>``: whitespace runs made one space, ``\\``
    and ``"`` escaped, and ``<`` as the CSS escape ``\\3c`` so no ``</style``
    closes the element early. A hex escape swallows one whitespace character
    after it (CSS Syntax 3, 4.3.7), so it always ends in its own space and a
    space that followed the ``<`` survives."""
    escaped = " ".join(text.split()).replace("\\", "\\\\").replace('"', '\\"')
    return '"' + escaped.replace("<", "\\3c ") + '"'


# An SVG root's width or height that gives it a natural size: a positive
# number, optionally in an absolute unit ("100%", "auto", "" or 0 give none).
_ABSOLUTE_LENGTH = re.compile(
    r"\s*(\d+\.?\d*|\.\d+)\s*(px|pt|pc|mm|cm|in)?\s*", re.IGNORECASE
)


def _natural_size(value: str | None) -> bool:
    match = _ABSOLUTE_LENGTH.fullmatch(value or "")
    return match is not None and float(match[1]) > 0


def _running(top_left: str, top_right: str, bottom_left: str) -> str:
    """A running header and footer in the page margin, one line each, on
    every printed page: the project, the sheet's identity, what printed it,
    and ``SHEET n OF N``. They cost no body lines."""
    box = f"font-family: {palette.FONT_FAMILY}; font-size: 7.5pt; color: #000;"
    rules = "".join(
        f"@{name} {{ content: {_css_string(text)}; {box} }}"
        for name, text in (
            ("top-left", top_left),
            ("top-right", top_right),
            ("bottom-left", bottom_left),
        )
        if text
    )
    sheet = 'content: "SHEET " counter(page) " OF " counter(pages);'
    return f"@page {{ {rules}@bottom-right {{ {sheet} {box} }} }}\n"


def _identity(loaded: "LoadedPlan", part: str | None = None) -> str:
    """Each part's slug and drawing number, set apart by a middle dot, then
    the revision, from the feature manifests; the plan's own part and revision
    lines without CAD data. Parts are separated by commas, so a family's
    slug and number still read as one pair."""
    plan = loaded.data
    if part is not None:
        cads = [loaded.parts[part][0]]
    elif loaded.parts:
        cads = [cad for cad, _ in loaded.parts.values()]
    else:
        cads = [loaded.cad] if loaded.cad is not None else []
    values = [cad.values for cad in cads]
    if not values or any(
        not {"part", "drawing_number", "revision"} <= value.keys() for value in values
    ):
        return f"{plan['part']} · REV {plan['revision']}"
    revisions = dict.fromkeys(v["revision"] for v in values)
    if len(revisions) == 1:
        parts = ", ".join(f"{v['part']} · {v['drawing_number']}" for v in values)
        return f"{parts} · REV {next(iter(revisions))}"
    # Parts at different revisions: each carries its own.
    return ", ".join(
        f"{v['part']} · {v['drawing_number']} · REV {v['revision']}" for v in values
    )


def _cutting_settings(table: dict, where: str) -> None:
    _text(table, "feed", where, optional=True)
    if "rpm" in table:
        rpm = table["rpm"]
        if type(rpm) is not int or rpm <= 0:
            raise PlanError(f"{where}.rpm: expected a positive integer")


def _names(table: dict, key: str, where: str, *, optional: bool = True) -> None:
    """A nonempty array of distinct nonempty strings, optional by default."""
    if optional and key not in table:
        return
    names = table.get(key)
    if (
        not isinstance(names, list)
        or not names
        or any(not isinstance(name, str) or not name.strip() for name in names)
        or len(set(names)) != len(names)
    ):
        raise PlanError(f"{where}.{key}: expected a nonempty array of distinct names")


def _choice(
    table: dict, key: str, choices: set[str], where: str, *, optional: bool = True
) -> None:
    value = table.get(key)
    if (optional and key not in table) or (isinstance(value, str) and value in choices):
        return
    raise PlanError(f"{where}.{key}: expected {' or '.join(sorted(choices))}")


STEP_KINDS = {"action", "check", "stop"}


def _steps(operation: dict, key: str, where: str) -> None:
    if key not in operation:
        return
    for index, step in enumerate(_tables(operation, key, where), 1):
        step_where = f"{where}.{key}[{index}]"
        _keys(step, {"text", "kind"}, step_where)
        _text(step, "text", step_where)
        if "kind" not in step:
            raise PlanError(f"{step_where}.kind: required")
        _choice(step, "kind", STEP_KINDS, step_where)


def _work(operation: dict, where: str) -> None:
    """Each slot, compact and detailed, holds instruction text or steps."""
    if "instruction" in operation and "steps" in operation:
        raise PlanError(f"{where}: declare instruction or steps, not both")
    if "instruction_detailed" in operation and "steps_detailed" in operation:
        raise PlanError(
            f"{where}: declare instruction_detailed or steps_detailed, not both"
        )
    if "instruction" not in operation and "steps" not in operation:
        raise PlanError(f"{where}: expected instruction or steps")
    if "instruction" in operation:
        _text(operation, "instruction", where)
    _text(operation, "instruction_detailed", where, optional=True)
    _steps(operation, "steps", where)
    _steps(operation, "steps_detailed", where)


def _diagram(table: dict, where: str) -> None:
    """A setup's or an operation's picture: an SVG file and its alt text."""
    if "diagram" not in table:
        return
    diagram = table["diagram"]
    where = f"{where}.diagram"
    if not isinstance(diagram, dict):
        raise PlanError(f"{where}: expected a table")
    _keys(diagram, {"file", "alt", "part", "clip_waivers"}, where)
    _text(diagram, "file", where)
    _text(diagram, "alt", where)
    if "clip_waivers" in diagram:
        waivers = diagram["clip_waivers"]
        if not isinstance(waivers, list) or any(
            not isinstance(item, str) or not item.strip() for item in waivers
        ):
            raise PlanError(
                f"{where}.clip_waivers: expected an array of nonempty strings"
            )


def _turning_numbers(table: dict, keys: set[str], where: str) -> None:
    for key in keys & table.keys():
        value = table[key]
        if type(value) not in (int, float):
            raise PlanError(f"{where}.{key}: expected a finite number")
        try:
            finite = isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            raise PlanError(f"{where}.{key}: expected a finite number")


def _turning_support(table: dict, where: str) -> None:
    if "turning_support" not in table:
        return
    support = table["turning_support"]
    where = f"{where}.turning_support"
    if not isinstance(support, dict):
        raise PlanError(f"{where}: expected a table")
    _choice(support, "kind", set(turning.SUPPORT_KINDS), where)
    kind = support.get("kind")
    if kind == "follower":
        _choice(support, "side", set(turning.FOLLOWER_SIDES), where)
        allowed = turning.support_keys(kind, support.get("side", "trailing"))
    elif kind in turning.SUPPORT_KINDS:
        allowed = turning.support_keys(kind, None)
    else:
        _choice(support, "side", set(turning.FOLLOWER_SIDES), where)
        allowed = {"kind", "side", *turning.SUPPORT_NUMERIC_FIELDS}
    _keys(support, allowed, where)
    _turning_numbers(support, allowed & turning.SUPPORT_NUMERIC_FIELDS, where)


_ALL_CUT_NUMBERS = set().union(*turning.CUT_NUMERIC_FIELDS.values())
_ALL_CUT_ENUMS: dict[str, set[str]] = {}
for _cut_enums in turning.CUT_ENUM_FIELDS.values():
    for _enum_key, _enum_choices in _cut_enums.items():
        _ALL_CUT_ENUMS.setdefault(_enum_key, set()).update(_enum_choices)


def _turning_cuts(operation: dict, where: str) -> None:
    if "turning_cuts" not in operation:
        return
    kind = operation.get("cut_kind")
    if kind in turning.CUT_NUMERIC_FIELDS:
        numbers = set(turning.CUT_NUMERIC_FIELDS[kind])
        enums = {k: set(v) for k, v in turning.CUT_ENUM_FIELDS[kind].items()}
    else:
        numbers = _ALL_CUT_NUMBERS
        enums = _ALL_CUT_ENUMS
    for index, cut in enumerate(_tables(operation, "turning_cuts", where), 1):
        cut_where = f"{where}.turning_cuts[{index}]"
        _keys(cut, {"name", *enums, *numbers}, cut_where)
        _text(cut, "name", cut_where)
        for enum_key, choices in enums.items():
            _choice(cut, enum_key, choices, cut_where)
        _turning_numbers(cut, numbers, cut_where)


def _turning_step(operation: dict, where: str) -> None:
    if "turning_step" not in operation:
        return
    step = operation["turning_step"]
    where = f"{where}.turning_step"
    if not isinstance(step, dict):
        raise PlanError(f"{where}: expected a table")
    numbers = {"length_mm", "load_diameter_mm"}
    _keys(step, numbers, where)
    for key in sorted(numbers):
        try:
            positive_mm(step.get(key), f"{where}.{key}")
        except CheckError as error:
            raise PlanError(str(error)) from error
    thousandths = step["length_mm"] / 25.4 * 1000 + 1e-9
    if not isfinite(thousandths):
        raise PlanError(f"{where}.length_mm: expected a positive number in mm")
    if thousandths < 1:
        raise PlanError(f"{where}.length_mm: rounds down to 0 in at three places")


def _step_thousandths(length_mm: float) -> int:
    """A step length in whole thousandths of an inch, rounded down."""
    return floor(length_mm / 25.4 * 1000 + 1e-9)


def turning_step_text(length_mm: float) -> str:
    """The step length the turning screen used, in markdown, as the machinist's limit.

    Inches, like every length on the sheet, rounded down so the printed limit
    never exceeds the screened one. Shared with ``work_lines``.
    """
    inches = f"{_step_thousandths(length_mm) / 1000:.3f}".removeprefix("0")
    return (
        f"**Steps:** at most {inches} in, toward the chuck; "
        "rough and finish each step before the next."
    )


def _turning_step_html(length_mm: float) -> str:
    return f'<div class="text">{_inline(turning_step_text(length_mm))}</div>'


def _shop_toml(file: Path) -> dict:
    try:
        with file.open("rb") as source:
            return tomllib.load(source)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as error:
        raise PlanError(f"shop {file}: {error}") from error


def load_shop(path: Path) -> tuple[dict, list[Path]]:
    """Read one shop file, or merge a directory's files; return data and files.

    A directory merges every ``*.toml`` directly in it, skipping names that
    start with ``.``, by section. A record key, a ``limits`` key or a top-level
    value defined in two files is refused; everything else is used as one file
    would be.
    """
    if not path.is_dir():
        return _shop_toml(path), [path]
    files = sorted(
        file
        for file in path.glob("*.toml")
        if file.is_file() and not file.name.startswith(".")
    )
    if not files:
        raise PlanError(f"shop {path}: no .toml files in the directory")
    shop: dict = {}
    first: dict[tuple, Path] = {}

    def define(name: tuple, file: Path) -> None:
        if name in first:
            raise PlanError(
                f"shop.{'.'.join(name)}: defined in both "
                f"{first[name].name} and {file.name}"
            )
        first[name] = file

    for file in files:
        for section, value in _shop_toml(file).items():
            merging = isinstance(value, dict) and isinstance(
                shop.get(section, {}), dict
            )
            if not merging:
                # A non-table value is checked where it is read, as in one file.
                define((section,), file)
                shop[section] = value
                continue
            first.setdefault((section,), file)
            merged = shop.setdefault(section, {})
            for key, record in value.items():
                define((section, key), file)
                merged[key] = record
    return shop, files


@dataclass
class LoadedPlan:
    data: dict
    path: Path
    cad: CadData | None
    parameters: dict
    shop: Path | None
    shop_data: dict
    # The files read for ``shop``: the file itself, or a directory's files.
    shop_files: list[Path] = field(default_factory=list)
    # A family plan's parts, by id: each one's CAD data and its parameters
    # (the plan's with the part's own over them). Empty for a one-part plan.
    parts: dict[str, tuple[CadData, dict]] = field(default_factory=dict)
    # The parts' optional printed names, by id.
    labels: dict[str, str] = field(default_factory=dict)
    # The parts' optional titles, by id: what a part's placeholder is headed.
    titles: dict[str, str] = field(default_factory=dict)
    # The inventory the shop's ``[sheet] inventory`` names, if any.
    inventory: Path | None = None
    # Resolves the ``{{fluid.*}}`` tokens of the plan's pictures for a
    # material key (a setup's or operation's, from ``materials.resolve``).
    fluid: Callable[[str | None], FluidToken] | None = None
    # Each setup/op reference token's printed number, by kind ("setup", "op")
    # and the id it names (``NAME.ID`` for one of a plan the ``[plans]`` table
    # cites). ``None`` only for directly constructed instances that did not
    # compute it.
    ref_numbers: dict[str, dict[str, int]] | None = None
    # The plan files read for ``[plans]`` citations, if any.
    plan_files: list[Path] = field(default_factory=list)
    # ``data`` with cross-plan ``{{setup.NAME.ID}}`` / ``{{op.NAME.ID}}``
    # citations masked out so ``op_refs`` checks only local references;
    # ``None`` when none were cited.
    op_refs_data: dict | None = None

    def resolved_ref_numbers(self) -> dict[str, dict[str, int]]:
        """``ref_numbers``, falling back to local setup/op ids in ``self.data``
        for directly constructed ``LoadedPlan`` instances."""
        if self.ref_numbers is not None:
            return self.ref_numbers
        setups = self.data.get("setups")
        if not isinstance(setups, list):
            return {"setup": {}, "op": {}}
        numbers: dict[str, dict[str, int]] = {"setup": {}, "op": {}}
        places: dict[tuple[str, str], str] = {}
        number = 0
        for index, setup in enumerate(setups, 1):
            if not isinstance(setup, dict):
                continue
            where = f"setups[{index}]"
            _record_ref_id(setup, f"{where}.id", "setup", index, numbers, places)
            ops = setup.get("operations")
            if not isinstance(ops, list):
                continue
            for op_index, operation in enumerate(ops, 1):
                number += 10
                if isinstance(operation, dict):
                    _record_ref_id(
                        operation,
                        f"{where}.operations[{op_index}].id",
                        "op",
                        number,
                        numbers,
                        places,
                    )
        return numbers

    def scopes(self, *tables: dict) -> list[tuple[CadData | None, dict]]:
        """The CAD data and parameters a picture is drawn from: the part the
        first of ``tables`` (innermost first) names, else every part's."""
        for table in tables:
            if "part" in table:
                return [self.parts[table["part"]]]
        return list(self.parts.values()) or [(self.cad, self.parameters)]


_PART_ID = re.compile(r"[a-z][a-z0-9_]*")

# A setup's or operation's stable ``id``: kebab-case, unique among the plan's
# setups or its operations, never printed.
_REF_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
# ``{{setup.ID}}`` prints ``Setup 7`` and ``{{op.ID}}`` prints ``Op 70``;
# ``:d`` prints the bare number, for lists and ranges.
_REF_TOKEN = re.compile(r"(?<!\{)\{\{(setup|op)\.([^{}:]*)(?::([^{}]*))?\}\}(?!\})")
_REF_START = re.compile(r"\{\{(?:setup|op)\.")
_REF_WORDS = {"setup": ("setup", "Setup"), "op": ("operation", "Op")}


class CitedMode(Enum):
    """How ``bind_refs`` handles cross-plan ``{{setup.NAME.ID}}`` /
    ``{{op.NAME.ID}}`` tokens."""

    RENDER = "render"
    MASK = "mask"


def _record_ref_id(
    table: dict,
    where: str,
    kind: str,
    number: int,
    numbers: dict[str, dict[str, int]],
    places: dict[tuple[str, str], str],
) -> None:
    if "id" not in table:
        return
    ref_id = table["id"]
    if not isinstance(ref_id, str) or not _REF_ID.fullmatch(ref_id):
        raise PlanError(
            f"{where}: expected a kebab-case id (lowercase letters "
            "and digits in words joined by single hyphens, starting "
            "with a letter)"
        )
    if ref_id in numbers[kind]:
        raise PlanError(
            f"{where}: duplicate {_REF_WORDS[kind][0]} id {ref_id!r} "
            f"(also {places[kind, ref_id]})"
        )
    numbers[kind][ref_id] = number
    places[kind, ref_id] = where


def ref_numbers(plan: dict) -> dict[str, dict[str, int]]:
    """Each setup id's and operation id's printed number, by kind (``"setup"``,
    ``"op"``), from a plan's TOML table (a loaded plan keeps them, cited plans'
    too, as ``LoadedPlan.ref_numbers``). Setups count 1, 2, ... and operations
    10, 20, ... in route order across the setups, with an id or without."""
    numbers: dict[str, dict[str, int]] = {"setup": {}, "op": {}}
    places: dict[tuple[str, str], str] = {}
    number = 0
    for index, setup in enumerate(_tables(plan, "setups", "plan"), 1):
        where = f"setups[{index}]"
        _record_ref_id(setup, f"{where}.id", "setup", index, numbers, places)
        for op_index, operation in enumerate(_tables(setup, "operations", where), 1):
            number += 10
            _record_ref_id(
                operation,
                f"{where}.operations[{op_index}].id",
                "op",
                number,
                numbers,
                places,
            )
    return numbers


def setup_numbers(plan: dict) -> dict[str, int]:
    """Each setup id's printed number, from a plan's TOML table."""
    return ref_numbers(plan)["setup"]


def operation_numbers(plan: dict) -> dict[str, int]:
    """Each operation id's printed number, from a plan's TOML table."""
    return ref_numbers(plan)["op"]


def bind_refs(
    text: str,
    numbers: dict[str, dict[str, int]],
    where: str | None = None,
    *,
    cited: CitedMode = CitedMode.RENDER,
    seen_cited: set[str] | None = None,
) -> str:
    """``text`` with each ``{{setup.*}}`` / ``{{op.*}}`` token printed from
    ``numbers`` (a loaded plan's ``ref_numbers``); an unknown id, a format
    other than ``d`` or a malformed token is refused."""
    if "{{op." not in text and "{{setup." not in text:
        return text
    at = f"{where}: " if where else ""

    def replace(match: re.Match) -> str:
        kind, ref_id, spec = match[1], match[2], match[3]
        noun, label = _REF_WORDS[kind]
        if ref_id not in numbers[kind]:
            raise PlanError(f"{at}{match[0]}: no {noun} has id {ref_id!r}")
        if spec not in (None, "d"):
            raise PlanError(f"{at}{match[0]}: takes only the d format")
        if "." in ref_id:
            if seen_cited is not None:
                seen_cited.add(f"{kind}.{ref_id}")
            if cited is CitedMode.MASK:
                # Single \w-only identifier: unique per (kind, ref_id) with no
                # internal word boundaries so op_refs cannot match keywords.
                escaped = ref_id.replace("-", "_").replace(".", "__")
                return f"cited_{kind}_{escaped}_ref"
        value = numbers[kind][ref_id]
        return str(value) if spec else f"{label} {value}"

    # Check the authored syntax first: whatever valid tokens leave holds no ref token.
    remainder = _REF_TOKEN.sub("", text)
    if (bad := _REF_START.search(remainder)) is not None:
        snippet = remainder[bad.start() : bad.start() + 40]
        raise PlanError(f"{at}malformed reference token {snippet!r}")
    return _REF_TOKEN.sub(replace, text)


def bind_refs_svg(
    content: bytes,
    numbers: dict[str, dict[str, int]],
    *,
    cited: CitedMode = CitedMode.RENDER,
) -> bytes:
    """A picture's SVG bytes with its setup/op tokens printed (``bind_refs``)."""
    if b"{{op." not in content and b"{{setup." not in content:
        return content
    return bind_refs(content.decode("utf-8"), numbers, cited=cited).encode("utf-8")


_PATH_KEYS = frozenset({"file", "shop"})


def _bind_ref_tokens(
    value: object,
    numbers: dict[str, dict[str, int]],
    where: str,
    *,
    cited: CitedMode = CitedMode.RENDER,
    seen_cited: set[str] | None = None,
) -> object:
    """``value`` with the ``{{setup.*}}`` / ``{{op.*}}`` tokens of every string
    in it printed."""
    if isinstance(value, str):
        return bind_refs(value, numbers, where, cited=cited, seen_cited=seen_cited)
    if isinstance(value, list):
        return [
            _bind_ref_tokens(
                item,
                numbers,
                f"{where}[{index}]",
                cited=cited,
                seen_cited=seen_cited,
            )
            for index, item in enumerate(value, 1)
        ]
    if isinstance(value, dict):
        return {
            key: _bind_ref_tokens(
                item,
                numbers,
                f"{where}.{key}"
                if where
                else (key if isinstance(item, list | dict) else f"plan.{key}"),
                cited=CitedMode.RENDER if key in _PATH_KEYS else cited,
                seen_cited=None if key in _PATH_KEYS else seen_cited,
            )
            for key, item in value.items()
        }
    return value


def _cited_numbers(
    cited: object, path: Path
) -> tuple[dict[str, dict[str, int]], list[Path]]:
    """``NAME.ID`` -> the printed number of each setup/operation id of the
    plans the ``[plans]`` table names (``NAME = "other/plan.toml"``, relative
    to this plan), plus the resolved cited plan paths."""
    if not isinstance(cited, dict):
        raise PlanError("plans: expected a table of plan files")
    numbers: dict[str, dict[str, int]] = {"setup": {}, "op": {}}
    files: list[Path] = []
    for name in cited:
        where = f"plans.{name}"
        if not _REF_ID.fullmatch(name):
            raise PlanError(f"{where}: expected a kebab-case name")
        file = (path.parent / _text(cited, name, "plans")).resolve()
        try:
            with file.open("rb") as source:
                other = tomllib.load(source)
            ids = ref_numbers(other)
        except (OSError, UnicodeError, tomllib.TOMLDecodeError, PlanError) as error:
            raise PlanError(f"{where}: {error}") from error
        files.append(file)
        for kind, own in ids.items():
            numbers[kind] |= {f"{name}.{ref_id}": n for ref_id, n in own.items()}
    return numbers, files


def _parameters(parameters: object, where: str) -> None:
    if not isinstance(parameters, dict):
        raise PlanError(f"{where}: expected a table")
    for key, value in parameters.items():
        if key == "quantity" and (type(value) is not int or value < 1):
            raise PlanError(f"{where}.quantity: expected a positive integer")
        # A list of names configures blank groups or names drilled_block's
        # unchecked oblique holes.
        if _NAME_LISTS.fullmatch(key):
            if (
                not isinstance(value, list)
                or not value
                or not all(isinstance(item, str) and item.strip() for item in value)
            ):
                raise PlanError(f"{where}.{key}: expected a nonempty list of names")
            continue
        if type(value) not in (int, float):
            raise PlanError(f"{where}.{key}: expected a finite number")
        try:
            finite = isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            raise PlanError(f"{where}.{key}: expected a finite number")
        if (
            key
            in {
                "blank_length_in",
                "blank_width_in",
                "blank_thickness_in",
            }
            and value <= 0
        ):
            raise PlanError(f"{where}.{key}: expected a positive number")


def _bind_shop_parameters(parameters: object, shop: dict | None, where: str) -> dict:
    """Resolve ``{{shop.*}}`` bindings inside a ``parameters`` table before
    numeric validation and CAD adapter loading."""
    if not isinstance(parameters, dict):
        raise PlanError(f"{where}: expected a table")
    empty = CadData({}, stock_requirement=None, source=Path())
    resolved = {}
    for key, value in parameters.items():
        if isinstance(value, str) and value.startswith("{{shop."):
            try:
                resolved[key] = bind_data(
                    value, empty, {}, scalar_mode="native", shop=shop
                )
            except CadError as error:
                raise PlanError(f"{where}.{key}: {error}") from error
        else:
            resolved[key] = value
    return resolved


def _load_parts(
    family: object,
    path: Path,
    parameters: dict,
    fluid: FluidToken,
    shop: dict | None = None,
) -> tuple[dict, dict, dict]:
    """A family plan's ``[[parts]]``: each part's manifest through its adapter,
    read with the plan's parameters and the part's own over them, and the
    parts' labels and titles."""
    if not isinstance(family, list) or len(family) < 2:
        raise PlanError("parts: expected two or more [[parts]] tables")
    parts: dict[str, tuple[CadData, dict]] = {}
    labels: dict[str, str] = {}
    titles: dict[str, str] = {}
    for index, entry in enumerate(family, 1):
        where = f"parts[{index}]"
        if not isinstance(entry, dict):
            raise PlanError(f"{where}: expected a table")
        _keys(
            entry,
            {"id", "label", "title", "file", "adapter", "part", "parameters"},
            where,
        )
        part_id = _text(entry, "id", where)
        if not _PART_ID.fullmatch(part_id):
            raise PlanError(
                f"{where}.id: expected a lower-case name of letters, digits and _"
            )
        if part_id in parts:
            raise PlanError(f"{where}.id: duplicate part {part_id!r}")
        own = _bind_shop_parameters(
            entry.get("parameters", {}), shop, f"{where}.parameters"
        )
        _parameters(own, f"{where}.parameters")
        merged = parameters | own
        try:
            cad = load_cad(
                path.parent / _text(entry, "file", where),
                merged,
                _text(entry, "adapter", where),
                _text(entry, "part", where),
            )
        except CadError as error:
            raise PlanError(f"{where} ({part_id}): {error}") from error
        parts[part_id] = (cad, merged)
    # A label or title binds its own part's values; a qualified token names
    # any part's, so every part is loaded first.
    for index, entry in enumerate(family, 1):
        where = f"parts[{index}]"
        for key, bound in (("label", labels), ("title", titles)):
            if key in entry:
                bound[entry["id"]] = bind_text(
                    _text(entry, key, where),
                    *parts[entry["id"]],
                    parts=parts,
                    fluid=fluid,
                    shop=shop,
                )
    return parts, labels, titles


def load_plan(path: Path) -> LoadedPlan:
    with path.open("rb") as source:
        raw = tomllib.load(source)
    # A setup or op token prints its number, in any of the plan's text.
    numbers = ref_numbers(raw)
    plan_files: list[Path] = []
    has_plans = "plans" in raw
    if has_plans:
        cited_numbers, plan_files = _cited_numbers(raw.pop("plans"), path)
        for kind, own in cited_numbers.items():
            numbers[kind] |= own
    snapshot = copy.deepcopy(raw) if has_plans else None
    loaded, cited_used = _load_plan_body(
        raw, path, numbers, plan_files, cited=CitedMode.RENDER
    )
    if cited_used and snapshot is not None:
        masked, _ = _load_plan_body(
            snapshot, path, numbers, plan_files, cited=CitedMode.MASK
        )
        loaded.op_refs_data = masked.data
    return loaded


def _load_plan_body(
    plan: dict,
    path: Path,
    numbers: dict[str, dict[str, int]],
    plan_files: list[Path],
    *,
    cited: CitedMode,
) -> tuple[LoadedPlan, set[str]]:
    seen_cited: set[str] | None = set() if cited is CitedMode.RENDER else None
    plan = _bind_ref_tokens(plan, numbers, "", cited=cited, seen_cited=seen_cited)
    # The shop is read first: parameter, shop and fluid tokens bind from its tables.
    shop_path = None
    shop = {}
    shop_files = []
    inventory = inventory_path = measured = None
    if "shop" in plan:
        shop_path = (path.parent / _text(plan, "shop", "plan")).resolve()
        shop, shop_files = load_shop(shop_path)
        _project(shop)
        inventory, inventory_path, inventory_files = _inventory(shop, shop_path)
        shop_files = [*shop_files, *inventory_files]
        measured = _measured(shop, inventory)
        plan.pop("shop")
    shop_binding = shop if shop_path is not None else None
    parameters = _bind_shop_parameters(
        plan.pop("parameters", {}), shop_binding, "parameters"
    )
    _parameters(parameters, "parameters")
    material_key = _own_key(plan, "plan")
    fluids = Fluids(shop_binding)
    # Each non-dry fluid a setup uses (plan text outside a setup counts toward
    # Setup 1): (setup number, key, name).
    fluid_uses: list[tuple[int, str, str]] = []
    # Where the text being bound sits: its setup's number, its location and
    # the material key it is cut in.
    place = [1, "plan", material_key]

    def fluid(ref: str) -> str:
        key, name = fluids.resolve(ref, place[2], f"{place[1]} {{{{fluid.{ref}}}}}")
        if key != DRY:
            fluid_uses.append((place[0], key, name))
        return name

    def drawn(material: str | None) -> FluidToken:
        """A picture's tokens in ``material``, bound when the picture is drawn."""
        return lambda ref: fluids.resolve(ref, material, f"{{{{fluid.{ref}}}}}")[1]

    cad = None
    config = plan.pop("cad", None)
    family = plan.pop("parts", None)
    parts: dict[str, tuple[CadData, dict]] = {}
    labels: dict[str, str] = {}
    titles: dict[str, str] = {}
    try:
        if config is not None:
            if family is not None:
                raise PlanError("plan: expected [cad] or [[parts]], not both")
            if not isinstance(config, dict):
                raise PlanError("cad: expected a table")
            _keys(config, {"file", "adapter", "part"}, "cad")
            cad = load_cad(
                path.parent / _text(config, "file", "cad"),
                parameters,
                _text(config, "adapter", "cad"),
                _text(config, "part", "cad"),
            )
        if family is not None:
            place[1] = "parts"
            parts, labels, titles = _load_parts(
                family, path, parameters, fluid, shop=shop_binding
            )
            # Text that names no part binds only what every part gives alike.
            shared = (
                CadData(
                    Agreed(
                        "cad", {key: part.values for key, (part, _) in parts.items()}
                    ),
                    stock_requirement=None,
                    source=path.resolve(),
                ),
                Agreed("process", {key: own for key, (_, own) in parts.items()}),
            )
        else:
            # Literal-only plans can also bind authored process parameters.
            shared = (
                cad or CadData({}, stock_requirement=None, source=path.resolve()),
                parameters,
            )
        # Analysis inputs retain full-precision numeric tokens. Printed fields
        # keep the existing text binding semantics.
        native = {
            "tools": check_fields("tool"),
            "setups": {"turning_support"} | check_fields("setup"),
            "operations": {"turning_cuts", "turning_step", "turning_support"}
            | check_fields("operation"),
        }
        named = parts or None

        def scope(table: dict, where: str, outer: tuple) -> tuple:
            """The part a setup, operation or picture names, else ``outer``."""
            if "part" not in table:
                return outer
            if not parts:
                raise PlanError(f"{where}.part: requires [[parts]]")
            if not isinstance(table["part"], str) or table["part"] not in parts:
                raise PlanError(f"{where}.part: unknown part {table['part']!r}")
            return parts[table["part"]]

        def bound(table: dict, kind: str, where: str, at: tuple) -> dict:
            """``table`` bound in the scope ``at``, its operations left as they are."""
            place[1] = where
            # A picture that names a part binds its file and alt text there.
            picture = at
            if isinstance(table.get("diagram"), dict):
                picture = scope(table["diagram"], f"{where}.diagram", at)
            for key in native[kind] & table.keys():
                table[key] = bind_data(
                    table[key],
                    *at,
                    scalar_mode="native",
                    parts=named,
                    fluid=fluid,
                    shop=shop_binding,
                )
            return {
                key: value
                if key == "operations" or key in native[kind]
                else bind_data(
                    value,
                    *(picture if key == "diagram" else at),
                    parts=named,
                    fluid=fluid,
                    shop=shop_binding,
                )
                for key, value in table.items()
            }

        tools = [
            bound(tool, "tools", f"tools[{index}]", shared)
            for index, tool in enumerate(_tables(plan, "tools", "plan"), 1)
        ]
        setups = []
        for index, setup in enumerate(_tables(plan, "setups", "plan"), 1):
            where = f"setups[{index}]"
            place[0] = index
            at = scope(setup, where, shared)
            # A setup's or operation's own material key binds its fluid
            # tokens; it is taken out while its text binds, then put back.
            setup_key = _own_key(setup, where)
            operations = []
            for op_index, operation in enumerate(
                _tables(setup, "operations", "setup"), 1
            ):
                op_where = f"{where}.operations[{op_index}]"
                op_key = _own_key(operation, op_where)
                place[2] = op_key or setup_key or material_key
                operation = bound(
                    operation,
                    "operations",
                    op_where,
                    scope(operation, op_where, at),
                )
                if op_key:
                    operation["material_key"] = op_key
                operations.append(operation)
            place[2] = setup_key or material_key
            setup = bound(setup, "setups", where, at)
            if setup_key:
                setup["material_key"] = setup_key
            setup["operations"] = operations
            setups.append(setup)
        place[:] = [1, "plan", material_key]
        plan = {
            key: tools
            if key == "tools"
            else setups
            if key == "setups"
            else bind_data(value, *shared, parts=named, fluid=fluid, shop=shop_binding)
            for key, value in plan.items()
        }
        if material_key:
            plan["material_key"] = material_key
    except (CadError, FluidError) as error:
        raise PlanError(str(error)) from error
    _keys(
        plan,
        {
            "title",
            "part",
            "revision",
            "material",
            "stock",
            "stock_refs",
            "note",
            "notes",
            "standing",
            "tools",
            "setups",
            "material_key",
            "turning_material",
            "milling_material",
        },
        "plan",
    )
    for key in ("title", "part", "revision", "material", "stock"):
        _text(plan, key, "plan")
    _text(plan, "note", "plan", optional=True)
    _text(plan, "turning_material", "plan", optional=True)
    _text(plan, "milling_material", "plan", optional=True)
    if "stock_refs" in plan:
        refs = plan["stock_refs"]
        if (
            not isinstance(refs, list)
            or not refs
            or any(not isinstance(ref, str) or not ref.strip() for ref in refs)
        ):
            raise PlanError("plan.stock_refs: expected a nonempty array of strings")
        if shop_path is None:
            raise PlanError("plan.stock_refs: requires plan.shop")
        stock = []
        stock_keys = list(refs)
        for index, ref in enumerate(refs, 1):
            where = f"stock_refs[{index}]"
            if ref in refs[: index - 1]:
                raise PlanError(f"{where}: duplicate stock reference {ref!r}")
            shared = _shop_record(shop, "stock", ref, where)
            shared_where = f"shop.stock.{ref}"
            _keys(shared, {"name", "description", "status"}, shared_where)
            _text(shared, "description", shared_where)
            _text(shared, "name", shared_where, optional=True)
            _choice(shared, "status", set(STATUSES), shared_where)
            stock.append(shared)
        # The printed stock text stays the authority; the records add marks.
        plan["stock_refs"] = stock
    if "notes" in plan:
        plan["notes"] = _notes(plan, shop, shop_path)
    if "standing" in plan:
        if plan["standing"] is not True:
            raise PlanError("plan.standing: expected true (or leave it out)")
        if shop_path is None:
            raise PlanError("plan.standing: requires plan.shop")
        # The sheet prints only the pointer; the page is rendered on its own.
        plan["standing"] = _standing(shop, "plan.standing")["pointer"]

    tool_ids = set()
    tool_refs = {}
    # The T numbers the plan's NC programs call its tools by.
    tool_numbers: dict[int, str] = {}
    for index, tool in enumerate(_tables(plan, "tools", "plan"), 1):
        where = f"tools[{index}]"
        _keys(
            tool,
            {"id", "name", "short", "description", "status", "ref", "number"}
            | _TURNING_FIELDS
            | check_fields("tool"),
            where,
        )
        tool_id = _text(tool, "id", where)
        if inventory is not None and "status" in tool:
            raise PlanError(f"{where}.status: the shop's inventory holds every status")
        if "number" in tool:
            number = tool["number"]
            if type(number) is not int or number < 1:
                raise PlanError(f"{where}.number: expected a positive integer")
            if number in tool_numbers:
                raise PlanError(
                    f"{where}.number: T{number} is already tool "
                    f"{tool_numbers[number]!r}; one number names one tool"
                )
            tool_numbers[number] = tool_id
        if "ref" in tool:
            ref = _text(tool, "ref", where)
            if shop_path is None:
                raise PlanError(f"{where}.ref: requires plan.shop")
            shared = _shop_record(shop, "tools", ref, f"{where}.ref")
            shared_where = f"shop.tools.{ref}"
            _keys(
                shared,
                {"name", "short", "description", "status"}
                | _TURNING_FIELDS
                | check_fields("tool"),
                shared_where,
            )
            _choice(shared, "status", set(STATUSES), shared_where)
            _text(shared, "description", shared_where)
            _text(shared, "name", shared_where, optional=True)
            _text(shared, "short", shared_where, optional=True)
            _turning_form(shared, shared_where)
            for key in shared:
                if key not in tool:
                    tool[key] = shared[key]
            tool_refs[tool_id] = tool.pop("ref")
        _text(tool, "name", where, optional=True)
        _text(tool, "short", where, optional=True)
        _text(tool, "description", where)
        _choice(tool, "status", set(STATUSES), where)
        _turning(tool, shop, shop_path, where)
        if tool_id in tool_ids:
            raise PlanError(f"{where}.id: duplicate tool {tool_id!r}")
        tool_ids.add(tool_id)

    for index, setup in enumerate(_tables(plan, "setups", "plan"), 1):
        where = f"setups[{index}]"
        availability.uses(setup, where, tool_ids)
        _keys(
            setup,
            {
                "id",
                "title",
                "machine",
                "machine_ref",
                "holding",
                "datum",
                "zero",
                "diagram",
                "operations",
                "inspection",
                "machine_kind",
                "part",
                "programs",
                "serves",
                "turning_support",
                "material",
                *materials.FIELDS,
            }
            | check_fields("setup"),
            where,
        )
        for key in ("title", "machine"):
            _text(setup, key, where)
        _names(setup, "programs", where)
        if "serves" in setup:
            if not parts:
                raise PlanError(f"{where}.serves: requires [[parts]]")
            _names(setup, "serves", where)
            unknown = [name for name in setup["serves"] if name not in parts]
            if unknown:
                raise PlanError(f"{where}.serves: unknown part {unknown[0]!r}")
            if "part" in setup and setup["part"] not in setup["serves"]:
                raise PlanError(
                    f"{where}.serves: expected to include its part {setup['part']!r}"
                )
        if "machine_ref" in setup:
            ref = _text(setup, "machine_ref", where)
            if shop_path is None:
                raise PlanError(f"{where}.machine_ref: requires plan.shop")
            _shop_record(shop, "machines", ref, f"{where}.machine_ref")
        _choice(setup, "machine_kind", {"lathe", "other"}, where)
        _turning_support(setup, where)
        for key in ("holding", "datum", "material", *materials.FIELDS):
            _text(setup, key, where, optional=True)
        _diagram(setup, where)
        _zero(setup, where)
        checks = setup.get("inspection", [])
        if not isinstance(checks, list) or any(
            not isinstance(check, str) or not check.strip() for check in checks
        ):
            raise PlanError(
                f"{where}.inspection: expected an array of nonempty strings"
            )
        for op_index, operation in enumerate(_tables(setup, "operations", where), 1):
            op_where = f"{where}.operations[{op_index}]"
            availability.uses(operation, op_where, tool_ids)
            _keys(
                operation,
                {
                    "id",
                    "tool",
                    "settings",
                    "instruction",
                    "instruction_detailed",
                    "steps",
                    "steps_detailed",
                    "rpm",
                    "feed",
                    "inspection",
                    "table",
                    "diagram",
                    "cut_kind",
                    "turning_cuts",
                    "turning_step",
                    "turning_support",
                    "part",
                    "fluid",
                    "power_feed",
                    *materials.FIELDS,
                }
                | check_fields("operation"),
                op_where,
            )
            _choice(operation, "cut_kind", set(turning.CUT_KINDS), op_where)
            _choice(operation, "power_feed", set(speeds.FEED_MOTIONS), op_where)
            if "power_feed" in operation and "settings" not in operation:
                raise PlanError(
                    f"{op_where}.power_feed: requires a settings feed_mm_rev"
                )
            _turning_support(operation, op_where)
            _turning_cuts(operation, op_where)
            _turning_step(operation, op_where)
            _cutting_settings(operation, op_where)
            _diagram(operation, op_where)
            for key in materials.FIELDS:
                _text(operation, key, op_where, optional=True)
            material = materials.resolve("material_key", plan, setup, operation)
            tool_id = _text(operation, "tool", op_where, optional=True)
            if tool_id and tool_id not in tool_ids:
                raise PlanError(f"{op_where}.tool: unknown tool {tool_id!r}")
            # The fluid the operation's setting gives, unless it states its own.
            resolved = None
            if "settings" in operation:
                ref = _text(operation, "settings", op_where)
                if shop_path is None:
                    raise PlanError(f"{op_where}.settings: requires plan.shop")
                shared = _shop_record(shop, "settings", ref, f"{op_where}.settings")
                shared_where = f"shop.settings.{ref}"
                _keys(
                    shared,
                    {"tool", "material", "rpm", "feed", "fluid"}
                    | speeds.SETTING_FIELDS,
                    shared_where,
                )
                shared_tool = _text(shared, "tool", shared_where)
                shared_material = _text(shared, "material", shared_where)
                _cutting_settings(shared, shared_where)
                if (
                    not {
                        "rpm",
                        "sfm",
                        "feed",
                        "feed_mm_rev",
                        "chip_load_mm_per_tooth",
                        *speeds.THREAD_FIELDS,
                    }
                    & shared.keys()
                ):
                    raise PlanError(f"{shared_where}: expected rpm or feed")
                if not tool_id or tool_refs.get(tool_id) != shared_tool:
                    raise PlanError(
                        f"{op_where}.settings: {ref!r} requires tool ref {shared_tool!r}"
                    )
                if not material or material != shared_material:
                    raise PlanError(
                        f"{op_where}.settings: {ref!r} requires "
                        f"material_key {shared_material!r}"
                    )
                try:
                    values = speeds.setting_values(
                        shared,
                        shared_where,
                        operation,
                        op_where,
                        setup.get("machine_ref"),
                        shop,
                    )
                except CheckError as error:
                    raise PlanError(str(error)) from error
                authored_feed = "feed" in operation
                authored = {"rpm", "feed"} & operation.keys()
                for key, value in values.items():
                    if key not in operation:
                        operation[key] = value
                # A measured setting proves the feed and speed it prints; an
                # operation's own rpm or feed is not what was measured.
                # Every op on a setting records whether it is proven, so a
                # feed-only setting counts toward the sheet's footnote too.
                operation["proven"] = (
                    measured is not None and ref in measured and not authored
                )
                # milling_deflection reads the chip load behind a calculated
                # feed and the feed as printed; an authored feed has neither.
                if "chip_load_mm_per_tooth" in shared and not authored_feed:
                    operation["chip_load_mm_per_tooth"] = shared[
                        "chip_load_mm_per_tooth"
                    ]
                    operation["flutes"] = shared["flutes"]
                    operation["feed_mm_min"] = speeds.chip_load_feed(
                        shared, operation["rpm"]
                    )[1]
                if "fluid" in shared:
                    resolved = _fluid(
                        fluids,
                        shared["fluid"],
                        material,
                        f"{shared_where}.fluid",
                    )
                operation.pop("settings")
            if "fluid" in operation:
                resolved = _fluid(
                    fluids, operation["fluid"], material, f"{op_where}.fluid"
                )
            if resolved is not None:
                # The settings cell's line: the fluid's name, or Dry.
                fluid_key, fluid_name = resolved
                operation["fluid"] = "Dry" if fluid_key == DRY else fluid_name
                if fluid_key != DRY:
                    fluid_uses.append((index, fluid_key, fluid_name))
            # How the machine selects the spindle range for the rpm (a belt or
            # gear position), printed beside the rpm.
            if "rpm" in operation and "machine_ref" in setup:
                try:
                    machine = shop_records.record(
                        shop, "machines", setup["machine_ref"], f"{where}.machine_ref"
                    )
                except CheckError as error:
                    raise PlanError(str(error)) from error
                selection = speeds.range_setting(operation["rpm"], machine)
                if selection is not None:
                    operation["rpm_setting"] = selection
            _work(operation, op_where)
            _text(operation, "inspection", op_where, optional=True)
            if "table" in operation:
                data = operation["table"]
                table_where = f"{op_where}.table"
                if not isinstance(data, dict):
                    raise PlanError(f"{table_where}: expected a table")
                _keys(data, {"columns", "rows"}, table_where)
                columns = data.get("columns")
                if (
                    not isinstance(columns, list)
                    or not columns
                    or any(
                        not isinstance(column, str) or not column.strip()
                        for column in columns
                    )
                ):
                    raise PlanError(
                        f"{table_where}.columns: expected nonempty column names"
                    )
                rows = data.get("rows")
                if (
                    not isinstance(rows, list)
                    or not rows
                    or any(
                        not isinstance(row, list)
                        or len(row) != len(columns)
                        or any(not isinstance(cell, str) for cell in row)
                        for row in rows
                    )
                ):
                    raise PlanError(
                        f"{table_where}.rows: expected nonempty rows matching the columns"
                    )
    # A setup cutting another material than the plan's says which on the
    # sheet, in its own words: the keys are not printed.
    for number, setup in enumerate(plan["setups"], 1):
        change = materials.changed(plan, setup)
        if change is not None and "material" not in setup:
            where = f"setups[{number}]"
            at, field_name, value, replaced = change
            reason = (
                f"replaces {replaced!r}"
                if replaced is not None
                else "is one of several the plan cuts, and the plan sets none"
            )
            raise PlanError(
                f"{where}.material: expected the material this setup cuts, "
                f"printed with it: {where}{at}.{field_name} {value!r} {reason}"
            )
    # A picture's fluid and op tokens bind when it is drawn; they are checked
    # here, and its setup uses their fluids, whichever profile prints it.
    for number, setup in enumerate(plan["setups"], 1):
        for op_index, table in enumerate((setup, *setup["operations"])):
            if "diagram" not in table:
                continue
            file = table["diagram"]["file"]
            where = f"setups[{number}]" + (
                f".operations[{op_index}]" if op_index else ""
            )
            try:
                text = (path.parent / file).read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue  # Drawing the picture reports it.
            try:
                refs = fluid_refs(text)
            except CadError as error:
                raise PlanError(f"{where}.diagram {file!r}: {error}") from error
            bind_refs(text, numbers, f"{where}.diagram {file!r}")
            for ref in refs:
                key, name = _fluid(
                    fluids,
                    ref,
                    materials.resolve(
                        "material_key", plan, setup, table if op_index else None
                    ),
                    f"{where}.diagram {file!r}",
                )
                if key != DRY:
                    fluid_uses.append((number, key, name))
    if inventory is not None:
        _derive_availability(
            plan,
            inventory,
            tool_refs,
            stock_keys if "stock_refs" in plan else [],
            fluid_uses,
            shop,
        )
    if cited is CitedMode.RENDER:
        _cell_labels(plan)
    # One footnote per sheet that prints a speed not proven on the machine:
    # the shop's all_unproven_note, when it has one, on a sheet with no ✓
    # (empty: nothing).
    operations = [
        operation for setup in plan["setups"] for operation in setup["operations"]
    ]
    if measured is not None and any(
        ("rpm" in operation or "proven" in operation) and not operation.get("proven")
        for operation in operations
    ):
        sheet = shop["sheet"]
        marked = any(
            operation.get("proven") and ("rpm" in operation or "feed" in operation)
            for operation in operations
        )
        key = "unproven_note" if marked else "all_unproven_note"
        note = sheet.get(key, sheet["unproven_note"])
        if note:
            plan["unproven_note"] = note
    return (
        LoadedPlan(
            plan,
            path.resolve(),
            cad,
            parameters,
            shop_path,
            shop,
            shop_files,
            parts,
            labels,
            titles,
            inventory_path,
            drawn,
            numbers,
            plan_files,
        ),
        seen_cited or set(),
    )


CSS = (
    """
:root {
  --ink: #000;
  --paper: #fff;
  --rule: #ccc;
  --font: """
    + palette.FONT_FAMILY
    + """;
  --body-size: 10.5pt;
  --title-size: 17pt;
  --heading-size: 12pt;
}
@page { size: Letter; margin: 0.5in; }
* { box-sizing: border-box; }
html, body { overflow-x: clip; }
body {
  color: var(--ink); background: var(--paper);
  font-family: var(--font); font-size: var(--body-size);
  line-height: 1.2; max-width: 7.5in; margin: 0 auto;
}
h1 { font-size: var(--title-size); margin: 0 0 0.08in; }
h2 { font-size: var(--heading-size); margin: 0.12in 0 0.04in; }
h1, h2 { overflow-wrap: break-word; min-width: 0; }
h1, h2, dt { break-after: avoid; }
p { margin: 0.05in 0; }
.meta { margin-bottom: 0.06in; }
dl { display: grid; grid-template-columns: 0.6in 1fr; gap: 0.02in 0.04in; margin: 0.04in 0; }
dt { font-weight: bold; }
dd { margin: 0; white-space: pre-wrap; }
table { width: 100%; border-collapse: collapse; margin: 0.06in 0; }
thead { display: table-header-group; break-after: avoid; }
tr { break-inside: avoid; }
th, td { text-align: left; vertical-align: top; padding: 0.015in 0.05in; }
th { border-bottom: 1px solid var(--ink); }
td { border-bottom: 1px solid var(--rule); }
th:first-child, td:first-child { padding-left: 0; }
th:last-child, td:last-child { padding-right: 0; }
.tools { table-layout: fixed; }
.tools td { width: 50%; }
.tools td:nth-child(2) { padding-left: 0.1in; }
.setup-heading { break-inside: avoid; break-after: avoid; }
.setup-heading.pictured { break-after: auto; }
.setup-heading h2 { display: flex; justify-content: space-between; gap: 0.12in; }
.machine { font-size: var(--body-size); font-weight: normal; text-align: right; }
.setup-diagram { margin: 0.08in 0; break-inside: avoid; }
.setup-diagram img { display: block; width: 100%; max-height: 4in; object-fit: contain; }
.setup-top { display: flex; flex-wrap: wrap; align-items: flex-start; column-gap: 0.15in; }
.setup-top > dl { flex: 1 1 2.8in; }
.setup-top > .setup-diagram { flex: 0 0 auto; max-width: 100%; }
.setup-top > .setup-diagram img { width: auto; max-width: 100%; }
.setup-top > .setup-diagram[data-wide] { flex: 1 1 100%; }
.setup-top > .setup-diagram[data-wide] img { width: 100%; }
.op-feed { float: right; max-width: 50%; margin-left: 0.15in; }
.operations { table-layout: fixed; }
.setup-heading:not(.pictured) + .operations { break-before: avoid; }
.op-column { width: 6%; }
.work-column { width: 65%; }
.settings-column { width: 29%; }
.op-number { white-space: nowrap; font-variant-numeric: tabular-nums; }
.tool { font-weight: bold; }
.setting-value { font-variant-numeric: tabular-nums; }
.data-row { break-inside: auto; }
.data-row > td { padding: 0; border-bottom: 0; }
.data { margin: 0; }
.data th, .data td { font-variant-numeric: tabular-nums; }
.text { white-space: pre-wrap; }
ul { padding-left: 0.2in; margin: 0.06in 0; }
li { break-inside: avoid; }
@media screen { body { padding: 0.25in 0; } }
"""
)


def _html(value: str | int) -> str:
    return escape(str(value), quote=True)


# Printed only on sheets that use markup or steps, so plain sheets keep their
# exact bytes. A code span (G-code, a console command) is monospaced on a
# light grey ground, which the browser prints although it drops backgrounds
# by default; the ground breaks with the span when it wraps.
RICH_CSS = (
    """\
.text ol, .text ul { margin: 0; padding-left: 0.22in; }
.text .gap { height: 1.2em; }
code { font-family: """
    + palette.MONO_FAMILY
    + """; font-size: 0.95em; background: #e6e6e6; padding: 0 0.15em;
  border-radius: 0.15em; -webkit-box-decoration-break: clone;
  box-decoration-break: clone; -webkit-print-color-adjust: exact;
  print-color-adjust: exact; }
.steps { margin: 0; padding-left: 0.22in; white-space: pre-wrap; }
.steps-spaced > li + li { margin-top: 0.04in; }
.steps-one { list-style: none; padding-left: 0; }
.step-check, .step-stop { padding-left: 0.05in; }
.step-check { border-left: 1px solid var(--ink); }
.step-stop { border-left: 2px solid #808080; }
"""
)

INLINE_CODE = _CODE = re.compile(r"`([^`\n]+)`")
INLINE_BOLD = _BOLD = re.compile(r"\*\*(?=[^\s*])(.+?)(?<=[^\s*])\*\*")
# Emphasis opens before a word character and never closes after "(", so
# footnote marks such as "(*)" stay literal; it may close after other
# punctuation ("*Note:*").
INLINE_EM = _EM = re.compile(r"(?<![*\w])\*(?=\w)(.+?)(?<=[^\s*(])\*(?![*\w])")
# Bullets use "* " (asterisk, space), which emphasis cannot open. "- " never
# makes a list, so a minus-sign tolerance line always prints as typed.
LIST_ITEM = _ITEM = re.compile(r"(\d+)\. (.*)|\* (.*)")
# A blank line beside a list: the list's block edges would swallow it.
_GAP = '<div class="gap"></div>'


def _inline(value: str) -> str:
    """Escape, then apply **bold**, *em* and `code`; code spans stay literal."""
    parts = _CODE.split(_html(value))
    for index, part in enumerate(parts):
        if index % 2:
            parts[index] = f"<code>{part}</code>"
            continue
        parts[index] = _EM.sub(r"<em>\1</em>", _BOLD.sub(r"<strong>\1</strong>", part))
    return "".join(parts)


def _rich(value: str) -> str:
    """Inline markup plus `1.`/`*` line lists; plain text renders as `_html`."""
    lines = value.split("\n")
    found = [_ITEM.fullmatch(line) for line in lines]
    if not any(found):
        return _inline(value)
    blocks: list[str] = []
    plain: list[str] = []
    items: list[str] = []
    tag = start = number = None

    def close_list() -> None:
        nonlocal tag
        if tag is None:
            return
        begin = f'<ol start="{start}">' if tag == "ol" and start != 1 else f"<{tag}>"
        blocks.append(begin + "".join(items) + f"</{tag}>")
        items.clear()
        tag = None

    def flush_plain() -> int:
        """Print the plain run; return its trailing blank lines, which print
        as gaps only if a list follows (none at the start or end)."""
        filled = [index for index, line in enumerate(plain) if line]
        if not filled:
            trailing = len(plain) if blocks else 0
            plain.clear()
            return trailing
        first, final = filled[0], filled[-1]
        if blocks:
            blocks.append(_GAP * first)
        blocks.append(_inline("\n".join(plain[first : final + 1])))
        trailing = len(plain) - 1 - final
        plain.clear()
        return trailing

    for line, item in zip(lines, found, strict=True):
        if item is None:
            close_list()
            plain.append(line)
            continue
        kind = "ol" if item[1] else "ul"
        if kind != tag:
            close_list()
            if plain:
                blocks.append(_GAP * flush_plain())
            tag, start = kind, int(item[1]) if item[1] else None
            number = start - 1 if start is not None else None
        text = _inline(item[2] if item[1] else item[3])
        if kind == "ul":
            items.append(f"<li>{text}</li>")
            continue
        # Numbers count on from the previous item; an authored number that
        # jumps ahead prints as written, and a repeated or lower one ("1.",
        # "1.", "1.") counts on, as in markdown.
        authored = int(item[1])
        if authored <= number:
            number += 1
            items.append(f"<li>{text}</li>")
            continue
        jump = f' value="{authored}"' if authored != number + 1 else ""
        number = authored
        items.append(f"<li{jump}>{text}</li>")
    close_list()
    if plain:
        flush_plain()
    return "".join(blocks)


STEP_LABELS = {"check": "Check:", "stop": "Stop:"}


class StepLayout(Enum):
    """How a step list prints; the value is its CSS class."""

    COMPACT = "steps"
    SPACED = "steps steps-spaced"


def _steps_html(steps: list[dict], layout: StepLayout) -> str:
    """Numbered steps; check and stop lines carry a label and a rule (a stop's
    mid grey, in normal weight: distinct in greyscale without shouting).
    A lone step is not a sequence, so it prints with no number."""
    rows = []
    for step in steps:
        text = _inline(step["text"])
        label = STEP_LABELS.get(step["kind"])
        if label is None:
            rows.append(f"<li>{text}</li>")
            continue
        rows.append(
            f'<li class="step-{step["kind"]}"><strong>{label}</strong> {text}</li>'
        )
    if len(rows) == 1:
        return f'<ul class="{layout.value} steps-one">' + rows[0] + "</ul>"
    return f'<ol class="{layout.value}">' + "".join(rows) + "</ol>"


# Printed only on sheets with an operation picture. The picture and its
# operation's row share one tbody so a page break cannot separate them; the
# row-level break-after backs that up in engines that ignore break-inside
# on row groups.
OP_DIAGRAM_CSS = """\
.op-group { break-inside: avoid; }
.op-diagram { break-after: avoid; }
.op-diagram > td { padding: 0; border-bottom: 0; }
"""


# Printed only on sheets with a setup zero table: the axis column stays on one
# line and bold, the table only as wide as its text.
ZERO_CSS = """\
.zero { width: auto; margin: 0; }
.zero th:first-child, .zero td:first-child { padding-right: 0.15in; white-space: nowrap; }
.zero td:first-child { font-weight: bold; }
"""


# Printed only on sheets with head notes. A stop block is boxed and its title
# bold, distinct in greyscale; a rows block is a label column and its text.
NOTES_CSS = """\
.note-block { margin: 0.06in 0; break-inside: avoid; }
.note-block h3 { font-size: var(--body-size); margin: 0 0 0.02in; break-after: avoid; }
.note-block ul { margin: 0; }
.note-stop { border: 2px solid var(--ink); padding: 0.04in 0.08in; }
.note-rows { margin: 0; table-layout: fixed; }
.note-rows th { width: 1.6in; font-weight: bold; border-bottom: 1px solid var(--rule); }
"""


def _note_html(block: dict) -> str:
    """One head note block: its title, then its items or its rows."""
    kind = " note-stop" if block.get("kind") == "stop" else ""
    parts = [f'<div class="note-block{kind}"><h3>{_inline(block["title"])}</h3>']
    if "items" in block:
        parts.append(
            "<ul>"
            + "".join(f"<li>{_inline(item)}</li>" for item in block["items"])
            + "</ul>"
        )
    else:
        parts.append('<table class="note-rows"><tbody>')
        parts += [
            f'<tr><th scope="row">{_inline(label)}</th><td>{_inline(text)}</td></tr>'
            for label, text in block["rows"]
        ]
        parts.append("</tbody></table>")
    parts.append("</div>")
    return "".join(parts)


def used_diagrams(setup: dict, profile: Profile) -> dict[int, dict]:
    """The pictures a render of this setup opens: 0 is the setup's own, n its
    nth operation's. The CLI's output guard reads the same lookup."""
    if "setup_diagrams" not in profile.features:
        return {}
    tables = (setup, *setup["operations"])
    return {
        index: table["diagram"]
        for index, table in enumerate(tables)
        if "diagram" in table
    }


def _beam_supports(beam: object, where: str) -> tuple[tuple[str, float, str], ...]:
    """The supports a picture's beam stands under its overhang, for the
    layouts that draw them: (kind, station mm, what it rests on) each.
    ``milling_deflection`` validates them; a sheet rendered without that
    check still refuses supports it cannot draw."""
    supports = beam.get("supports", "none") if isinstance(beam, dict) else "none"
    if supports == "none":
        return ()
    drawn = []
    for item in supports if isinstance(supports, list) and supports else [None]:
        station = item.get("station_mm") if isinstance(item, dict) else None
        try:
            station = float(station) if type(station) in (int, float) else None
        except OverflowError:
            station = None
        if not (
            isinstance(item, dict)
            and isinstance(item.get("kind"), str)
            and station is not None
            and isfinite(station)
            and isinstance(item.get("rests_on"), str)
        ):
            raise PlanError(
                f"{where}: beam supports: expected kind, a finite station_mm and "
                "rests_on for each"
            )
        drawn.append((item["kind"], station, item["rests_on"]))
    return tuple(drawn)


def _diagram_html(
    diagram: dict,
    where: str,
    figure_class: str,
    source_dir: Path,
    scopes: list[tuple[CadData | None, dict]],
    caption: str | None = None,
    parts: dict | None = None,
    fluid: FluidToken | None = None,
    supports: tuple[tuple[str, float, str], ...] = (),
    shop: dict | None = None,
    *,
    refs: dict[str, dict[str, int]],
) -> tuple[str, set[str]]:
    """Return a setup's or operation's picture figure and the roles it draws.

    ``scopes`` holds the CAD data and parameters to draw it from: one, or in a
    family plan every part's when the picture names none, which must then all
    draw the same picture. A plan without CAD binds its pictures' tokens as it
    binds its text, from its parameters, shop data and fluids."""
    path = source_dir / diagram["file"]
    try:
        content = path.read_bytes()
        content = bind_refs_svg(content, refs)
        if scopes[0][0] is not None or b"{{" in content:
            from prechips.cad_diagrams import render_cad_svg

            drawings = {
                render_cad_svg(
                    content,
                    cad if cad is not None else CadData({}, None, path),
                    parameters,
                    parts=parts,
                    fluid=fluid,
                    supports=supports,
                    shop=shop,
                )
                for cad, parameters in scopes
            }
            if len(drawings) > 1:
                raise ValueError(
                    "the parts draw it differently: give the picture, its "
                    "operation or its setup a part"
                )
            content = drawings.pop()
        root = ElementTree.fromstring(content)
        if root.tag not in {"svg", "{http://www.w3.org/2000/svg}svg"}:
            raise ValueError("expected an SVG root element")
        drawn = palette.paint(root)
        font_set = palette.declare_font(root)
        if drawn or font_set:
            content = ElementTree.tostring(root, encoding="utf-8")
    except (OSError, ElementTree.ParseError, ValueError) as error:
        raise PlanError(
            f"{where}: cannot use SVG {diagram['file']!r}: {error}"
        ) from error
    image = base64.b64encode(content).decode("ascii")
    alt = _html(diagram["alt"])
    # A picture that names its own part says which, where the part has a label.
    named = (
        f'<figcaption style="font-weight: 700">{_html(caption)}</figcaption>'
        if caption
        else ""
    )
    # A captioned operation picture is one unbreakable box. Observed
    # 2026-11-24 printing a consumer's family traveler with headless Chromium
    # (--print-to-pdf): the caption of a picture in an operations-table cell
    # stayed at a page's foot, its image on the next page, twice in 21 pages,
    # despite break-inside: avoid on the figure and its row group. A setup
    # picture stands outside the table, where break-inside holds.
    boxed = caption and "op-picture" in figure_class.split()
    whole = ' style="display: inline-block; width: 100%"' if boxed else ""
    # A setup picture whose SVG has no width and height of its own (a viewBox
    # only) has no natural size to stand beside the setup's facts at: it
    # spans the column below them, as every picture did before they stood
    # side by side.
    unsized = not all(_natural_size(root.get(side)) for side in ("width", "height"))
    if unsized and "op-picture" not in figure_class.split():
        whole += " data-wide"
    figure = (
        f'<figure class="{figure_class}"{whole}>{named}'
        f'<img src="data:image/svg+xml;base64,{image}" alt="{alt}">'
        "</figure>"
    )
    return figure, drawn


def _status_mark(item: dict) -> str:
    """A shop item not in hand prints its status ("to order"); "on_hand" and an
    unrecorded status print nothing."""
    status = item.get("status", "on_hand")
    return "" if status == "on_hand" else status.replace("_", " ")


def _stock_html(plan: dict) -> str:
    marks = [
        f" <strong>({_status_mark(record)}: "
        f"{_inline(record.get('name') or record['description'])})</strong>"
        for record in plan.get("stock_refs", [])
        if _status_mark(record)
    ]
    return f"{_inline(plan['stock'])}{''.join(marks)}"


def _tool_number(tool: dict) -> str:
    """``T3 ``, the number the plan's NC programs call the tool by, if it has one."""
    return f"T{tool['number']} " if "number" in tool else ""


def _mark_html(record: dict) -> str:
    """`` <strong>(to order)</strong>`` for a record not on hand, else nothing."""
    mark = _status_mark(record)
    return f" <strong>({mark})</strong>" if mark else ""


def _turning_line(tool: dict, *, listed: bool = False) -> str:
    """An insert tool's hand, holder and insert: ``RH · SCLCR RH ·
    CCMT09T304 C2, uncoated (1691N15)`` in its operations' tool cell. The
    tooling list (``listed``) adds the insert's ANSI code beside its name and
    each part's status mark, so a missing insert is marked and an owned
    holder is not."""
    holder, insert = tool["holder"], tool["insert"]
    labels = [_inline(insert["name"])] if "name" in insert else []
    if listed and "ansi" in insert:
        labels.append(_html(insert["ansi"]))
    named = f" ({', '.join(labels)})" if labels else ""
    grade = f" {insert['grade']}" if "grade" in insert else ""
    line = (
        f"{HANDS[holder['hand']]} · {_inline(holder.get('name') or holder['description'])}"
        f"{_mark_html(holder) if listed else ''}"
        f" · {_html(insert['iso'] + grade + ', ' + insert['coating'])}{named}"
    )
    return f"{line}{_mark_html(insert)}" if listed else line


def _tool_html(tool: dict) -> str:
    text = f"{_tool_number(tool)}{_inline(tool['description'])}{_mark_html(tool)}"
    if "insert" in tool:
        return f"{text}: {_turning_line(tool, listed=True)}"
    if "hand" in tool:
        return f"{text} ({HANDS[tool['hand']]})"
    return text


def _cell_labels(plan: dict) -> None:
    """Give every tool an operation names the label its operations' Tool /
    settings cells print (``cell_label``; Pedro 2026-11-29: the Tools table
    keeps the full name, the cells a short one unambiguous on the sheet).

    An authored ``short`` wins. Otherwise an insert tool is "turning tool"
    and any other tool its ``name`` (else its description); a turning tool's
    hand prints only when the cells hold turning tools of both hands ("RH
    turning tool", "Parting blade · LH"). Two tools whose derived labels
    match keep the full form (``cell_label`` None: name, hand and insert);
    an authored label shared with another tool is refused."""
    used = {
        operation["tool"]
        for setup in plan["setups"]
        for operation in setup["operations"]
        if "tool" in operation
    }
    tools = [tool for tool in plan["tools"] if tool["id"] in used]

    def hand(tool: dict) -> str | None:
        return tool["holder"]["hand"] if "insert" in tool else tool.get("hand")

    both = {"right", "left"} <= {hand(tool) for tool in tools}
    groups: dict[str, list[dict]] = {}
    for tool in tools:
        if "short" in tool:
            label = tool["short"]
        elif "insert" in tool:
            label = "turning tool"
            if both and hand(tool) in ("right", "left"):
                label = f"{HANDS[hand(tool)]} {label}"
        else:
            label = tool.get("name", tool["description"])
            if both and hand(tool) in ("right", "left"):
                label = f"{label} · {HANDS[hand(tool)]}"
        tool["cell_label"] = label
        groups.setdefault(" ".join(label.casefold().split()), []).append(tool)

    def refuse(group: list[dict], label: str) -> None:
        authored = [tool["id"] for tool in group if "short" in tool]
        raise PlanError(
            f"tools {', '.join(repr(tool['id']) for tool in group)}: their "
            f"operations would print the same label {label!r}; "
            f"give {', '.join(repr(key) for key in authored)} a short of its own"
        )

    fallen = []
    for group in groups.values():
        if len(group) < 2:
            continue
        if any("short" in tool for tool in group):
            refuse(group, group[0]["cell_label"])
        for tool in group:
            tool["cell_label"] = None
            fallen.append(tool)
    # A full form prints the name and the hand (an insert tool its holder and
    # insert too): it may not read as another tool's authored short.
    for tool in fallen:
        if "insert" in tool:
            continue
        name = tool.get("name", tool["description"])
        full = f"{name} · {HANDS[tool['hand']]}" if "hand" in tool else name
        for other in groups.get(" ".join(full.casefold().split()), []):
            if "short" in other:
                refuse([tool, other], full)


def setups_serving(loaded: LoadedPlan, part: str) -> list[tuple[int, dict]]:
    """The numbered setups a family's part goes through: those listing it in
    ``serves``, else the ones naming it or naming no part."""
    return [
        (number, setup)
        for number, setup in enumerate(loaded.data["setups"], 1)
        if part in setup.get("serves", [setup.get("part", part)])
    ]


def render_placeholder(
    loaded: LoadedPlan, part: str, *, shared_file: str | None = None
) -> str:
    """A pointer sheet for one part of a family plan: it points to the shared
    traveler and lists every setup (and its NC programs) the part goes
    through, so it is one page for a plan of ordinary length and runs on
    where the list is longer. The part has no sheet of its own to drift from
    the shared one."""
    if part not in loaded.parts:
        known = ", ".join(loaded.parts) or "none: the plan has no [[parts]]"
        raise PlanError(f"placeholder: unknown part {part!r} (parts: {known})")
    plan = loaded.data

    def name(part_id: str) -> str:
        return loaded.titles.get(part_id) or loaded.labels.get(part_id) or part_id

    others = [name(other) for other in loaded.parts if other != part]
    file = f" (file {_html(shared_file)})" if shared_file else ""
    running = _running(
        _project(loaded.shop_data),
        _identity(loaded, part),
        f"{name(part)} · placeholder, prechips {_version()}",
    )
    rows = [
        f'<tr><td class="text">Setup {number} — {_inline(setup["title"])}</td>'
        f'<td class="text">{_html(setup["machine"])}</td>'
        f'<td class="text">{_html(", ".join(setup.get("programs", [])) or "none")}</td></tr>'
        for number, setup in setups_serving(loaded, part)
    ]
    material = _inline(plan["material"])
    # A setup title or the material with a code span takes the code style.
    code = RICH_CSS if any("<code>" in text for text in [material, *rows]) else ""
    lines = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        f"<title>{_html(name(part))}</title>",
        f"<style>{CSS}{code}{running}</style></head><body>",
        f"<h1>{_html(name(part))}</h1>",
        '<div class="meta">',
        f"<p>{_html(plan['revision'])}</p>",
        f"<p><strong>{material}.</strong></p>",
        "</div>",
        (
            '<p class="text">This part has no traveler of its own. It is made on the '
            f"shared traveler <strong>{_html(plan['title'])}</strong>{file}, "
            f"together with {_html(', '.join(others))}. "
            "Work from that sheet: this page only points to it.</p>"
        ),
        (
            '<table class="data"><thead><tr><th scope="col">Shared traveler setup</th>'
            '<th scope="col">Machine</th><th scope="col">NC programs</th></tr></thead>'
            "<tbody>"
        ),
        *rows,
        "</tbody></table>",
        "</body></html>\n",
    ]
    return "\n".join(lines)


# The standing page is one sheet (a consumer's owner-approved design): its
# blocks sit closer than a traveler's head notes, and the picture key keeps a
# small margin, so a row can grow by a line without pushing the key onto a
# second sheet. The text is unchanged.
STANDING_CSS = """\
body { line-height: 1.15; }
h1 { margin: 0 0 0.04in; }
p { margin: 0.03in 0; }
.note-block { margin: 0.03in 0; }
.note-block h3 { margin: 0; }
.picture-key { margin: 0.04in 0 0; }
"""


def render_standing(
    page: dict, *, identifier: str | None = None, revision: str | None = None
) -> str:
    """The shop's standing page (``load_standing``): its title and intro, its
    note blocks in order, and the full picture key when ``legend`` is set. One
    document for every sheet, with the travelers' stylesheet. The running
    header names the page by its title, then the ``identifier`` and ``REV
    revision`` the caller gives (a consumer's release values; shop text is
    never bound), as a traveler's names its part and revision."""
    parts = [page["title"]]
    for label, value, text in (
        ("identifier", identifier, identifier),
        ("revision", revision, f"REV {revision}"),
    ):
        if value is None:
            continue
        if not value.strip():
            raise PlanError(f"standing {label}: expected text")
        parts.append(text)
    name = " · ".join(parts)
    running = _running(page.get("project", ""), name, f"prechips {_version()}")
    lines = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        f"<title>{_html(page['title'])}</title>",
        f"<style>{CSS}{RICH_CSS}{NOTES_CSS}{STANDING_CSS}{running}</style></head><body>",
        f"<h1>{_html(page['title'])}</h1>",
    ]
    if "intro" in page:
        lines.append(f'<p class="text">{_inline(page["intro"])}</p>')
    lines += [_note_html(block) for block in page["notes"]]
    if page.get("legend"):
        key = base64.b64encode(palette.legend_svg(palette.LEGEND)).decode("ascii")
        alt = _html("Picture key: " + "; ".join(text for _, text in palette.LEGEND))
        # At 90 % of the column the full key (six rows since the work stop's
        # rod has its own entry) still fits under a page of standing rows;
        # at full width it alone spilled onto a second sheet (a consumer's
        # one-page standing page, 2026-11-25).
        lines.append(
            '<figure class="picture-key">'
            f'<img src="data:image/svg+xml;base64,{key}" alt="{alt}"'
            ' style="display: block; width: 90%">'
            "</figure>"
        )
    lines.append("</body></html>\n")
    return "\n".join(lines)


def render_traveler(loaded: LoadedPlan, *, profile: Profile = PRO) -> str:
    """Render a loaded plan; source paths remain relative to its TOML file."""
    plan = loaded.data
    source_dir = loaded.path.parent
    tools = {tool["id"]: tool for tool in plan["tools"]}
    lines = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        f"<title>{_html(plan['title'])}</title>",
    ]
    running = _running(
        _project(loaded.shop_data),
        _identity(loaded),
        f"{plan['title']} · traveler, prechips {_version()}",
    )
    # Sheets using markup, steps or operation pictures get their extra CSS
    # spliced in here at the end.
    style_at = len(lines)
    lines += [
        f"<style>{CSS}{running}</style></head><body>",
        f"<h1>{_html(plan['title'])}</h1>",
        '<div class="meta">',
        (f"<p>{_html(plan['part'])}; {_html(plan['revision'])}</p>"),
        (f"<p><strong>{_inline(plan['material'])}.</strong> {_stock_html(plan)}</p>"),
        "</div>",
    ]
    if "standing" in plan:
        lines.append(
            f'<p class="text standing"><strong>{_inline(plan["standing"])}</strong></p>'
        )
    if "note" in plan:
        lines.append(f'<p class="text">{_inline(plan["note"])}</p>')
    for block in plan.get("notes", []):
        lines.append(_note_html(block))
    lines.append(
        '<table class="tools"><thead><tr><th colspan="2">Tools</th></tr></thead><tbody>'
    )
    tool_list = list(tools.values())
    for start in range(0, len(tool_list), 2):
        lines.append("<tr>")
        for tool in tool_list[start : start + 2]:
            lines.append(f'<td class="text">{_tool_html(tool)}</td>')
        if len(tool_list[start : start + 2]) == 1:
            lines.append("<td></td>")
        lines.append("</tr>")
    lines.append("</tbody></table>")
    if "unproven_note" in plan:
        lines.append(f'<p class="text unproven">{_inline(plan["unproven_note"])}</p>')
    # The palette's key prints here, once, listing the roles the pictures draw.
    key_at = len(lines)
    drawn: set[str] = set()
    rich = op_diagrams = False
    detailed = "detailed_instructions" in profile.features
    layout = StepLayout.SPACED if detailed else StepLayout.COMPACT
    pictures_on = "setup_diagrams" in profile.features
    refs = loaded.resolved_ref_numbers() if pictures_on else {"setup": {}, "op": {}}
    operation_number = 0
    for setup_number, setup in enumerate(plan["setups"], 1):
        # The heading is a flex row: a title with markup is one item, its
        # elements kept off the row in a span; a plain title keeps its bytes.
        title = _inline(setup["title"])
        if title != _html(setup["title"]):
            title = f"<span>Setup {setup_number} — {title}</span>"
        else:
            title = f"Setup {setup_number} — {title}"
        heading = (
            f'<h2>{title}<span class="machine">{_html(setup["machine"])}</span></h2>'
        )
        index = indexing.setting(
            loaded, setup, f"setup {setup_number} ({setup['title']})"
        )
        programs = setup.get("programs")
        facts = []
        # A setup cut in another material than the plan's names it first.
        if (
            "material" in setup
            or "holding" in setup
            or "datum" in setup
            or "zero" in setup
            or index is not None
            or programs
        ):
            facts.append("<dl>")
            for key in ("material", "holding"):
                if key in setup:
                    facts.append(
                        f"<dt>{key.title()}:</dt><dd>{_inline(setup[key])}</dd>"
                    )
            if "zero" in setup:
                facts.append(f"<dt>Zero:</dt><dd>{_zero_html(setup['zero'])}</dd>")
            if "datum" in setup:
                facts.append(f"<dt>Datum:</dt><dd>{_inline(setup['datum'])}</dd>")
            if programs:
                facts.append(f"<dt>NC:</dt><dd>{_html(', '.join(programs))}</dd>")
            if index is not None:
                facts.append(
                    f"<dt>Index:</dt><dd>{_html(indexing.describe(index))}</dd>"
                )
            facts.append("</dl>")
        # Profiles require the setup's picture only; operation pictures are
        # optional additions under the same feature.
        pictures = used_diagrams(setup, profile)
        where = f"setup {setup['title']!r}.diagram"
        section = (
            f'<section data-setup="{_html(setup["id"])}">'
            if "id" in setup
            else "<section>"
        )
        if 0 in pictures:
            diagram, roles = _diagram_html(
                pictures[0],
                where,
                "setup-diagram",
                source_dir,
                loaded.scopes(pictures[0], setup),
                loaded.labels.get(pictures[0].get("part")),
                loaded.parts or None,
                loaded.fluid
                and loaded.fluid(materials.resolve("material_key", plan, setup)),
                _beam_supports(setup.get("beam"), where),
                loaded.shop_data if loaded.shop is not None else None,
                refs=refs,
            )
            drawn |= roles
            # The picture stands beside the setup's facts at its own width
            # (it wraps below them when both do not fit), and the operations
            # may start on the next page: a picture that does not fit no
            # longer drags the table's first row along.
            lines.append(
                f'{section}<div class="setup-heading pictured">{heading}'
                '<div class="setup-top">'
            )
            lines += [*facts, diagram, "</div></div>"]
        else:
            if pictures_on and "setup_diagrams" in profile.enforce:
                raise PlanError(f"{where}: required by profile {profile.name!r}")
            lines.append(f'{section}<div class="setup-heading">{heading}')
            lines += [*facts, "</div>"]
        lines.append(
            '<table class="operations"><colgroup><col class="op-column">'
            '<col class="work-column"><col class="settings-column"></colgroup>'
            '<thead><tr><th scope="col">Op</th>'
            f'<th scope="col">Setup {setup_number} — Work</th>'
            '<th scope="col">Tool / settings</th></tr></thead><tbody>'
        )
        # The plain tbody just opened has no rows. An op picture and its row
        # get a tbody of their own ("closed" leaves none open), and no empty
        # tbody is left between the header and a group: that break point
        # would carry no break-avoid and could strand the heading.
        body = "empty"
        for op_index, operation in enumerate(setup["operations"], 1):
            operation_number += 10
            tool = tools[operation["tool"]] if "tool" in operation else None
            grouped = op_index in pictures
            if grouped:
                # Setup-picture styling, plus a class of its own so setup
                # pictures can still be counted apart.
                op_where = (
                    f"setup {setup_number} ({setup['title']}), Op {operation_number}"
                    " diagram"
                )
                diagram, roles = _diagram_html(
                    pictures[op_index],
                    op_where,
                    "setup-diagram op-picture",
                    source_dir,
                    loaded.scopes(pictures[op_index], operation, setup),
                    loaded.labels.get(pictures[op_index].get("part")),
                    loaded.parts or None,
                    loaded.fluid
                    and loaded.fluid(
                        materials.resolve("material_key", plan, setup, operation)
                    ),
                    _beam_supports(operation.get("beam", setup.get("beam")), op_where),
                    loaded.shop_data if loaded.shop is not None else None,
                    refs=refs,
                )
                drawn |= roles
                op_diagrams = True
                if body == "empty":
                    lines[-1] = lines[-1].removesuffix("<tbody>")
                lines.append(
                    ("</tbody>" if body == "rows" else "") + '<tbody class="op-group">'
                    f'<tr class="op-diagram"><td colspan="3">{diagram}</td></tr>'
                )
            # The detailed slot, when selected and authored, replaces the
            # compact one; either slot holds instruction text or steps.
            slots = [("instruction", "steps")]
            if detailed:
                slots.insert(0, ("instruction_detailed", "steps_detailed"))
            text_key, steps_key = next(
                pair for pair in slots if pair[0] in operation or pair[1] in operation
            )
            # Validation leaves exactly one of the two keys.
            if steps_key in operation:
                work = _steps_html(operation[steps_key], layout)
                rich = True
            if text_key in operation:
                text = _rich(operation[text_key])
                rich |= text != _html(operation[text_key])
                work = f'<div class="text">{text}</div>'
            reopen = "<tbody>" if body == "closed" and not grouped else ""
            # An operation with no tool and no speed has nothing for the
            # Tool / settings column but its feed text and fluid: its work
            # spans that column, those printed at the cell's top right.
            spans = tool is None and "rpm" not in operation
            cell = '<td colspan="2">' if spans else "<td>"
            corner = [
                _inline(operation["feed"]) if key == "feed" else _html(operation[key])
                for key in ("feed", "fluid")
                if spans and key in operation
            ]
            if corner:
                cell += (
                    f'<div class="text setting-value op-feed">{"; ".join(corner)}</div>'
                )
            # An operation's id rides on its number's cell, unprinted, so a
            # reader of the sheet can find the number an id prints as.
            op_id = f' data-op="{_html(operation["id"])}"' if "id" in operation else ""
            lines.append(
                f'{reopen}<tr><td class="op-number"{op_id}>{operation_number}</td>'
                f"{cell}{work}"
            )
            body = "rows"
            if "turning_step" in operation:
                lines.append(_turning_step_html(operation["turning_step"]["length_mm"]))
            if "inspection" in operation:
                lines.append(
                    '<div class="text"><strong>Check:</strong> '
                    f"{_inline(operation['inspection'])}</div>"
                )
            if not spans:
                lines.append("</td><td>")
                if tool is not None and tool["cell_label"] is not None:
                    lines.append(
                        f'<div class="text tool">{_tool_number(tool)}'
                        f"{_inline(tool['cell_label'])}</div>"
                    )
                elif tool is not None:
                    # No unique short form: the full name, hand and insert.
                    hand = f" · {HANDS[tool['hand']]}" if "hand" in tool else ""
                    lines.append(
                        f'<div class="text tool">{_tool_number(tool)}'
                        f"{_inline(tool.get('name', tool['description']))}{hand}</div>"
                    )
                    if "insert" in tool:
                        lines.append(
                            f'<div class="text tool-insert">{_turning_line(tool)}</div>'
                        )
                settings = []
                if "rpm" in operation:
                    rpm = f"{_html(operation['rpm'])} rpm"
                    if "rpm_setting" in operation:
                        rpm += f", {_inline(operation['rpm_setting'])}"
                    settings.append(rpm)
                if "feed" in operation:
                    settings.append(_inline(operation["feed"]))
                if settings:
                    proven = ""
                    if operation.get("proven"):
                        proven = (
                            ' <span class="proven" title="proven on this machine">'
                            f"{PROVEN_MARK}</span>"
                        )
                    lines.append(
                        '<div class="text setting-value">'
                        + "; ".join(settings)
                        + proven
                        + "</div>"
                    )
                if "fluid" in operation:
                    lines.append(
                        '<div class="text setting-value fluid">'
                        f"{_html(operation['fluid'])}</div>"
                    )
            lines.append("</td></tr>")
            if grouped:
                lines.append("</tbody>")
                body = "closed"
            if "table" in operation:
                data = operation["table"]
                lines.append(
                    ("<tbody>" if body == "closed" else "")
                    + '<tr class="data-row"><td colspan="3">'
                    f'<table class="data" aria-label="Op {operation_number} data">'
                    "<thead><tr>"
                    + "".join(
                        f'<th scope="col">{_inline(column)}</th>'
                        for column in data["columns"]
                    )
                    + "</tr></thead><tbody>"
                )
                for row in data["rows"]:
                    lines.append(
                        "<tr>"
                        + "".join(
                            f'<td class="text">{_inline(cell)}</td>' for cell in row
                        )
                        + "</tr>"
                    )
                lines.append("</tbody></table></td></tr>")
                body = "rows"
        lines.append("</table>" if body == "closed" else "</tbody></table>")
        checks = setup.get("inspection", [])
        if len(checks) == 1:
            lines.append(
                f'<p class="text"><strong>Inspection:</strong> {_inline(checks[0])}</p>'
            )
        elif checks:
            lines.append("<p><strong>Inspection</strong></p><ul>")
            for check in checks:
                lines.append(f'<li class="text">{_inline(check)}</li>')
            lines.append("</ul>")
        lines.append("</section>")
    entries = [(role, text) for role, text in palette.LEGEND if role in drawn]
    if entries:
        key = base64.b64encode(palette.legend_svg(entries)).decode("ascii")
        alt = _html("Picture key: " + "; ".join(text for _, text in entries))
        lines.insert(
            key_at,
            '<figure class="picture-key" style="margin: 0.08in 0">'
            f'<img src="data:image/svg+xml;base64,{key}" alt="{alt}"'
            ' style="display: block; width: 100%">'
            "</figure>",
        )
    notes = "notes" in plan
    # Any field may hold a code span; its style comes with the markup's.
    rich |= any("<code>" in line for line in lines)
    extra = (
        (RICH_CSS if rich or notes else "")
        + (OP_DIAGRAM_CSS if op_diagrams else "")
        + (NOTES_CSS if notes else "")
        + (ZERO_CSS if any("zero" in setup for setup in plan["setups"]) else "")
    )
    if extra:
        lines[style_at] = f"<style>{CSS}{extra}{running}</style></head><body>"
    lines.append("</body></html>\n")
    return "\n".join(lines)
