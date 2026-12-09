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

import re
from math import floor
from typing import TYPE_CHECKING, NamedTuple

from prechips import shop as shop_records
from prechips._font_metrics import text_width
from prechips.checks import CheckError

if TYPE_CHECKING:
    from prechips.profiles import Profile
    from prechips.traveler import LoadedPlan

# Traveler CSS geometry (96 px/in; 10.5 pt = 14.0 px; 7.5 in body = 720.0 px).
_BODY_PX = 7.5 * 96.0
_FONT_PX = 10.5 * (4.0 / 3.0)
_CODE_FONT_PX = 0.95 * _FONT_PX
_CODE_PAD_PX = 0.30 * _CODE_FONT_PX
_CELL_PAD_LR = 0.05 * 96.0
_NORMAL_WORK_PX = 0.65 * _BODY_PX - 2.0 * _CELL_PAD_LR
_SPAN_WORK_PX = 0.94 * _BODY_PX - _CELL_PAD_LR
_LIST_INDENT_PX = 0.22 * 96.0
_STEP_RULE_PAD_PX = 0.05 * 96.0
_FLOAT_MARGIN_PX = 0.15 * 96.0

_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*(?=[^\s*])(.+?)(?<=[^\s*])\*\*")
_EM = re.compile(r"(?<![*\w])\*(?=\w)(.+?)(?<=[^\s*(])\*(?![*\w])")
_ITEM = re.compile(r"(\d+)\. (.*)|\* (.*)")


class OpLines(NamedTuple):
    """Estimated printed lines for one operation's Work cell and Check paragraph."""

    op: int
    work: int
    check: int


def _inline_tokens(text: str) -> list[tuple[str, bool, bool]]:
    """Split markup into ``(word_or_space, bold, mono)`` tokens."""
    spans: list[tuple[str, bool, bool]] = []
    parts = _CODE.split(text)
    for index, part in enumerate(parts):
        if not part:
            continue
        if index % 2:
            spans.append((part, False, True))
            continue
        pos = 0
        for bold_match in _BOLD.finditer(part):
            if bold_match.start() > pos:
                plain = _EM.sub(r"\1", part[pos : bold_match.start()])
                spans.append((plain, False, False))
            spans.append((_EM.sub(r"\1", bold_match.group(1)), True, False))
            pos = bold_match.end()
        if pos < len(part):
            spans.append((_EM.sub(r"\1", part[pos:]), False, False))

    tokens: list[tuple[str, bool, bool]] = []
    for chunk, bold, mono in spans:
        if mono:
            # Split inside a long code span on spaces while keeping code padding.
            pieces = re.findall(r"\S+|\s+", chunk)
            for piece in pieces:
                tokens.append((piece, bold, True))
            continue
        for piece in re.findall(r"\S+|\s+", chunk):
            tokens.append((piece, bold, False))
    return tokens


def _token_width(token: str, bold: bool, mono: bool) -> float:
    if mono:
        w = text_width(token, _CODE_FONT_PX, mono=True)
        return w + (_CODE_PAD_PX if token.strip() else 0.0)
    return text_width(token, _FONT_PX, bold=bold)


def _wrap_paragraph(
    text: str, width_px: float, *, first_line_px: float | None = None
) -> int:
    """Count wrapped visual lines of one nonempty paragraph under ``pre-wrap``."""
    if not text.strip():
        return 0
    tokens = _inline_tokens(text)
    if not tokens:
        return 0
    limit = width_px if first_line_px is None else max(40.0, first_line_px)
    lines = 1
    current = 0.0
    for token, bold, mono in tokens:
        is_space = not token.strip()
        w = _token_width(token, bold, mono)
        if is_space:
            current += w
            continue
        if current == 0.0:
            if w <= limit:
                current = w
                continue
            # An unbreakable word wider than the line wraps across lines.
            extra = int(w // limit)
            rem = w - extra * limit
            lines += extra
            limit = width_px
            current = rem
            continue
        if current + w <= limit + 1e-6:
            current += w
            continue
        lines += 1
        limit = width_px
        if w <= limit:
            current = w
        else:
            extra = int(w // limit)
            lines += extra
            current = w - extra * limit
    return lines


def _step_thousandths(length_mm: float) -> int:
    return floor(length_mm / 25.4 * 1000 + 1e-9)


def _turning_step_text(length_mm: float) -> str:
    inches = f"{_step_thousandths(length_mm) / 1000:.3f}".removeprefix("0")
    return (
        f"**Steps:** at most {inches} in, toward the chuck; "
        "rough and finish each step before the next."
    )


def _float_width(operation: dict, spans: bool, cell_width: float) -> float:
    if not spans:
        return 0.0
    parts = [operation[key] for key in ("feed", "fluid") if key in operation]
    if not parts:
        return 0.0
    combined = "; ".join(str(p) for p in parts)
    raw = sum(_token_width(tok, bld, mn) for tok, bld, mn in _inline_tokens(combined))
    return min(0.5 * cell_width, raw) + _FLOAT_MARGIN_PX


def count_operation(
    operation: dict, op_number: int = 10, *, detailed: bool = False
) -> OpLines:
    """Count printed Work and Check lines for one loaded operation."""
    spans = "tool" not in operation and "rpm" not in operation
    cell_width = _SPAN_WORK_PX if spans else _NORMAL_WORK_PX
    float_w = _float_width(operation, spans, cell_width)

    slots = [("instruction", "steps")]
    if detailed:
        slots.insert(0, ("instruction_detailed", "steps_detailed"))
    text_key, steps_key = next(
        pair for pair in slots if pair[0] in operation or pair[1] in operation
    )

    work_lines = 0
    first_block = True
    if steps_key in operation:
        steps = operation[steps_key]
        base_indent = 0.0 if len(steps) == 1 else _LIST_INDENT_PX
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
            for para in f"{prefix}{step['text']}".split("\n"):
                work_lines += _wrap_paragraph(para, avail, first_line_px=first_px)
                first_px = None
            first_block = False
    else:
        for line in operation[text_key].split("\n"):
            item = _ITEM.fullmatch(line)
            if item is not None:
                body = item.group(2) if item.group(1) else item.group(3)
                avail = cell_width - _LIST_INDENT_PX
                first_px = avail - float_w if first_block and float_w else None
                work_lines += _wrap_paragraph(body, avail, first_line_px=first_px)
                first_block = False
            elif line.strip():
                first_px = cell_width - float_w if first_block and float_w else None
                work_lines += _wrap_paragraph(line, cell_width, first_line_px=first_px)
                first_block = False

    if "turning_step" in operation:
        step_text = _turning_step_text(operation["turning_step"]["length_mm"])
        work_lines += _wrap_paragraph(step_text, cell_width)

    check_lines = 0
    if "inspection" in operation:
        for para in f"**Check:** {operation['inspection']}".split("\n"):
            check_lines += _wrap_paragraph(para, cell_width)

    return OpLines(op_number, work_lines, check_lines)


def measure(plan: LoadedPlan, *, detailed: bool = False) -> list[OpLines]:
    """Return ``OpLines`` for every operation in route order."""
    rows: list[OpLines] = []
    op_num = 0
    for setup in plan.data["setups"]:
        for operation in setup["operations"]:
            op_num += 10
            rows.append(count_operation(operation, op_num, detailed=detailed))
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
    detailed = profile is not None and "detailed_instructions" in profile.features
    findings: list[str] = []
    op_num = 0
    for setup_num, setup in enumerate(plan.data["setups"], 1):
        where = f"setup {setup_num} ({setup.get('title', 'untitled')})"
        for operation in setup["operations"]:
            op_num += 10
            counts = count_operation(operation, op_num, detailed=detailed)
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
