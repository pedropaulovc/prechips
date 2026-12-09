"""Pure-Python Helvetica/Arial and monospace advance-width metrics.

The traveler HTML and SVG setup diagrams print in ``Arial, Helvetica,
sans-serif`` (and ``Consolas, "Courier New", monospace`` for code spans).
Arial shares Helvetica's Adobe Core 14 advance widths (1/1000 em), so embedding
those integer tables gives deterministic, cross-platform text measurement with
no runtime font or plotting dependencies.
"""

from __future__ import annotations

import unicodedata

# Adobe Core 14 Helvetica advance widths (1/1000 em) for printable ASCII 32..126.
_ASCII_REGULAR: tuple[int, ...] = (
    278,
    278,
    355,
    556,
    556,
    889,
    667,
    191,
    333,
    333,
    389,
    584,
    278,
    333,
    278,
    278,
    556,
    556,
    556,
    556,
    556,
    556,
    556,
    556,
    556,
    556,
    278,
    278,
    584,
    584,
    584,
    556,
    1015,
    667,
    667,
    722,
    722,
    667,
    611,
    778,
    722,
    278,
    500,
    667,
    556,
    833,
    722,
    778,
    667,
    778,
    722,
    667,
    611,
    722,
    667,
    944,
    667,
    667,
    611,
    278,
    278,
    278,
    469,
    556,
    333,
    556,
    556,
    500,
    556,
    556,
    278,
    556,
    556,
    222,
    222,
    500,
    222,
    833,
    556,
    556,
    556,
    556,
    333,
    500,
    278,
    556,
    500,
    722,
    500,
    500,
    500,
    334,
    260,
    334,
    584,
)

# Adobe Core 14 Helvetica-Bold advance widths (1/1000 em) for ASCII 32..126.
_ASCII_BOLD: tuple[int, ...] = (
    278,
    333,
    474,
    556,
    556,
    889,
    722,
    238,
    333,
    333,
    389,
    584,
    278,
    333,
    278,
    278,
    556,
    556,
    556,
    556,
    556,
    556,
    556,
    556,
    556,
    556,
    333,
    333,
    584,
    584,
    584,
    611,
    975,
    722,
    722,
    722,
    722,
    667,
    611,
    778,
    722,
    278,
    556,
    722,
    611,
    833,
    722,
    778,
    667,
    778,
    722,
    667,
    611,
    722,
    667,
    944,
    667,
    667,
    611,
    333,
    278,
    333,
    584,
    556,
    333,
    556,
    611,
    556,
    611,
    556,
    333,
    611,
    611,
    278,
    278,
    556,
    278,
    889,
    611,
    611,
    611,
    611,
    389,
    556,
    333,
    611,
    556,
    778,
    556,
    556,
    500,
    389,
    280,
    389,
    584,
)

# Common Latin-1 and machining/typographic glyphs (1/1000 em).
_EXTRA_REGULAR: dict[str, int] = {
    "\u00a0": 278,
    "°": 400,
    "±": 584,
    "²": 333,
    "³": 333,
    "µ": 556,
    "·": 278,
    "¼": 834,
    "½": 834,
    "¾": 834,
    "×": 584,
    "Ø": 778,
    "÷": 584,
    "ø": 611,
    "–": 556,
    "—": 1000,
    "‘": 222,
    "’": 222,
    "“": 333,
    "”": 333,
    "•": 350,
    "…": 1000,
    "′": 191,
    "″": 355,
    "−": 584,
    "≤": 549,
    "≥": 549,
    "≠": 549,
    "≈": 838,
    "→": 838,
    "←": 838,
    "↑": 838,
    "↓": 838,
    "↔": 838,
    "Δ": 684,
    "✓": 838,
}

_EXTRA_BOLD: dict[str, int] = {
    "\u00a0": 278,
    "°": 400,
    "±": 584,
    "²": 333,
    "³": 333,
    "µ": 611,
    "·": 278,
    "¼": 834,
    "½": 834,
    "¾": 834,
    "×": 584,
    "Ø": 778,
    "÷": 584,
    "ø": 611,
    "–": 556,
    "—": 1000,
    "‘": 278,
    "’": 278,
    "“": 500,
    "”": 500,
    "•": 350,
    "…": 1000,
    "′": 238,
    "″": 474,
    "−": 584,
    "≤": 549,
    "≥": 549,
    "≠": 549,
    "≈": 838,
    "→": 838,
    "←": 838,
    "↑": 838,
    "↓": 838,
    "↔": 838,
    "Δ": 774,
    "✓": 838,
}

# Monospace advance width (1/1000 em; Consolas is ~550, Courier 600).
_MONO_WIDTH = 570
_ZERO_CATEGORIES = frozenset({"Mn", "Me", "Cf"})


def char_width_em(char: str, *, bold: bool = False, mono: bool = False) -> float:
    """Advance width of one character in em units."""
    code = ord(char)
    if unicodedata.category(char) in _ZERO_CATEGORIES:
        return 0.0
    if mono:
        return _MONO_WIDTH / 1000.0
    if 32 <= code <= 126:
        table = _ASCII_BOLD if bold else _ASCII_REGULAR
        return table[code - 32] / 1000.0
    extra = _EXTRA_BOLD if bold else _EXTRA_REGULAR
    if char in extra:
        return extra[char] / 1000.0
    return (611 if bold else 556) / 1000.0


def text_width(
    text: str, size: float, *, bold: bool = False, mono: bool = False
) -> float:
    """Estimated advance width of ``text`` at ``size`` px."""
    if not text:
        return 0.0
    if mono:
        count = sum(
            1 for ch in text if unicodedata.category(ch) not in _ZERO_CATEGORIES
        )
        return count * (_MONO_WIDTH / 1000.0) * size
    table = _ASCII_BOLD if bold else _ASCII_REGULAR
    extra = _EXTRA_BOLD if bold else _EXTRA_REGULAR
    fallback = 611 if bold else 556
    total = 0
    for ch in text:
        code = ord(ch)
        if 32 <= code <= 126:
            total += table[code - 32]
            continue
        if ch in extra:
            total += extra[ch]
            continue
        if unicodedata.category(ch) not in _ZERO_CATEGORIES:
            total += fallback
    return total * size / 1000.0
