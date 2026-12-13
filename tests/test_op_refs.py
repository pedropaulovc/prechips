"""Unit and CLI tests for the ``op_references`` cross-reference check."""

import base64
import html
import re
from pathlib import Path

import pytest

from prechips import checks
from prechips.checks import CheckError
from prechips.cli import main
from prechips.op_refs import check, iter_references
from prechips.traveler import LoadedPlan


def _plan(
    setups: list[dict],
    *,
    note: str | None = None,
    notes: list[dict] | None = None,
    path: Path = Path("plan.toml"),
) -> LoadedPlan:
    data: dict = {
        "title": "Demo block",
        "part": "DEMO-1",
        "revision": "A",
        "material": "Aluminium",
        "stock": "Bar",
        "tools": [{"id": "em", "description": "1/2 in end mill"}],
        "setups": setups,
    }
    if note is not None:
        data["note"] = note
    if notes is not None:
        data["notes"] = notes
    return LoadedPlan(data, path, None, {}, None, {})


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("As Op 10 says.", [("op", [10], [], [])]),
        ("Ops 10–30 and 40 in the vise.", [("op", [10, 30, 40], [(10, 30)], [])]),
        ("Ops 20, 30 and 40.", [("op", [20, 30, 40], [], [])]),
        ("Ops 10, 20, and 99.", [("op", [10, 20, 99], [], [])]),
        ("Setups 1, 2, or 9.", [("setup", [1, 2, 9], [], [])]),
        ("Ops 10, 20-999 - face.", [("op", [10, 20, 999], [(20, 999)], [])]),
        ("Ops 10, 20-99 in the vise.", [("op", [10, 20, 99], [(20, 99)], [])]),
        ("Ops 10, 99-20 in the vise.", [("op", [10], [], [(99, 20)])]),
        (
            "Ops 10, 20/99 in Setup 2.",
            [("op", [10, 20, 99], [], []), ("setup", [2], [], [])],
        ),
        ("Setups 1, 2/4 in the vise.", [("setup", [1, 2, 4], [], [])]),
        ("Ops 10–20, 1/4-20 bolt.", [("op", [10, 20], [(10, 20)], [])]),
        ("Ops 10–20, 5/16-18.", [("op", [10, 20], [(10, 20)], [])]),
        ("Ops 50/60 probe each boss.", [("op", [50, 60], [], [])]),
        (
            "Ops 20 to 60 and 80 through 100.",
            [("op", [20, 60, 80, 100], [(20, 60), (80, 100)], [])],
        ),
        ("Setups 1–3, 5 and 6 serve.", [("setup", [1, 3, 5, 6], [(1, 3)], [])]),
        ("Op 70, 1.00 out.", [("op", [70], [], [])]),
        ("Setup 2, 2 parallels on the bed.", [("setup", [2], [], [])]),
        ("Ops 10–20, 1/2 in end mill.", [("op", [10, 20], [(10, 20)], [])]),
        ("Ops 10–20, 4-40 tap.", [("op", [10, 20], [(10, 20)], [])]),
        ("Ops 10–20, 11/32 drill.", [("op", [10, 20], [(10, 20)], [])]),
        ("Setup 2 — 1st face.", [("setup", [2], [], [])]),
        ("Op 10 and 2nd pass.", [("op", [10], [], [])]),
        ("Setup 1 — 304L stainless.", [("setup", [1], [], [])]),
        ("Ops 20 and 30–40.", [("op", [20, 30, 40], [(30, 40)], [])]),
        ("Setups 2–3, 1-2-3 blocks.", [("setup", [2, 3], [(2, 3)], [])]),
        ("Op 10, 6 in/min feed.", [("op", [10], [], [])]),
        ("Op 10.5 is ignored as a decimal.", []),
        ("DWG-01's Op 99 cuts the mate.", []),
        ("See its own traveler's Op 80 and another sheet’s Setup 9.", []),
        ("Ops 40–20 backwards.", [("op", [], [], [(40, 20)])]),
    ],
)
def test_iter_references_parses_ranges_and_ignores_measurements(text, expected):
    parsed = [
        (kind, numbers, ranges, backwards)
        for kind, _raw, numbers, ranges, backwards in iter_references(text)
    ]
    assert parsed == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # External-traveler references are ignored.
        ("DWG-22's traveler (Setup 7 or 8) sends the drum back.", []),
        ("If the DWG-22 arbor's traveler (Setup 7) asks for a larger bore.", []),
        (
            (
                "Finished by its own traveler through its Setup 11 "
                "(all but its two 2-56 taps, which its Setup 13 cuts after Setup 4 here)."
            ),
            [("setup", [4], [], [])],
        ),
        (
            (
                "The block (from its traveler's Setup 11, the arbor's traveler's "
                "Setup 7, and DWG-01's traveler's Op 40) lies on parallels."
            ),
            [],
        ),
        ("Make another block by its traveler (to its Setup 11) and rerun.", []),
        ("Send the block back to its own traveler (PART-02, Setup 13).", []),
        (
            (
                "Other parts run their traveler: follow their Setup 11, their own Op 90, "
                "and its Op 200."
            ),
            [],
        ),
        ("PART-02: its Op 200 and its Setup 11 run first.", []),
        (
            (
                "PART-03's Setup 3 only, then its Op 140 depth check and its Setup 5 "
                "pair mark; its Setup 4 is skipped. Then Setup 2 here."
            ),
            [("setup", [2], [], [])],
        ),
        ("Check that traveler's Op 200 and another traveler (Setup 5).", []),
        ("The mate's traveler (Ops 10–30) and the clips' traveler (Setup 4).", []),
        ("See 'note', then the clips' traveler (Setup 4).", []),
        ("The PART-03 traveler (Setups 3–5) and PART-03 traveler's Op 40.", []),
        (
            (
                "DWG-22’s traveler (Setup 7), that traveler’s Op 200, "
                "and the clips’ traveler (Setup 4)."
            ),
            [],
        ),
        ("That gear is made again (its traveler, Setups 1–3).", []),
        (
            "To PART-03's traveler, Setups 3-5, then back here (Setup 13).",
            [("setup", [13], [], [])],
        ),
        ("Pair pilot (PART-03 traveler, Setups 3-5).", []),
        (
            "It goes back to its own traveler, then Op 430 again.",
            [("op", [430], [], [])],
        ),
        (
            "By its traveler (Setup 11, after Setup 99 here) and then Setup 88.",
            [("setup", [99], [], []), ("setup", [88], [], [])],
        ),
        # Nested parentheses inside external-traveler parentheticals.
        ("DWG-22's traveler (Setup 7 (rough) or 8).", []),
        ("Send to its own traveler (PART-02 (rev B), Setup 13).", []),
        ("The arbor's traveler (see note (A), Setup 7).", []),
        (
            "DWG-22's traveler (Setup 7 (rough), after Setup 99 here) and Setup 88.",
            [("setup", [99], [], []), ("setup", [88], [], [])],
        ),
        # Chained external refs and "<CODE>'s own".
        ("DWG-03's traveler, Setup 3 and Op 40.", []),
        ("DWG-03's traveler, Setup 3, Op 40.", []),
        ("its traveler's Setup 3 and Op 40.", []),
        ("DWG-01's Setup 3, Op 40.", []),
        ("DWG-01's own Op 30.", []),
        ("DWG-01's Setup 3 and Op 99 here.", [("op", [99], [], [])]),
        # Inline markdown around external and local tokens.
        ("`DWG-22`'s traveler (Setup 7) and its **traveler** (Setup 8).", []),
        (
            "By its traveler (Setup 11, after **Setup 99** here).",
            [("setup", [99], [], [])],
        ),
        (
            "By its traveler (Setup 11, see `Setup 99` here).",
            [("setup", [99], [], [])],
        ),
        ("**this** part's traveler (Setup 99).", [("setup", [99], [], [])]),
        # Cross-line local determiners, foreign nouns after "our", phrase boundaries.
        ("Use this\nDWG-22's traveler (Setup 7).", []),
        ("Send this to DWG-22's traveler (Setup 7).", []),
        ("our partner's traveler (Setup 99) and our mate's traveler (Setup 7).", []),
        ("this mating part's traveler (Setup 7).", []),
        # External sheet/plan document nouns (while "part" stays excluded).
        (
            (
                "another sheet (Setup 5), DWG-22's sheet (Setup 7), "
                "its own sheet, Setups 1–3, and its own plan (Setup 11)."
            ),
            [],
        ),
        ("Fit the mating part (Setup 99).", [("setup", [99], [], [])]),
        (
            "Write L on the sheet (Setup 99 zeroes from them).",
            [("setup", [99], [], [])],
        ),
        # Local references remain checked (multi-word names, bare codes, pronouns).
        (
            "Setup 1's Op 99 and this setup's Op 88.",
            [("setup", [1], [], []), ("op", [99], [], []), ("op", [88], [], [])],
        ),
        (
            "this traveler's Setup 99 and the traveler's Setup 88.",
            [("setup", [99], [], []), ("setup", [88], [], [])],
        ),
        (
            "this traveler, Setup 99 and the traveler, Op 88.",
            [("setup", [99], [], []), ("op", [88], [], [])],
        ),
        (
            "Write L on the traveler (Setup 99 grips it) and this traveler (Setup 88).",
            [("setup", [99], [], []), ("setup", [88], [], [])],
        ),
        (
            "this part's traveler (Setup 99) and this part's traveler's Op 88.",
            [("setup", [99], [], []), ("op", [88], [], [])],
        ),
        (
            "this base bar's traveler (Setup 99) and this base bar's traveler's Setup 88.",
            [("setup", [99], [], []), ("setup", [88], [], [])],
        ),
        (
            "our end bracket's traveler, Setup 99 and this same part's traveler (Setup 88).",
            [("setup", [99], [], []), ("setup", [88], [], [])],
        ),
        ("this-part's traveler (Setup 99).", [("setup", [99], [], [])]),
        (
            (
                "this PART-03 traveler (Setup 99), this DEMO-1 traveler's Setup 88, "
                "our DEMO-1 traveler, Setup 77, and this DEMO-1's Op 66."
            ),
            [
                ("setup", [99], [], []),
                ("setup", [88], [], []),
                ("setup", [77], [], []),
                ("op", [66], [], []),
            ],
        ),
        (
            "Run Setup 1 and its Op 99.",
            [("setup", [1], [], []), ("op", [99], [], [])],
        ),
        (
            "In Setup 1, skip its Ops 20–99.",
            [("setup", [1], [], []), ("op", [20, 99], [(20, 99)], [])],
        ),
        (
            "Setups 1–2 and their Ops 90–100.",
            [("setup", [1, 2], [(1, 2)], []), ("op", [90, 100], [(90, 100)], [])],
        ),
        ("Redo its Ops 30–10.", [("op", [], [], [(30, 10)])]),
        (
            "Each front goes through its Setup 99; both halves finish in their Setup 88.",
            [("setup", [99], [], []), ("setup", [88], [], [])],
        ),
        (
            "Follow PART-02's traveler, then run Setup 1 and its Op 99.",
            [("setup", [1], [], []), ("op", [99], [], [])],
        ),
        (
            "Follow PART-02's traveler. In this traveler, run its Setup 99.",
            [("setup", [99], [], [])],
        ),
        ("For this DEMO-1, run its Setup 99.", [("setup", [99], [], [])]),
        # Quoted phrases ending in s', contractions, ALL-CAPS prose, leading hyphens.
        (
            (
                "The 'as is' traveler (Setup 99), the 'first pass' traveler (Setup 88), "
                "the 'two parts' traveler (Setup 77), and the ‘two parts’ traveler (Setup 66)."
            ),
            [
                ("setup", [99], [], []),
                ("setup", [88], [], []),
                ("setup", [77], [], []),
                ("setup", [66], [], []),
            ],
        ),
        (
            "Here's traveler (Setup 99) and that's traveler (Setup 88).",
            [("setup", [99], [], []), ("setup", [88], [], [])],
        ),
        (
            (
                "IN-PROCESS TRAVELER (SETUP 99), AS-IS TRAVELER (SETUP 88), "
                "TWO-STAGE TRAVELER (SETUP 77), ONE-PIECE TRAVELER, SETUP 66, "
                "and non-PART-03 traveler (Setup 55)."
            ),
            [
                ("setup", [99], [], []),
                ("setup", [88], [], []),
                ("setup", [77], [], []),
                ("setup", [66], [], []),
                ("setup", [55], [], []),
            ],
        ),
        (
            "Check (Setup 99) and (see Setup 88).",
            [("setup", [99], [], []), ("setup", [88], [], [])],
        ),
        (
            "Fits Setup 99 and hits Op 88.",
            [("setup", [99], [], []), ("op", [88], [], [])],
        ),
        (
            "The in-process traveler (Setup 99) and 'as-is' traveler (Setup 88).",
            [("setup", [99], [], []), ("setup", [88], [], [])],
        ),
        ("PART-02: its Setup 11 (and Setup 99).", [("setup", [99], [], [])]),
    ],
)
def test_iter_references_external_traveler_scoping(text, expected):
    parsed = [
        (kind, numbers, ranges, backwards)
        for kind, _raw, numbers, ranges, backwards in iter_references(text)
    ]
    assert parsed == expected


def test_external_traveler_references_pass_check(tmp_path):
    (tmp_path / "s1.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 80">'
        '<text class="title" x="10" y="20">Setup 1: pair at PART-03 '
        "(its traveler, Setups 3–5)</text>"
        '<text x="10" y="50">Then to PART-03\'s traveler, Setups 3–5, '
        "and back to Setup 2.</text></svg>",
        encoding="utf-8",
    )
    loaded = _plan(
        [
            {
                "title": "One",
                "holding": "From its traveler's Setup 11 (see its Setup 11's picture).",
                "diagram": {"file": "s1.svg", "alt": "Setup 1 view."},
                "operations": [
                    {
                        "instruction": (
                            "If `DWG-22`'s traveler (Setup 7 (rough) or 8) or the DWG-22 "
                            "arbor's traveler (Setup 7) asks, ream. "
                            "See DWG-22's traveler (Setup 7 (rough) or Setup 2's picture)."
                        )
                    },
                    {
                        "instruction": (
                            "Send back to its own traveler (PART-02 (rev B), Setup 13), "
                            "another sheet (Setup 5), or our mate's traveler (Ops 50–90). "
                            "Follow that traveler's Op 200, DWG-01's own Op 90, "
                            "DWG-03's traveler, Setup 3 and Op 40, and their Setup 11."
                        ),
                        "inspection": "Make another by its traveler (to its Setup 11).",
                    },
                ],
            },
            {"title": "Two", "operations": [{"instruction": "Deburr."}]},
        ],
        notes=[
            {
                "title": "Pair",
                "rows": [
                    [
                        "Pair",
                        (
                            "Finished by its own traveler through its Setup 11 "
                            "(all but its two taps, which its Setup 13 cuts after Setup 2 here)."
                        ),
                    ]
                ],
            }
        ],
        path=tmp_path / "plan.toml",
    )
    check(loaded)


@pytest.mark.parametrize(
    ("text", "expected_fragment"),
    [
        (
            (
                "Finished by its own traveler through its Setup 11 "
                "(all but its two taps, which its Setup 13 cuts after Setup 99 here)."
            ),
            "names Setup 99",
        ),
        (
            "Make another by its traveler (Setup 11, after Setup 99 here).",
            "names Setup 99",
        ),
        (
            "Make another by its traveler (Setup 11, after **Setup 99** here).",
            "names Setup 99",
        ),
        (
            "Make another by its traveler (Setup 11, see `Setup 99` here).",
            "names Setup 99",
        ),
        ("By its traveler (Setup 11), then run Setup 99.", "names Setup 99"),
        ("Follow this traveler's Setup 99.", "names Setup 99"),
        ("Follow the traveler's Setup 99.", "names Setup 99"),
        ("See this traveler (Setup 99).", "names Setup 99"),
        ("Write L on the traveler (Setup 99 grips it).", "names Setup 99"),
        ("See this part's traveler (Setup 99).", "names Setup 99"),
        ("See **this** part's traveler (Setup 99).", "names Setup 99"),
        ("See this base bar's traveler (Setup 99).", "names Setup 99"),
        ("See this base bar's traveler's Setup 99.", "names Setup 99"),
        ("See our end bracket's traveler, Setup 99.", "names Setup 99"),
        ("See this-part's traveler (Setup 99).", "names Setup 99"),
        ("See this PART-03 traveler (Setup 99).", "names Setup 99"),
        ("See this DEMO-1 traveler's Setup 99.", "names Setup 99"),
        ("Run Setup 1 and its Op 99.", "names Op 99"),
        ("In Setup 1, skip its Ops 20–99.", "names Op 99"),
        ("Setups 1–2 and their Ops 90–100.", "names Op 90"),
        (
            "See Setup 1 and its Op 20's picture.",
            "names an operation without a diagram",
        ),
        ("Redo its Ops 30–10.", "reversed range (30 to 10)"),
        ("Each front goes through its Setup 99.", "names Setup 99"),
        ("Both halves finish in their Setup 99.", "names Setup 99"),
        ("Follow PART-02's traveler, then run Setup 1 and its Op 99.", "names Op 99"),
        ("The 'as is' traveler (Setup 99).", "names Setup 99"),
        ("The 'first pass' traveler (Setup 99).", "names Setup 99"),
        ("The 'two parts' traveler (Setup 99).", "names Setup 99"),
        ("Here's traveler (Setup 99).", "names Setup 99"),
        ("IN-PROCESS TRAVELER (SETUP 99).", "names Setup 99"),
        ("TWO-STAGE TRAVELER (SETUP 99).", "names Setup 99"),
        ("non-PART-03 traveler (Setup 99).", "names Setup 99"),
        ("Repeat Setup 1's Op 99.", "names Op 99"),
        ("Repeat this setup's Op 99.", "names Op 99"),
        ("Check (Setup 99) before finishing.", "names Setup 99"),
        ("Check (see Setup 99) before finishing.", "names Setup 99"),
        (
            "Follow this traveler's Setup 2's picture.",
            "names a setup without a diagram",
        ),
        (
            "Compare by its traveler (Setup 11, see Setup 2's picture here).",
            "names a setup without a diagram",
        ),
        (
            "Compare by its traveler (Setup 11, see **Setup 2's picture** here).",
            "names a setup without a diagram",
        ),
    ],
)
def test_local_references_near_external_traveler_still_refuse(text, expected_fragment):
    loaded = _plan(
        [
            {"title": "One", "operations": [{"instruction": text}]},
            {"title": "Two", "operations": [{"instruction": "Deburr."}]},
        ]
    )
    with pytest.raises(CheckError, match=re.escape(expected_fragment)):
        check(loaded)


def test_valid_op_and_setup_references_pass():
    loaded = _plan(
        [
            {
                "title": "Face",
                "holding": "Vise as Setup 2.",
                "operations": [
                    {"instruction": "Face top. See Ops 10–30."},
                    {"instruction": "Spot. Repeat Op 10 in the vise."},
                ],
            },
            {
                "title": "Drill",
                "inspection": ["Check after Setups 1 and 2."],
                "operations": [
                    {
                        "instruction": "Drill; DWG-02's Op 99 fits later.",
                        "instruction_detailed": "Match Ops 10, 20 and 30.",
                        "steps": [
                            {"kind": "check", "text": "Verify Op 20 and Setup 1."}
                        ],
                    }
                ],
            },
        ],
        note="Setups 1–2 cover the whole part.",
        notes=[{"title": "Notes", "rows": [["Order", "Run Ops 10 to 30."]]}],
    )
    check(loaded)


@pytest.mark.parametrize(
    ("text", "expected_fragment"),
    [
        ("Repeat Op 40 after flipping.", "names Op 40, not in the plan's Op 10–30"),
        ("Check op 25 carefully.", "names Op 25, not in the plan's Op 10–30"),
        ("Run Ops 10 and 99 in the vise.", "names Op 99"),
        ("Redo Ops 30–10.", "reversed range (30 to 10)"),
        ("Check Ops 10–999999999.", "names Op 999999999"),
        ("Re-clamp as Setup 3.", "names Setup 3, not in the plan's Setup 1–2"),
        ("Skip Setups 2–1.", "reversed range (2 to 1)"),
        ("See Op 20's picture.", "names an operation without a diagram"),
        ("See Setup 2's picture.", "names a setup without a diagram"),
    ],
)
def test_dangling_and_reversed_references_refuse(text, expected_fragment):
    loaded = _plan(
        [
            {
                "title": "One",
                "operations": [{"instruction": "Face."}, {"instruction": text}],
            },
            {"title": "Two", "operations": [{"instruction": "Deburr."}]},
        ]
    )
    with pytest.raises(CheckError, match=re.escape(expected_fragment)):
        check(loaded)


def test_dangling_reference_in_a_setup_zero_refuses():
    loaded = _plan(
        [
            {
                "title": "One",
                "zero": {"offset": "G54", "z": "the face cut in Op 40"},
                "operations": [{"instruction": "Face."}],
            }
        ]
    )
    with pytest.raises(CheckError, match=re.escape("zero.z")):
        check(loaded)


def test_svg_text_openings_and_picture_cross_refs(tmp_path):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100">'
        '<text class="title" x="10" y="20">{title}</text>'
        '<text x="10" y="50">{body}</text></svg>'
    )
    (tmp_path / "s1.svg").write_text(
        svg.format(title="Setup 1, Ops 10–20", body="Before Setup 2."), encoding="utf-8"
    )
    (tmp_path / "op20.svg").write_text(
        svg.format(title="Op 20: drill", body="Follows Setup 1's picture."),
        encoding="utf-8",
    )
    plan_path = tmp_path / "plan.toml"
    loaded = _plan(
        [
            {
                "title": "One",
                "diagram": {"file": "s1.svg", "alt": "Setup 1: face and drill."},
                "operations": [
                    {"instruction": "Face."},
                    {
                        "instruction": "Drill; see Op 20's picture.",
                        "diagram": {"file": "op20.svg", "alt": "Op 20: drill view."},
                    },
                ],
            },
            {"title": "Two", "operations": [{"instruction": "Inspect."}]},
        ],
        path=plan_path,
    )
    check(loaded)

    # Op diagram opening with the wrong op number refuses.
    (tmp_path / "op20.svg").write_text(
        svg.format(title="Op 30: wrong op", body="Body"), encoding="utf-8"
    )
    with pytest.raises(CheckError, match="opens with 'Op 30', not its own Op 20"):
        check(loaded)

    # Op diagram referring to itself as "Op 20's picture" refuses.
    (tmp_path / "op20.svg").write_text(
        svg.format(title="Op 20: drill", body="As Op 20's picture shows."),
        encoding="utf-8",
    )
    with pytest.raises(CheckError, match="refers to this same diagram"):
        check(loaded)

    # Setup diagram opening with another setup refuses.
    (tmp_path / "op20.svg").write_text(
        svg.format(title="Op 20: drill", body="Clean."), encoding="utf-8"
    )
    (tmp_path / "s1.svg").write_text(
        svg.format(title="Setup 2: shifted", body="Body"), encoding="utf-8"
    )
    with pytest.raises(CheckError, match="opens with 'Setup 2', not its own Setup 1"):
        check(loaded)

    # Dangling op reference inside SVG body refuses.
    (tmp_path / "s1.svg").write_text(
        svg.format(title="Setup 1: fine", body="Compare Op 90."), encoding="utf-8"
    )
    with pytest.raises(CheckError, match="names Op 90"):
        check(loaded)

    # Setup diagram opening with a range covering its setup passes; op diagram
    # opening with a range starting at its op passes within its setup, and refuses
    # if the range runs into another setup.
    (tmp_path / "s1.svg").write_text(
        svg.format(title="Setups 1–2: overview", body="Clean."), encoding="utf-8"
    )
    (tmp_path / "op20.svg").write_text(
        svg.format(title="Ops 10–20: wrong start", body="Clean."), encoding="utf-8"
    )
    with pytest.raises(CheckError, match="opens with 'Ops 10–20', not its own Op 20"):
        check(loaded)
    (tmp_path / "op20.svg").write_text(
        svg.format(title="Ops 20–30: crosses setup", body="Clean."), encoding="utf-8"
    )
    with pytest.raises(CheckError, match="outside its setup's Ops 10–20"):
        check(loaded)


def test_missing_svg_is_skipped_by_op_references(tmp_path):
    loaded = _plan(
        [
            {
                "title": "One",
                "diagram": {"file": "missing.svg", "alt": "Setup 1 view."},
                "operations": [{"instruction": "Face."}],
            }
        ],
        path=tmp_path / "plan.toml",
    )
    check(loaded)


def test_a_bad_ref_token_in_a_picture_is_a_finding(tmp_path):
    (tmp_path / "s1.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 40">'
        '<text class="title" x="10" y="20">{{op.gone}}: face</text></svg>',
        encoding="utf-8",
    )
    loaded = _plan(
        [
            {
                "title": "One",
                "diagram": {"file": "s1.svg", "alt": "Setup 1 view."},
                "operations": [{"instruction": "Face."}],
            }
        ],
        path=tmp_path / "plan.toml",
    )
    with pytest.raises(CheckError, match="no operation has id 'gone'"):
        check(loaded)

    (tmp_path / "s1.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 40">'
        '<text class="title" x="10" y="20">{{setup.gone}}: face</text></svg>',
        encoding="utf-8",
    )
    with pytest.raises(CheckError, match="no setup has id 'gone'"):
        check(loaded)


def test_cli_enforces_op_references_and_supports_disable_check(tmp_path, capsys):
    plan = tmp_path / "plan.toml"
    out = tmp_path / "traveler.html"
    profile = tmp_path / "profile.toml"
    profile.write_text(
        'name = "refs"\nfeatures = []\nenforce = ["op_references"]\n',
        encoding="utf-8",
    )
    plan.write_text(
        'title = "Block"\npart = "DEMO"\nrevision = "A"\n'
        'material = "Al"\nstock = "Bar"\n'
        '[[tools]]\nid = "t"\ndescription = "End mill"\n'
        '[[setups]]\ntitle = "Face"\nmachine = "Mill"\n'
        '[[setups.operations]]\ntool = "t"\ninstruction = "Repeat Op 50."\n',
        encoding="utf-8",
    )
    assert (
        main(["traveler", str(plan), "--profile", str(profile), "--out", str(out)]) == 2
    )
    err = capsys.readouterr().err
    assert "op_references:" in err
    assert "--disable-check op_references" in err
    assert not out.exists()

    assert (
        main(
            [
                "traveler",
                str(plan),
                "--profile",
                str(profile),
                "--disable-check",
                "op_references",
                "--out",
                str(out),
            ]
        )
        == 0
    )
    assert out.exists()
    assert "op_references" not in out.read_text(encoding="utf-8")


def test_checks_run_wraps_error_with_opt_out():
    loaded = _plan([{"title": "One", "operations": [{"instruction": "See Op 90."}]}])
    with pytest.raises(CheckError, match="--disable-check op_references"):
        checks.run("op_references", loaded)


def test_opening_order_g_title_inheritance_and_tspan_separation(tmp_path):
    # Op 20 diagram opening with "Ops 20 and 30–40" keeps left-to-right order
    # (numbers[0] == 20) and passes; Op 30 opening with "Ops 10 and 30–40"
    # refuses because numbers[0] == 10 != 30.
    (tmp_path / "op20.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 80">'
        '<g class="title"><text x="10" y="20">Ops 20 and 30–40: drill</text></g>'
        '<text x="10" y="50"><tspan>After Setup 2</tspan>'
        '<tspan dy="14">1/2 in mill</tspan></text></svg>',
        encoding="utf-8",
    )
    (tmp_path / "op30.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 80">'
        '<g class="title"><text x="10" y="20">Ops 10 and 30–40: bad</text></g>'
        "</svg>",
        encoding="utf-8",
    )
    loaded = _plan(
        [
            {
                "title": "Main",
                "operations": [
                    {"instruction": "Spot."},
                    {
                        "instruction": "Drill 1.",
                        "diagram": {"file": "op20.svg", "alt": "Drill 1."},
                    },
                    {"instruction": "Drill 2."},
                    {"instruction": "Drill 3."},
                ],
            },
            {"title": "Finish", "operations": [{"instruction": "Deburr."}]},
        ],
        path=tmp_path / "plan.toml",
    )
    check(loaded)

    # Attaching op30.svg (inside <g class="title">) to Op 30 refuses.
    loaded.data["setups"][0]["operations"][2]["diagram"] = {
        "file": "op30.svg",
        "alt": "Drill 2.",
    }
    with pytest.raises(
        CheckError, match="opens with 'Ops 10 and 30–40', not its own Op 30"
    ):
        check(loaded)

    # <g class="title"> on a setup diagram also checks opening Setup number.
    loaded.data["setups"][0]["operations"][2].pop("diagram")
    (tmp_path / "s1.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 80">'
        '<g class="title"><text x="10" y="20">Setup 2: shifted</text></g></svg>',
        encoding="utf-8",
    )
    loaded.data["setups"][0]["diagram"] = {"file": "s1.svg", "alt": "Setup view."}
    with pytest.raises(CheckError, match="opens with 'Setup 2', not its own Setup 1"):
        check(loaded)

    # Adjacent unpositioned tspans for possessives stay intact ("Op 20's picture").
    (tmp_path / "s1.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 80">'
        '<text x="10" y="20"><tspan>See Op 30</tspan><tspan>\'s picture</tspan></text>'
        "</svg>",
        encoding="utf-8",
    )
    with pytest.raises(CheckError, match="names an operation without a diagram"):
        check(loaded)

    # Opening references separated by em-dash or middot still check the Op number.
    loaded.data["setups"][0].pop("diagram")
    (tmp_path / "op20.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 80">'
        '<text class="title" x="10" y="20">Setup 1 — Op 20: drill</text></svg>',
        encoding="utf-8",
    )
    check(loaded)

    for sep in ("—", "·", "-"):
        (tmp_path / "op20.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 80">'
            f'<text class="title" x="10" y="20">Setup 1 {sep} Op 30: drill</text></svg>',
            encoding="utf-8",
        )
        with pytest.raises(CheckError, match="opens with 'Op 30', not its own Op 20"):
            check(loaded)


_ID_PLAN = """\
title = "Block"
part = "DEMO"
revision = "A"
material = "Al"
stock = "Bar"
note = "Setups {{{{setup.face:d}}}}–{{{{setup.drill:d}}}} and Ops {{{{op.face:d}}}}–{{{{op.drill:d}}}} in the vise."

[[tools]]
id = "t"
description = "End mill"

[[setups]]
id = "face"
title = "Face"
machine = "Mill"
diagram = {{ file = "face.svg", alt = "{{{{setup.face}}}}: face." }}

[[setups.operations]]
id = "face"
tool = "t"
instruction = "Face; {{{{setup.drill}}}} ({{{{op.drill}}}}) drills through."

[[setups.operations]]
tool = "t"
instruction = "Spot."

[[setups]]
{drill_setup_id}
title = "Drill"
machine = "Mill"
zero = {{ offset = "G54", z = "face cut in {{{{setup.face}}}}, {{{{op.face}}}}" }}

[[setups.operations]]
{drill_id}
tool = "t"
steps = [{{ kind = "check", text = "As {{{{setup.face}}}} / {{{{op.face}}}} left it." }}]
diagram = {{ file = "drill.svg", alt = "{{{{setup.drill}}}}, {{{{op.drill}}}}: drill." }}
"""

_ID_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 40">'
    '<text class="title" x="10" y="20">{title}</text></svg>'
)


def _render_ids(
    tmp_path,
    *,
    drill_setup_id='id = "drill"',
    drill_id='id = "drill"',
    face_title="{{setup.face}}: face",
    title="{{setup.drill}}, {{op.drill}}: drill",
    cites="",
):
    plan = tmp_path / "plan.toml"
    out = tmp_path / "traveler.html"
    profile = tmp_path / "profile.toml"
    profile.write_text(
        'name = "ids"\nfeatures = ["setup_diagrams"]\nenforce = ["op_references"]\n',
        encoding="utf-8",
    )
    plan.write_text(
        _ID_PLAN.format(drill_setup_id=drill_setup_id, drill_id=drill_id) + cites,
        encoding="utf-8",
    )
    (tmp_path / "face.svg").write_text(
        _ID_SVG.format(title=face_title), encoding="utf-8"
    )
    (tmp_path / "drill.svg").write_text(_ID_SVG.format(title=title), encoding="utf-8")
    code = main(["traveler", str(plan), "--profile", str(profile), "--out", str(out)])
    return code, out


def test_setup_and_op_tokens_print_their_numbers(tmp_path):
    from prechips.traveler import operation_numbers, ref_numbers, setup_numbers

    code, out = _render_ids(tmp_path)
    assert code == 0
    sheet = out.read_text(encoding="utf-8")
    text = html.unescape(sheet)
    # Setup and op namespaces are independent: both may reuse "face" and "drill".
    # Op 30 is the second setup's first operation: ids do not change numbering.
    assert "Setups 1–2 and Ops 10–30 in the vise." in text
    assert "Face; Setup 2 (Op 30) drills through." in text
    assert "face cut in Setup 1, Op 10" in text
    assert "As Setup 1 / Op 10 left it." in text
    assert 'alt="Setup 1: face."' in sheet
    assert 'alt="Setup 2, Op 30: drill."' in sheet
    svgs = [
        base64.b64decode(svg).decode("utf-8")
        for svg in re.findall(r"base64,([A-Za-z0-9+/=]+)", sheet)
    ]
    assert len(svgs) == 2
    assert ">Setup 1: face<" in svgs[0]
    assert ">Setup 2, Op 30: drill<" in svgs[1]
    assert "{{setup." not in text
    assert "{{op." not in text
    # Setup and op ids ride unprinted on <section> and the op number cell.
    assert '<section data-setup="face">' in sheet
    assert '<section data-setup="drill">' in sheet
    assert '<td class="op-number" data-op="face">10</td>' in sheet
    assert '<td class="op-number">20</td>' in sheet
    assert '<td class="op-number" data-op="drill">30</td>' in sheet

    raw = {
        "setups": [
            {"id": "face", "operations": [{"id": "face"}, {}]},
            {"operations": [{}]},
            {"id": "drill", "operations": [{"id": "drill"}]},
        ]
    }
    assert setup_numbers(raw) == {"face": 1, "drill": 3}
    assert operation_numbers(raw) == {"face": 10, "drill": 40}
    assert ref_numbers(raw) == {
        "setup": {"face": 1, "drill": 3},
        "op": {"face": 10, "drill": 40},
    }


def test_a_picture_opening_with_another_setup_or_ops_token_refuses(tmp_path, capsys):
    code, _ = _render_ids(tmp_path, title="{{op.face}}: drill")
    assert code == 2
    assert "opens with 'Op 10', not its own Op 30" in capsys.readouterr().err

    code, _ = _render_ids(tmp_path, face_title="{{setup.drill}}: face")
    assert code == 2
    assert "opens with 'Setup 2', not its own Setup 1" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("drill_setup_id", "drill_id", "title", "message"),
    [
        (
            'id = "face"',
            'id = "drill"',
            "Drill",
            "setups[2].id: duplicate setup id 'face'",
        ),
        (
            'id = "Drill_1"',
            'id = "drill"',
            "Drill",
            "setups[2].id: expected a kebab-case id",
        ),
        (
            "",
            'id = "drill"',
            "Drill",
            "plan.note: {{setup.drill:d}}: no setup has id 'drill'",
        ),
        (
            'id = "drill"',
            'id = "face"',
            "Drill",
            "setups[2].operations[1].id: duplicate operation id 'face'",
        ),
        (
            'id = "drill"',
            'id = "Drill_1"',
            "Drill",
            "setups[2].operations[1].id: expected a kebab-case id",
        ),
        ('id = "drill"', 'id = "drill--1"', "Drill", "expected a kebab-case id"),
        (
            'id = "drill"',
            "",
            "Drill",
            "plan.note: {{op.drill:d}}: no operation has id 'drill'",
        ),
        (
            'id = "drill"',
            'id = "drill"',
            "{{op.dril}}",
            "drill.svg': {{op.dril}}: no operation has id",
        ),
        (
            'id = "drill"',
            'id = "drill"',
            "{{setup.dril}}",
            "drill.svg': {{setup.dril}}: no setup has id",
        ),
        (
            'id = "drill"',
            'id = "drill"',
            "{{op.drill:.1f}}",
            "takes only the d format",
        ),
        (
            'id = "drill"',
            'id = "drill"',
            "{{setup.drill:.1f}}",
            "takes only the d format",
        ),
        (
            'id = "drill"',
            'id = "drill"',
            "{{op.drill:d}",
            "malformed reference token '{{op.drill:d}<",
        ),
        (
            'id = "drill"',
            'id = "drill"',
            "{{setup.drill:d}",
            "malformed reference token '{{setup.drill:d}<",
        ),
        (
            'id = "drill"',
            'id = "drill"',
            "{{op.a{{op.drill}}}}",
            "malformed reference token '{{op.a{{op.drill}}}}<",
        ),
        (
            'id = "drill"',
            'id = "drill"',
            "{{{{op.drill}}}}",
            "malformed reference token '{{op.drill}}}}<",
        ),
        (
            'id = "drill"',
            'id = "drill"',
            "{{{{setup.drill}}}}",
            "malformed reference token '{{setup.drill}}}}<",
        ),
        (
            'id = "drill"',
            'id = "drill"',
            "{{{setup.drill}}",
            "malformed reference token '{{setup.drill}}<",
        ),
        (
            'id = "drill"',
            'id = "drill"',
            "{{setup.drill}}}",
            "malformed reference token '{{setup.drill}}}<",
        ),
        (
            'id = "drill"',
            'id = "drill"',
            "{{{op.drill}}",
            "malformed reference token '{{op.drill}}<",
        ),
        (
            'id = "drill"',
            'id = "drill"',
            "{{op.drill}}}",
            "malformed reference token '{{op.drill}}}<",
        ),
    ],
)
def test_bad_setup_and_op_ids_and_tokens_refuse(
    tmp_path, capsys, drill_setup_id, drill_id, title, message
):
    code, out = _render_ids(
        tmp_path, drill_setup_id=drill_setup_id, drill_id=drill_id, title=title
    )
    assert code == 2
    assert message in capsys.readouterr().err
    assert not out.exists()


def test_a_plan_cites_another_plans_setups_and_ops_by_name_and_id(tmp_path, capsys):
    (tmp_path / "plate").mkdir()
    (tmp_path / "plate" / "plan.toml").write_text(
        "[[setups]]\n"
        "[[setups.operations]]\n"
        "[[setups]]\n"
        "[[setups.operations]]\n"
        "[[setups]]\n"
        'id = "tap-setup"\n'
        "[[setups.operations]]\n"
        "[[setups.operations]]\n"
        'id = "tap-op"\n'
        "[[setups]]\n"
        'id = "bore-mating"\n'
        "[[setups.operations]]\n",
        encoding="utf-8",
    )
    cites = '\n[plans]\nplate = "plate/plan.toml"\n'
    # Cited Setup 3 / Op 40 exceed this plan's Setup 1-2 / Op 10-30, and appear
    # in prose (including "'s picture" and keyword-suffixed ids like "tap-setup"
    # and "tap-op") plus an SVG title; op_references must not mis-validate them
    # as local references.
    plan_file = tmp_path / "plan.toml"
    out = tmp_path / "traveler.html"
    profile = tmp_path / "profile.toml"
    profile.write_text(
        'name = "ids"\nfeatures = ["setup_diagrams"]\nenforce = ["op_references"]\n',
        encoding="utf-8",
    )
    plan_text = _ID_PLAN.format(
        drill_setup_id='id = "drill"', drill_id='id = "drill"'
    ).replace(
        "Spot.",
        "Pilot as the plate's {{setup.plate.tap-setup}} ({{op.plate.tap-op}}); "
        "see {{setup.plate.tap-setup}}'s picture and {{op.plate.tap-op}}'s picture; "
        "check {{setup.plate.tap-setup}} 99 and {{op.plate.tap-op}} 99.",
    )
    plan_file.write_text(plan_text + cites, encoding="utf-8")
    (tmp_path / "face.svg").write_text(
        _ID_SVG.format(title="{{setup.face}}: face"), encoding="utf-8"
    )
    (tmp_path / "drill.svg").write_text(
        _ID_SVG.format(title="{{setup.plate.tap-setup}}, {{op.plate.tap-op}}: pilot"),
        encoding="utf-8",
    )
    code = main(
        ["traveler", str(plan_file), "--profile", str(profile), "--out", str(out)]
    )
    assert code == 0
    sheet = out.read_text(encoding="utf-8")
    assert "Pilot as the plate&#x27;s Setup 3 (Op 40);" in sheet
    svgs = [
        base64.b64decode(svg).decode("utf-8")
        for svg in re.findall(r"base64,([A-Za-z0-9+/=]+)", sheet)
    ]
    assert ">Setup 3, Op 40: pilot<" in svgs[1]

    # A cited id ending in "-mating" must not create a word boundary that hides
    # a broken local "its Setup 99" / "its Op 99" reference later in the text.
    bad_plan = tmp_path / "bad_mating.toml"
    bad_plan.write_text(
        _ID_PLAN.format(drill_setup_id='id = "drill"', drill_id='id = "drill"').replace(
            "Spot.",
            "After {{setup.plate.bore-mating}} part, run its Setup 99.",
        )
        + cites,
        encoding="utf-8",
    )
    bad_out = tmp_path / "bad.html"
    code = main(
        ["traveler", str(bad_plan), "--profile", str(profile), "--out", str(bad_out)]
    )
    assert code == 2
    assert "names Setup 99" in capsys.readouterr().err

    # --out must not overwrite a cited [plans] file.
    code = main(
        [
            "traveler",
            str(plan_file),
            "--profile",
            str(profile),
            "--out",
            str(tmp_path / "plate" / "plan.toml"),
        ]
    )
    assert code == 2
    assert "output must not overwrite" in capsys.readouterr().err

    code, _ = _render_ids(tmp_path, title="{{op.plate.tap}}", cites=cites)
    assert code == 2
    assert (
        "{{op.plate.tap}}: no operation has id 'plate.tap'" in capsys.readouterr().err
    )

    code, _ = _render_ids(tmp_path, title="{{setup.plate.tap}}", cites=cites)
    assert code == 2
    assert "{{setup.plate.tap}}: no setup has id 'plate.tap'" in capsys.readouterr().err

    code, _ = _render_ids(
        tmp_path, title="Drill", cites=cites.replace("plate/", "gone/")
    )
    assert code == 2
    assert "prechips: plans.plate: " in capsys.readouterr().err


def test_direct_loaded_plan_resolves_local_svg_ids_and_escapes_data_attrs(tmp_path):
    from prechips.profiles import HOBBY, PRO
    from prechips.traveler import LoadedPlan, render_traveler

    (tmp_path / "op.svg").write_text(
        _ID_SVG.format(title="{{setup.cut}}, {{op.drill}}: drill"), encoding="utf-8"
    )
    data = {
        "title": "Direct",
        "part": "DEMO",
        "revision": "A",
        "material": "Al",
        "stock": "Bar",
        "tools": [],
        "setups": [
            {
                "id": "cut",
                "title": "Cut",
                "machine": "Mill",
                "diagram": {"file": "op.svg", "alt": "Setup 1, Op 10: drill."},
                "operations": [
                    {
                        "id": "drill",
                        "instruction": "Drill.",
                        "diagram": {"file": "op.svg", "alt": "Setup 1, Op 10: drill."},
                    }
                ],
            }
        ],
    }
    loaded = LoadedPlan(data, tmp_path / "plan.toml", None, {}, None, {})
    check(loaded)
    html_out = render_traveler(loaded, profile=HOBBY)
    svgs = re.findall(r"base64,([A-Za-z0-9+/=]+)", html_out)
    assert len(svgs) == 2
    for svg in svgs:
        assert ">Setup 1, Op 10: drill<" in base64.b64decode(svg).decode("utf-8")

    data["setups"][0]["id"] = 's"1<x'
    data["setups"][0]["operations"][0]["id"] = 'a"b<c'
    escaped = render_traveler(loaded, profile=PRO)
    assert '<section data-setup="s&quot;1&lt;x">' in escaped
    assert 'data-op="a&quot;b&lt;c"' in escaped

    # Direct LoadedPlan with an empty operations setup before an invalid setup/op
    # id preserves original 1-based setup numbering and emits no spurious SVG errors.
    data["setups"][0]["id"] = "cut"
    data["setups"][0]["operations"][0]["id"] = "drill"
    data["setups"].insert(0, {"title": "Empty", "machine": "Bench", "operations": []})
    data["setups"][1]["diagram"]["alt"] = "Setup 2, Op 10: drill."
    data["setups"][1]["operations"][0]["diagram"]["alt"] = "Setup 2, Op 10: drill."
    check(loaded)

    data["setups"][1]["operations"][0]["id"] = "BAD_ID"
    with pytest.raises(CheckError) as exc_info:
        check(loaded)
    assert "setups[2].operations[1].id: expected a kebab-case id" in str(exc_info.value)
    assert "no operation has id" not in str(exc_info.value)

    data["setups"][1]["operations"][0]["id"] = "drill"
    data["setups"][1]["id"] = "BAD_SETUP"
    with pytest.raises(CheckError) as exc_info:
        check(loaded)
    assert "setups[2].id: expected a kebab-case id" in str(exc_info.value)
    assert "no setup has id" not in str(exc_info.value)


def test_cited_refs_resolve_cleanly_in_tool_labels_and_availability(tmp_path):
    from prechips.traveler import PlanError, load_plan

    (tmp_path / "plate").mkdir()
    (tmp_path / "plate" / "plan.toml").write_text(
        "[[setups]]\n"
        "[[setups.operations]]\n"
        "[[setups]]\n"
        "[[setups.operations]]\n"
        "[[setups]]\n"
        'id = "tap-setup"\n'
        "[[setups.operations]]\n"
        "[[setups.operations]]\n"
        'id = "tap-drill"\n',
        encoding="utf-8",
    )
    # Duplicate short labels that cite the same external setup/op must still collide.
    dup_plan = tmp_path / "dup.toml"
    dup_plan.write_text(
        'title = "Dup"\npart = "DEMO"\nrevision = "A"\nmaterial = "Al"\nstock = "Bar"\n'
        '[plans]\nplate = "plate/plan.toml"\n'
        '[[tools]]\nid = "a"\nshort = "Guide ({{setup.plate.tap-setup}}, {{op.plate.tap-drill}})"\ndescription = "Guide A"\n'
        '[[tools]]\nid = "b"\nshort = "Guide ({{setup.plate.tap-setup}}, {{op.plate.tap-drill}})"\ndescription = "Guide B"\n'
        '[[setups]]\ntitle = "S"\nmachine = "Mill"\n'
        '[[setups.operations]]\ntool = "a"\ninstruction = "Use a."\n'
        '[[setups.operations]]\ntool = "b"\ninstruction = "Use b."\n',
        encoding="utf-8",
    )
    with pytest.raises(PlanError, match="short"):
        load_plan(dup_plan)

    # Inventory-backed plan: derived "This job" note insertion, derived
    # availability rows containing cited Setup 3 / Op 40 (beyond local Setup 1 /
    # Op 10), authored notes citing them, and mixed {{process.*}} + cited refs
    # all pass op_refs.
    (tmp_path / "inv").mkdir()
    (tmp_path / "inv" / "tools.toml").write_text(
        '[tools.guide]\nname = "Guide"\nstatus = "to_order"\n',
        encoding="utf-8",
    )
    (tmp_path / "shop.toml").write_text(
        '[sheet]\ninventory = "inv"\n'
        '[tools.guide]\nname = "Guide"\ndescription = "Shop guide"\n',
        encoding="utf-8",
    )
    inv_plan = tmp_path / "inv_plan.toml"
    inv_plan.write_text(
        'title = "Inv"\npart = "DEMO"\nrevision = "A"\nmaterial = "Al"\nstock = "Bar"\n'
        'shop = "shop.toml"\n'
        '[plans]\nplate = "plate/plan.toml"\n'
        "[parameters]\ndepth_mm = 6.35\n"
        '[[notes]]\ntitle = "Authored"\nitems = ["Matches plate {{setup.plate.tap-setup}} / {{op.plate.tap-drill}}."]\n'
        '[[tools]]\nid = "g"\nref = "guide"\nname = "Guide ({{setup.plate.tap-setup}}, {{op.plate.tap-drill}})"\n'
        '[[setups]]\nid = "main"\ntitle = "S"\nmachine = "Mill"\n'
        '[[setups.operations]]\nid = "cut"\ntool = "g"\n'
        'instruction = "Cut {{process.depth_mm:in.3f}} in per plate {{setup.plate.tap-setup}} / {{op.plate.tap-drill}} and {{setup.main}} / {{op.cut}}."\n',
        encoding="utf-8",
    )
    loaded = load_plan(inv_plan)
    items = loaded.data["availability"]["items"]
    assert any(item.label == "Guide (Setup 3, Op 40)" for item in items)
    assert loaded.data["notes"][0]["title"] == "This job"
    assert any(
        "Guide (Setup 3, Op 40)" in row[1] for row in loaded.data["notes"][0]["rows"]
    )
    check(loaded)
