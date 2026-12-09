"""Validate ``Op <N>`` and ``Setup <M>`` cross-references across plan prose and SVGs.

Prechips numbers setups 1, 2, ... and operations 10, 20, ... in route order
across all setups. Adding, deleting or reordering a setup or operation shifts
every later number, while prose references ("as Op 120 says", "Ops 10–30",
"Setups 2 and 4") and SVG labels do not move automatically. This check refuses:

- Any ``Op <N>`` / ``Ops ...`` or ``Setup <M>`` / ``Setups ...`` reference in
  printed plan text or readable local SVG diagrams that names a nonexistent op
  or setup, or a range running backwards.
- Any ``Op <N>'s picture`` or ``Setup <M>'s picture`` reference that names an
  operation or setup without a diagram, or refers to itself inside its own
  diagram.
- Any diagram ``alt`` or SVG ``<text class="... title ...">`` (including inside
  ``<g class="... title ...">``) whose opening ``Setup <M>`` / ``Op <N>``
  disagrees with its own setup or operation.

Explicit references scoped to another document or traveler (e.g.
``DWG-01's Op 30``, ``its Setup 11``, ``their Op 20``,
``that traveler's Op 200``, ``DWG-02's traveler (Setup 7 or 8)``,
``its own traveler (PART-02, Setup 13)``, ``its traveler, Setups 1–3``) are
ignored, while local references (including ``this traveler's Setup 1``,
``on the traveler (Setup 2)``, and ``Setup 4 here``) remain checked.
Unreadable or missing SVG files are left to ``setup_diagrams`` / rendering
when diagrams are enabled.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING
from xml.etree import ElementTree

from prechips.cad_diagrams import SVG_NS
from prechips.checks import CheckError
from prechips.diagram_clip import SKIPPED_SVG_TAGS

if TYPE_CHECKING:
    from prechips.traveler import LoadedPlan

_SVG_PREFIX = f"{{{SVG_NS}}}"
_POSITION_ATTRS = ("x", "y", "dx", "dy")

# A measurement, thread/drill spec, or count that may follow a comma or
# conjunction without being another op/setup number (e.g. "Ops 10–20, 4-40 tap",
# "Ops 10–20, 11/32 drill", "Ops 10–20, 1/2 in end mill", "Op 70, 1.00 out",
# "Setups 2–3, 1-2-3 blocks", "Setup 2 and 3 holes"). Keep hyphenated thread
# specs separate from slashed fractions so "Ops 10, 20-99 in the vise" or
# "Ops 10, 20/99 in Setup 2" are never suppressed by the English preposition "in".
_THREAD_NOUNS = (
    r"tpi\b|unc\b|unf\b|unef\b|taps?\b|screws?\b|bolts?\b|nuts?\b|studs?\b"
    r"|dies?\b|threads?\b"
)
_FRACTION_NOUNS = (
    r"mm\b|[\"″]|tpi\b|unc\b|unf\b|unef\b|taps?\b|drills?\b|reamers?\b"
    r"|end\s+mills?\b|mills?\b|bolts?\b|screws?\b|nuts?\b|studs?\b|dies?\b"
    r"|pins?\b|shanks?\b|bits?\b|bars?\b|plates?\b|stock\b|blanks?\b"
    r"|threads?\b|holes?\b|bores?\b"
)
_INCH_FRACTION = (
    r"/(?:2|4|8|16|32|64)\s*in\b"
    r"(?!\s+(?:the|a|an|this|that|each|both|all|one|setup|setups|op|ops"
    r"|vise|chuck|collet)\b)"
)
_NOT_A_REF_TAIL = (
    r"(?="
    r"\.\d"
    r"|-\d+-\d+"
    r"|/\d+-\d+"
    rf"|-\d+\s*(?:{_THREAD_NOUNS})"
    rf"|/\d+\s*(?:{_FRACTION_NOUNS})"
    rf"|{_INCH_FRACTION}"
    r"|\s*(?:in/(?:min|rev)\b|mm\b|rpm\b|sfm\b|deg\b|°|%|tpi\b|unc\b|unf\b"
    r"|unef\b|min\b|hr\b|hrs\b|passes\b|holes\b|blanks\b|parts\b|times\b"
    r"|pcs\b|pieces\b|parallels\b|blocks\b|clamps\b|straps\b|screws\b|pins\b"
    r"|flutes\b|jaws\b|taps?\b|drills?\b|reamers?\b|bolts?\b|nuts?\b|studs?\b"
    r"|dies?\b|x\b|×)"
    r")"
)
_LEAD_NUM = r"\d+(?!\w|\.\d)"
_CONT_NUM = rf"\d+(?!\w|{_NOT_A_REF_TAIL})"

# Plural references accept commas (including Oxford ", and "/ ", or ") as well as
# ranges and conjunctions ("Ops 40, 90, 100, and 110", "Setups 1–6, 9 and 12").
# Singular references accept ranges and conjunctions ("Op 10–30", "Op 10/20",
# "Setup 2 and 3") but stop at a bare comma so "Setup 2, 2 parallels" stays one.
# Em-dash (—) is a clause separator ("Setup 2 — 1st face"), never a range dash.
_PLURAL_CONT = (
    rf"(?:\s*(?:,\s*(?:and|or)\b|,|/|&|[–-]|\b(?:and|or|to|through)\b)\s*{_CONT_NUM})"
)
_SINGULAR_CONT = rf"(?:\s*(?:/|&|[–-]|\b(?:and|or|to|through)\b)\s*{_CONT_NUM})"

_REF_PATTERN = re.compile(
    rf"\b(?P<plural>ops|setups)\s+(?P<pbody>{_LEAD_NUM}{_PLURAL_CONT}*)"
    rf"|\b(?P<singular>op|setup)\s+(?P<sbody>{_LEAD_NUM}{_SINGULAR_CONT}*)",
    re.IGNORECASE,
)

# Single-pass tokenizer for ranges ("10–30", "10 to 30", "10 through 30") and
# standalone numbers in strict left-to-right order.
_BODY_TOKEN = re.compile(
    r"(?P<low>\d+)\s*(?:[–-]|\b(?:to|through)\b)\s*(?P<high>\d+)|(?P<single>\d+)",
    re.IGNORECASE,
)

# Part/drawing code such as "DWG-01" or "PART-02-A" (case-sensitive so
# lowercase hyphenated prose like "in-process" never matches).
_PART_CODE = r"\b[A-Z]{2,}(?:-[A-Z0-9]+)+"

# Determiners and adjectives that point to another document/traveler rather
# than the current plan.
_FOREIGN_DET = (
    r"\b(?:other|another|that|those|different|external"
    r"|its(?:\s+own)?|their(?:\s+own)?|separate|mating|partner|companion)"
)

# Possessive owner preceding a document noun, e.g. "DWG-22's", "arbor's",
# "clips'". Checked against _LOCAL_DET_BEFORE so "this part's traveler" stays
# local while "the arbor's traveler" and "DWG-22's traveler" are foreign.
_OWNER_POSSESSIVE = (
    r"(?P<owner>(?<!['’-])\b[A-Za-z][A-Za-z0-9_-]*(?:['’]s|s['’]))(?:\s+own)?"
)
_LOCAL_DET_BEFORE = re.compile(r"\b(?:this|these|our|my|your)\s+$", re.IGNORECASE)

# External qualifier directly preceding "traveler" (or another document noun).
# Bare "the traveler" and "this traveler" do not match, so local prose such as
# "write L on the traveler (Setup 2 grips it)" and "this traveler's Setup 9"
# stays checked.
_EXTERNAL_QUAL = rf"(?:{_FOREIGN_DET}|{_OWNER_POSSESSIVE}|(?-i:{_PART_CODE}))"

_DOC_POSSESSIVE = (
    r"(?:(?:traveler|sheet|plan|part|drawing)['’]s"
    r"|(?:travelers|sheets|plans|parts|drawings)['’])"
)

# Reference directly scoped to another part, document, or traveler:
# - "DWG-01's Op 30"
# - "its Setup 11", "its own Op 20", "their Setup 11"
# - "its traveler's Setup 11", "that traveler's Op 200", "another sheet's Setup 9"
# - "the arbor's traveler's Setup 7", "PART-02 traveler's Op 40"
# - "its traveler, Setups 1–3", "DWG-03's traveler, Setup 3"
_FOREIGN_CODE = re.compile(rf"{_PART_CODE}['’]s\s+$")
_FOREIGN_PRONOUN = re.compile(r"\b(?:its|their)\s+(?:own\s+)?$", re.IGNORECASE)
_FOREIGN_DOC_POSSESSIVE = re.compile(
    rf"{_EXTERNAL_QUAL}\s+{_DOC_POSSESSIVE}\s+$",
    re.IGNORECASE,
)
_FOREIGN_TRAVELER_COMMA = re.compile(
    rf"{_EXTERNAL_QUAL}\s+travelers?,\s+$",
    re.IGNORECASE,
)

# Non-nested parenthetical directly following an external traveler mention,
# e.g. "DWG-22's traveler (Setup 7 or 8)", "the arbor's traveler (Setup 7)",
# "by its traveler (to its Setup 11)", "its own traveler (PART-02, Setup 13)".
_FOREIGN_TRAVELER_PAREN = re.compile(
    rf"{_EXTERNAL_QUAL}\s+travelers?\s*(?P<paren>\([^()]*\))",
    re.IGNORECASE,
)

# Explicit local qualifier ("Setup 4 here", "Setup 4's picture here") that
# keeps a reference checked inside an external-traveler parenthetical.
_LOCAL_HERE = re.compile(r"(?:['’]s\s+picture)?\s+here\b", re.IGNORECASE)

# "Op 80's picture", "Setup 2’s picture".
_PICTURE_REF = re.compile(r"\b(op|setup)\s+(\d+)['’]s\s+picture\b", re.IGNORECASE)


def _is_local_owner(match: re.Match[str], text: str) -> bool:
    return match.group("owner") is not None and bool(
        _LOCAL_DET_BEFORE.search(text[: match.start()])
    )


def _foreign_paren_spans(text: str) -> list[tuple[int, int]]:
    if "(" not in text:
        return []
    spans: list[tuple[int, int]] = []
    for match in _FOREIGN_TRAVELER_PAREN.finditer(text):
        if _is_local_owner(match, text):
            continue
        spans.append(match.span("paren"))
    return spans


def _is_foreign_prefix(prefix: str) -> bool:
    if _FOREIGN_CODE.search(prefix) or _FOREIGN_PRONOUN.search(prefix):
        return True
    for pattern in (_FOREIGN_DOC_POSSESSIVE, _FOREIGN_TRAVELER_COMMA):
        match = pattern.search(prefix)
        if match is None or _is_local_owner(match, prefix):
            continue
        return True
    return False


def _is_foreign(
    text: str,
    start: int,
    end: int,
    paren_spans: list[tuple[int, int]],
) -> bool:
    if _is_foreign_prefix(text[:start]):
        return True
    if _LOCAL_HERE.match(text, end):
        return False
    return any(p_start <= start and end <= p_end for p_start, p_end in paren_spans)


def _parse_body(
    body: str,
) -> tuple[list[int], list[tuple[int, int]], list[tuple[int, int]]]:
    """Return ``(ordered_numbers, ranges, reversed_ranges)`` in left-to-right order.

    Because valid op numbers (10, 20, ...) and setup numbers (1, 2, ...) are
    contiguous arithmetic progressions, checking endpoints and range bounds is
    exact in O(1) memory even for huge typo ranges like ``Ops 10–999999999``.
    """
    numbers: list[int] = []
    ranges: list[tuple[int, int]] = []
    backwards: list[tuple[int, int]] = []
    for match in _BODY_TOKEN.finditer(body):
        single = match.group("single")
        if single is not None:
            numbers.append(int(single))
            continue
        low, high = int(match.group("low")), int(match.group("high"))
        if low > high:
            backwards.append((low, high))
            continue
        ranges.append((low, high))
        numbers.append(low)
        if high != low:
            numbers.append(high)
    return numbers, ranges, backwards


def iter_references(
    text: str,
) -> Iterator[tuple[str, str, list[int], list[tuple[int, int]], list[tuple[int, int]]]]:
    """Yield ``(kind, raw_match, numbers, ranges, backwards)`` for each local reference.

    ``kind`` is ``"op"`` or ``"setup"``.
    """
    paren_spans: list[tuple[int, int]] | None = None
    for match in _REF_PATTERN.finditer(text):
        if paren_spans is None:
            paren_spans = _foreign_paren_spans(text)
        if _is_foreign(text, match.start(), match.end(), paren_spans):
            continue
        word = (match.group("plural") or match.group("singular") or "").lower()
        body = match.group("pbody") if match.group("plural") else match.group("sbody")
        kind = "op" if word.startswith("op") else "setup"
        numbers, ranges, backwards = _parse_body(body)
        yield kind, match.group(0), numbers, ranges, backwards


def _opening_references(
    text: str,
) -> list[tuple[str, str, list[int], list[tuple[int, int]], list[tuple[int, int]]]]:
    """Leading ``Setup <M>`` / ``Op <N>`` references at the start of a title or alt."""
    found: list[
        tuple[str, str, list[int], list[tuple[int, int]], list[tuple[int, int]]]
    ] = []
    rest = text.lstrip()
    for _ in range(2):
        match = _REF_PATTERN.match(rest)
        if match is None:
            break
        word = (match.group("plural") or match.group("singular") or "").lower()
        body = match.group("pbody") if match.group("plural") else match.group("sbody")
        kind = "op" if word.startswith("op") else "setup"
        numbers, ranges, backwards = _parse_body(body)
        found.append((kind, match.group(0), numbers, ranges, backwards))
        rest = rest[match.end() :].lstrip(" ,:—–-;·")
    return found


def _contains_number(
    target: int, numbers: list[int], ranges: list[tuple[int, int]]
) -> bool:
    return target in numbers or any(low <= target <= high for low, high in ranges)


def _printed_plan_texts(plan: dict) -> Iterator[tuple[str, str]]:
    """Yield ``(where, text)`` for every printed prose string in a loaded plan."""
    for key in ("title", "material", "stock", "note"):
        value = plan.get(key)
        if isinstance(value, str):
            yield f"plan.{key}", value
    for index, block in enumerate(plan.get("notes", ()), 1):
        where = f"notes[{index}]"
        if isinstance(block.get("title"), str):
            yield f"{where}.title", block["title"]
        for item_idx, item in enumerate(block.get("items", ()), 1):
            if isinstance(item, str):
                yield f"{where}.items[{item_idx}]", item
        for row_idx, row in enumerate(block.get("rows", ()), 1):
            for col_idx, cell in enumerate(row):
                if isinstance(cell, str):
                    yield f"{where}.rows[{row_idx}][{col_idx}]", cell
    for index, tool in enumerate(plan.get("tools", ()), 1):
        where = f"tools[{index}]"
        for key in ("name", "short", "description"):
            value = tool.get(key)
            if isinstance(value, str):
                yield f"{where}.{key}", value
    op_num = 0
    for setup_num, setup in enumerate(plan.get("setups", ()), 1):
        s_where = f"setup {setup_num} ({setup.get('title', 'untitled')})"
        for key in ("title", "holding", "datum", "material"):
            value = setup.get(key)
            if isinstance(value, str):
                yield f"{s_where}.{key}", value
        for ins_idx, item in enumerate(setup.get("inspection", ()), 1):
            if isinstance(item, str):
                yield f"{s_where}.inspection[{ins_idx}]", item
        diagram = setup.get("diagram")
        if isinstance(diagram, dict) and isinstance(diagram.get("alt"), str):
            yield f"{s_where}.diagram.alt", diagram["alt"]
        for operation in setup.get("operations", ()):
            op_num += 10
            o_where = f"{s_where}, Op {op_num}"
            for key in ("instruction", "instruction_detailed", "inspection", "feed"):
                value = operation.get(key)
                if isinstance(value, str):
                    yield f"{o_where}.{key}", value
            for key in ("steps", "steps_detailed"):
                for step_idx, step in enumerate(operation.get(key, ()), 1):
                    if isinstance(step, dict) and isinstance(step.get("text"), str):
                        yield f"{o_where}.{key}[{step_idx}]", step["text"]
            table = operation.get("table")
            if isinstance(table, dict):
                for col_idx, col in enumerate(table.get("columns", ()), 1):
                    if isinstance(col, str):
                        yield f"{o_where}.table.columns[{col_idx}]", col
                for row_idx, row in enumerate(table.get("rows", ()), 1):
                    for col_idx, cell in enumerate(row, 1):
                        if isinstance(cell, str):
                            yield f"{o_where}.table.rows[{row_idx}][{col_idx}]", cell
            op_diagram = operation.get("diagram")
            if isinstance(op_diagram, dict) and isinstance(op_diagram.get("alt"), str):
                yield f"{o_where}.diagram.alt", op_diagram["alt"]


def _join_svg_text(element: ElementTree.Element) -> str:
    """Join text inside a ``<text>`` element without fusing separate ``<tspan>`` runs."""
    pieces: list[str] = []

    def append(fragment: str | None, *, force_space: bool = False) -> None:
        if not fragment:
            return
        if (
            pieces
            and not pieces[-1][-1].isspace()
            and not fragment[0].isspace()
            and (force_space or (pieces[-1][-1].isalnum() and fragment[0].isalnum()))
        ):
            pieces.append(" ")
        pieces.append(fragment)

    def collect(node: ElementTree.Element, *, positioned: bool = False) -> None:
        append(node.text, force_space=positioned)
        for child in node:
            child_tag = child.tag.removeprefix(_SVG_PREFIX)
            if child_tag not in SKIPPED_SVG_TAGS:
                has_pos = any(child.get(attr) is not None for attr in _POSITION_ATTRS)
                collect(child, positioned=has_pos)
            append(child.tail)

    collect(element)
    return "".join(pieces).strip()


def _svg_texts(svg_path: Path) -> list[tuple[str, str]]:
    """Return ``[("title" | "text", text), ...]`` from a readable local SVG file."""
    try:
        root = ElementTree.fromstring(svg_path.read_bytes())
    except (OSError, ElementTree.ParseError):
        return []
    found: list[tuple[str, str]] = []

    def walk(element: ElementTree.Element, in_title: bool) -> None:
        tag = element.tag.removeprefix(_SVG_PREFIX)
        if tag in SKIPPED_SVG_TAGS:
            return
        classes = (element.get("class") or "").split()
        is_title = in_title or "title" in classes
        if tag == "text":
            text = _join_svg_text(element)
            if text:
                found.append(("title" if is_title else "text", text))
            return
        for child in element:
            walk(child, is_title)

    walk(root, False)
    return found


def _check_refs_in_text(
    where: str,
    text: str,
    valid_ops: set[int],
    valid_setups: set[int],
    max_op: int,
    max_setup: int,
    findings: list[str],
) -> None:
    for kind, raw, numbers, _ranges, backwards in iter_references(text):
        for low, high in backwards:
            findings.append(f"{where}: {raw!r} has a reversed range ({low} to {high})")
        if kind == "op":
            for number in numbers:
                if number not in valid_ops:
                    span = f"Op 10–{max_op}" if max_op else "no operations"
                    findings.append(
                        f"{where}: {raw!r} names Op {number}, not in the plan's {span}"
                    )
            continue
        for number in numbers:
            if number not in valid_setups:
                span = f"Setup 1–{max_setup}" if max_setup else "no setups"
                findings.append(
                    f"{where}: {raw!r} names Setup {number}, not in the plan's {span}"
                )


def _check_picture_refs(
    where: str,
    text: str,
    valid_ops: set[int],
    valid_setups: set[int],
    pictured_ops: set[int],
    pictured_setups: set[int],
    own_setup: int | None,
    own_op: int | None,
    findings: list[str],
) -> None:
    paren_spans: list[tuple[int, int]] | None = None
    for match in _PICTURE_REF.finditer(text):
        if paren_spans is None:
            paren_spans = _foreign_paren_spans(text)
        if _is_foreign(text, match.start(), match.end(), paren_spans):
            continue
        kind_word = match.group(1)
        number = int(match.group(2))
        is_op = kind_word.lower() == "op"
        if number not in (valid_ops if is_op else valid_setups):
            continue  # Nonexistent op/setup is already reported by _check_refs_in_text.
        targets = pictured_ops if is_op else pictured_setups
        noun = "an operation" if is_op else "a setup"
        if number not in targets:
            findings.append(
                f"{where}: {match.group(0)!r} names {noun} without a diagram"
            )
            continue
        self_target = own_op if is_op else (own_setup if own_op is None else None)
        if self_target is not None and number == self_target:
            findings.append(f"{where}: {match.group(0)!r} refers to this same diagram")


def check(plan: LoadedPlan) -> None:
    """Refuse dangling or inconsistent Op/Setup cross-references in prose or SVGs."""
    data = plan.data
    setups = data.get("setups", ())
    valid_setups = set(range(1, len(setups) + 1))
    setup_ops: dict[int, list[int]] = {}
    pictured_setups: set[int] = set()
    pictured_ops: set[int] = set()
    pictures: list[tuple[int, int | None, list[int], dict]] = []

    op_num = 0
    for setup_num, setup in enumerate(setups, 1):
        own_ops: list[int] = []
        for operation in setup.get("operations", ()):
            op_num += 10
            own_ops.append(op_num)
            if isinstance(operation.get("diagram"), dict):
                pictured_ops.add(op_num)
                pictures.append((setup_num, op_num, own_ops, operation["diagram"]))
        setup_ops[setup_num] = own_ops
        if isinstance(setup.get("diagram"), dict):
            pictured_setups.add(setup_num)
            pictures.append((setup_num, None, own_ops, setup["diagram"]))

    valid_ops = {n for ops in setup_ops.values() for n in ops}
    max_op = max(valid_ops, default=0)
    max_setup = max(valid_setups, default=0)
    findings: list[str] = []

    # 1. Printed plan prose (including diagram alt text).
    for where, text in _printed_plan_texts(data):
        _check_refs_in_text(
            where, text, valid_ops, valid_setups, max_op, max_setup, findings
        )
        # Skip picture-ref check on diagram alt here; checked with self-reference
        # awareness in step 2 below.
        if not where.endswith(".diagram.alt"):
            _check_picture_refs(
                where,
                text,
                valid_ops,
                valid_setups,
                pictured_ops,
                pictured_setups,
                None,
                None,
                findings,
            )

    # 2. Referenced local SVG text, alt openings, and picture cross-references.
    source_dir = plan.path.parent
    for setup_num, own_op, own_ops, diagram in pictures:
        file_name = diagram.get("file", "")
        label = (
            f"diagram {file_name!r} (Setup {setup_num}"
            f"{f', Op {own_op}' if own_op is not None else ''})"
        )
        entries: list[tuple[str, str]] = []
        if isinstance(file_name, str) and file_name:
            entries.extend(_svg_texts(source_dir / file_name))
        alt = diagram.get("alt")
        if isinstance(alt, str):
            entries.append(("alt", alt))
        for role, text in entries:
            where = f"{label} {role}"
            if role != "alt":
                _check_refs_in_text(
                    where, text, valid_ops, valid_setups, max_op, max_setup, findings
                )
            _check_picture_refs(
                where,
                text,
                valid_ops,
                valid_setups,
                pictured_ops,
                pictured_setups,
                setup_num,
                own_op,
                findings,
            )
            if role not in ("title", "alt"):
                continue
            for kind, raw, numbers, ranges, backwards in _opening_references(text):
                if backwards:
                    continue  # Already reported by _check_refs_in_text.
                if kind == "setup":
                    if not _contains_number(setup_num, numbers, ranges):
                        findings.append(
                            f"{where} opens with {raw!r}, not its own Setup {setup_num}"
                        )
                    continue
                if own_op is not None and numbers and numbers[0] != own_op:
                    findings.append(
                        f"{where} opens with {raw!r}, not its own Op {own_op}"
                    )
                elif any(n not in own_ops for n in numbers):
                    span = (
                        f"Ops {own_ops[0]}–{own_ops[-1]}"
                        if own_ops
                        else "no operations"
                    )
                    findings.append(
                        f"{where} opens with {raw!r}, outside its setup's {span}"
                    )

    if findings:
        raise CheckError("; ".join(findings))
