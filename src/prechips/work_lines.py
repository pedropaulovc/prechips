"""Printed line-count limits for each operation's Work cell and Check paragraph.

Limits are opt-in: configured in the shop's ``[limits]`` table
(``max_work_lines``, ``max_check_lines``) or on a custom profile TOML (profile
caps override shop caps). When neither sets a cap, the check passes silently.

Line counts are computed deterministically in pure Python from the traveler's
exact Letter-page column widths, padding, step indentation, inline markup
(``**bold**``, ``*italic*``, `` `code` ``), and embedded Arial/Helvetica
advance-width metrics — no browser subprocess required.
"""

from __future__ import annotations

import math
import re
from enum import Enum
from typing import TYPE_CHECKING, NamedTuple

from prechips import shop as shop_records
from prechips._font_metrics import text_width
from prechips.checks import CheckError
from prechips.traveler import (
    INLINE_BOLD,
    INLINE_CODE,
    INLINE_EM,
    LIST_ITEM,
    turning_step_text,
)

if TYPE_CHECKING:
    from prechips.profiles import Profile
    from prechips.traveler import LoadedPlan

# Traveler CSS geometry (96 px/in; 10.5 pt = 14.0 px; 7.5 in body = 720.0 px).
_BODY_PX = 7.5 * 96.0
_FONT_PX = 10.5 * (4.0 / 3.0)
_CODE_FONT_PX = 0.95 * _FONT_PX
_CODE_HALF_PAD_PX = 0.15 * _CODE_FONT_PX
_CELL_PAD_LR = 0.05 * 96.0
_NORMAL_WORK_PX = 0.65 * _BODY_PX - 2.0 * _CELL_PAD_LR
_SPAN_WORK_PX = 0.94 * _BODY_PX - _CELL_PAD_LR
_LIST_INDENT_PX = 0.22 * 96.0
_STEP_RULE_PAD_PX = 0.05 * 96.0
_FLOAT_MARGIN_PX = 0.15 * 96.0


class WorkSlot(Enum):
    """Which operation instruction/steps slot is active for the profile."""

    COMPACT = "compact"
    DETAILED = "detailed"


class _Weight(Enum):
    REGULAR = "regular"
    BOLD = "bold"


class _UnitKind(Enum):
    WORD = "word"
    SPACE = "space"


_Piece = tuple[str, _Weight, int | None]  # (text, weight, code_span_id)


class OpLines(NamedTuple):
    """Estimated printed lines for one operation's Work cell and Check paragraph."""

    op: int
    work: int
    check: int


def _styled_spans(text: str) -> list[_Piece]:
    """Split inline markup into ``(chunk, weight, code_id)`` runs."""
    spans: list[_Piece] = []
    next_code_id = 1
    for index, part in enumerate(INLINE_CODE.split(text)):
        if not part:
            continue
        if index % 2:
            spans.append((part, _Weight.REGULAR, next_code_id))
            next_code_id += 1
            continue
        pos = 0
        for bold_match in INLINE_BOLD.finditer(part):
            if bold_match.start() > pos:
                plain = INLINE_EM.sub(r"\1", part[pos : bold_match.start()])
                spans.append((plain, _Weight.REGULAR, None))
            spans.append(
                (INLINE_EM.sub(r"\1", bold_match.group(1)), _Weight.BOLD, None)
            )
            pos = bold_match.end()
        if pos < len(part):
            spans.append((INLINE_EM.sub(r"\1", part[pos:]), _Weight.REGULAR, None))
    return spans


def _clusters(text: str) -> list[tuple[_UnitKind, list[_Piece]]]:
    """Group inline runs into ``(kind, pieces)`` breakable units.

    Adjacent non-whitespace fragments from neighboring style spans (such as
    ``**X0**,`` or `` `G54`.``) stay in one indivisible word cluster so
    trailing punctuation cannot wrap onto its own line.
    """
    units: list[tuple[_UnitKind, list[_Piece]]] = []
    for chunk, weight, code_id in _styled_spans(text):
        for piece in re.findall(r"\S+|\s+", chunk):
            kind = _UnitKind.WORD if piece.strip() else _UnitKind.SPACE
            item: _Piece = (piece, weight, code_id)
            if units and units[-1][0] is kind:
                units[-1][1].append(item)
            else:
                units.append((kind, [item]))
    return units


def _piece_width(text: str, weight: _Weight, code_id: int | None) -> float:
    if code_id is not None:
        return text_width(text, _CODE_FONT_PX, mono=True)
    return text_width(text, _FONT_PX, bold=weight is _Weight.BOLD)


def _measure_pieces(
    pieces: list[_Piece], open_code: int | None
) -> tuple[float, int | None]:
    """Measure ``pieces`` starting from ``open_code``; return ``(width, end_code)``.

    Applies ``_CODE_HALF_PAD_PX`` once on entering a ``<code>`` span and once on
    leaving it, matching CSS ``padding: 0 0.15em`` and ``box-decoration-break: clone``.
    """
    total = 0.0
    cur = open_code
    for text, weight, code_id in pieces:
        if code_id != cur:
            if cur is not None:
                total += _CODE_HALF_PAD_PX
            if code_id is not None:
                total += _CODE_HALF_PAD_PX
            cur = code_id
        total += _piece_width(text, weight, code_id)
    return total, cur


def _wrap_wide(
    width: float, first_limit: float, full_width: float
) -> tuple[int, float]:
    """Wrap one unbreakable cluster wider than ``first_limit`` across lines."""
    if width <= first_limit + 1e-6:
        return 0, width
    remaining = width - first_limit
    added = max(1, math.ceil(remaining / full_width - 1e-9))
    used = remaining - (added - 1) * full_width
    return added, used


def _wrap_paragraph(
    text: str, width_px: float, *, first_line_px: float | None = None
) -> int:
    """Count wrapped visual lines of one nonempty paragraph under ``pre-wrap``."""
    if not text.strip():
        return 0
    units = _clusters(text)
    if not units:
        return 0
    limit = width_px if first_line_px is None else max(40.0, first_line_px)
    lines = 1
    current = 0.0
    open_code: int | None = None
    for kind, pieces in units:
        if kind is _UnitKind.SPACE:
            w, open_code = _measure_pieces(pieces, open_code)
            current += w
            continue
        w, end_code = _measure_pieces(pieces, open_code)
        right_pad = _CODE_HALF_PAD_PX if end_code is not None else 0.0
        if current == 0.0:
            added, used = _wrap_wide(w + right_pad, limit, width_px)
            lines += added
            if added > 0:
                limit = width_px
            current = max(0.0, used - right_pad)
            open_code = end_code
            continue
        if current + w + right_pad <= limit + 1e-6:
            current += w
            open_code = end_code
            continue
        # Start a new line; any open code span clones its padding at the wrap.
        lines += 1
        limit = width_px
        fresh_w, fresh_end = _measure_pieces(pieces, None)
        fresh_right = _CODE_HALF_PAD_PX if fresh_end is not None else 0.0
        added, used = _wrap_wide(fresh_w + fresh_right, limit, width_px)
        lines += added
        current = max(0.0, used - fresh_right)
        open_code = fresh_end
    return lines


def _count_prewrap_lines(
    text: str, width_px: float, *, first_line_px: float | None = None
) -> int:
    """Count visual lines of ``text`` rendered under ``white-space: pre-wrap``."""
    raw_lines = text.split("\n")
    if len(raw_lines) > 1 and not raw_lines[-1]:
        raw_lines = raw_lines[:-1]
    total = 0
    first_px = first_line_px
    for line in raw_lines:
        if line.strip():
            total += _wrap_paragraph(line, width_px, first_line_px=first_px)
        else:
            total += 1
        first_px = None
    return total


def _count_rich_lines(text: str, cell_width: float, float_w: float) -> int:
    """Count visual lines of an instruction field (plain text and/or ``1.``/``*`` lists)."""
    raw_lines = text.split("\n")
    matches = [LIST_ITEM.fullmatch(line) for line in raw_lines]
    if not any(matches):
        first_px = cell_width - float_w if float_w else None
        return _count_prewrap_lines(text, cell_width, first_line_px=first_px)

    # Trim leading/trailing blank lines around lists to match traveler._rich().
    start = 0
    while start < len(raw_lines) and not raw_lines[start].strip():
        start += 1
    end = len(raw_lines)
    while end > start and not raw_lines[end - 1].strip():
        end -= 1

    total = 0
    first_block = True
    for line, item in zip(raw_lines[start:end], matches[start:end], strict=True):
        if item is not None:
            body = item.group(2) if item.group(1) else item.group(3)
            avail = cell_width - _LIST_INDENT_PX
            first_px = avail - float_w if first_block and float_w else None
            total += _wrap_paragraph(body, avail, first_line_px=first_px)
            first_block = False
            continue
        if not line.strip():
            total += 1
            first_block = False
            continue
        first_px = cell_width - float_w if first_block and float_w else None
        total += _wrap_paragraph(line, cell_width, first_line_px=first_px)
        first_block = False
    return total


def _float_width(operation: dict, cell_width: float) -> float:
    parts = [operation[key] for key in ("feed", "fluid") if key in operation]
    if not parts:
        return 0.0
    combined = "; ".join(str(p) for p in parts)
    raw, end_code = _measure_pieces(_styled_spans(combined), None)
    if end_code is not None:
        raw += _CODE_HALF_PAD_PX
    return min(0.5 * cell_width, raw) + _FLOAT_MARGIN_PX


def count_operation(
    operation: dict,
    op_number: int = 10,
    *,
    slot: WorkSlot = WorkSlot.COMPACT,
) -> OpLines:
    """Count printed Work and Check lines for one loaded operation."""
    spans = "tool" not in operation and "rpm" not in operation
    cell_width = _SPAN_WORK_PX if spans else _NORMAL_WORK_PX
    float_w = _float_width(operation, cell_width) if spans else 0.0

    slots = [("instruction", "steps")]
    if slot is WorkSlot.DETAILED:
        slots.insert(0, ("instruction_detailed", "steps_detailed"))
    text_key, steps_key = next(
        pair for pair in slots if pair[0] in operation or pair[1] in operation
    )

    work_lines = 0
    if steps_key in operation:
        steps = operation[steps_key]
        base_indent = 0.0 if len(steps) == 1 else _LIST_INDENT_PX
        first_block = True
        for step in steps:
            kind = step["kind"]
            prefix = (
                "**Check:** "
                if kind == "check"
                else "**Stop:** "
                if kind == "stop"
                else ""
            )
            extra = (
                _STEP_RULE_PAD_PX + (2.0 if kind == "stop" else 1.0)
                if kind in ("check", "stop")
                else 0.0
            )
            avail = cell_width - base_indent - extra
            first_px = avail - float_w if first_block and float_w else None
            work_lines += _count_prewrap_lines(
                f"{prefix}{step['text']}", avail, first_line_px=first_px
            )
            first_block = False
    else:
        work_lines += _count_rich_lines(operation[text_key], cell_width, float_w)

    if "turning_step" in operation:
        step_text = turning_step_text(operation["turning_step"]["length_mm"])
        work_lines += _wrap_paragraph(step_text, cell_width)

    check_lines = 0
    if "inspection" in operation:
        check_lines = _count_prewrap_lines(
            f"**Check:** {operation['inspection']}", cell_width
        )

    return OpLines(op_number, work_lines, check_lines)


def measure(plan: LoadedPlan, *, slot: WorkSlot = WorkSlot.COMPACT) -> list[OpLines]:
    """Return ``OpLines`` for every operation in route order."""
    rows: list[OpLines] = []
    op_num = 0
    for setup in plan.data["setups"]:
        for operation in setup["operations"]:
            op_num += 10
            rows.append(count_operation(operation, op_num, slot=slot))
    return rows


def _limits(plan: LoadedPlan, profile: Profile | None) -> tuple[int | None, int | None]:
    """Resolve ``(max_work_lines, max_check_lines)`` from profile then shop."""
    shop_work = shop_records.optional_limit(plan.shop_data, "max_work_lines")
    shop_check = shop_records.optional_limit(plan.shop_data, "max_check_lines")
    prof_work = profile.max_work_lines if profile is not None else None
    prof_check = profile.max_check_lines if profile is not None else None
    return (
        prof_work if prof_work is not None else shop_work,
        prof_check if prof_check is not None else shop_check,
    )


def check(plan: LoadedPlan, profile: Profile | None = None) -> None:
    """Refuse operations exceeding configured ``max_work_lines`` / ``max_check_lines``."""
    max_work, max_check = _limits(plan, profile)
    if max_work is None and max_check is None:
        return
    slot = (
        WorkSlot.DETAILED
        if profile is not None and "detailed_instructions" in profile.features
        else WorkSlot.COMPACT
    )
    findings: list[str] = []
    op_num = 0
    for setup_num, setup in enumerate(plan.data["setups"], 1):
        where = f"setup {setup_num} ({setup.get('title', 'untitled')})"
        for operation in setup["operations"]:
            op_num += 10
            counts = count_operation(operation, op_num, slot=slot)
            if max_work is not None and counts.work > max_work:
                findings.append(
                    f"{where}, Op {op_num}: Work cell is {counts.work} printed lines "
                    f"(limit {max_work})"
                )
            if max_check is not None and counts.check > max_check:
                findings.append(
                    f"{where}, Op {op_num}: Check paragraph is {counts.check} printed "
                    f"lines (limit {max_check})"
                )
    if findings:
        raise CheckError("; ".join(findings))
