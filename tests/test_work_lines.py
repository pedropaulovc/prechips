"""Unit and CLI tests for the ``work_lines`` printed line-limit check."""

from pathlib import Path

import pytest

from prechips import checks
from prechips.checks import CheckError
from prechips.cli import main
from prechips.profiles import HOBBY, PRO, Profile
from prechips.traveler import LoadedPlan
from prechips.work_lines import (
    WorkSlot,
    _wrap_paragraph,
    _wrap_wide,
    check,
    count_operation,
    measure,
)


def _plan(operations: list[dict], *, limits: dict | None = None) -> LoadedPlan:
    shop = {"limits": limits} if limits is not None else {}
    data = {
        "title": "Line test",
        "part": "DEMO",
        "revision": "A",
        "material": "Al",
        "stock": "Bar",
        "tools": [{"id": "em", "description": "1/2 in end mill"}],
        "setups": [{"title": "Face", "operations": operations}],
    }
    return LoadedPlan(data, Path("plan.toml"), None, {}, None, shop)


def test_without_configured_limits_work_lines_passes_silently():
    long_text = " ".join(["Mill the pocket carefully along each pass."] * 25)
    loaded = _plan([{"tool": "em", "instruction": long_text, "inspection": long_text}])
    check(loaded, PRO)
    check(loaded, HOBBY)


def test_count_operation_handles_plain_steps_lists_span_and_detailed():
    short = count_operation({"tool": "em", "instruction": "Face top to Z0."})
    assert short.work == 1
    assert short.check == 0

    stepped = count_operation(
        {
            "tool": "em",
            "steps": [
                {"kind": "action", "text": "Load `T1`."},
                {"kind": "check", "text": "Verify Z0."},
                {"kind": "stop", "text": "Stop if sawn patch remains."},
            ],
            "inspection": "Thickness .500±.005, micrometers.",
        }
    )
    assert stepped.work == 3
    assert stepped.check == 1

    # Detailed profile picks instruction_detailed over compact instruction.
    dual = {
        "tool": "em",
        "instruction": "Face top.",
        "instruction_detailed": "1. Touch off Z0.\n2. Take first pass.\n3. Take finish pass.\n4. Measure thickness.",
    }
    assert count_operation(dual, slot=WorkSlot.COMPACT).work == 1
    assert count_operation(dual, slot=WorkSlot.DETAILED).work == 4

    # An operation with no tool and no rpm spans wider (colspan="2"), so the same
    # paragraph takes fewer lines than beside a Tool / settings cell.
    paragraph = "Measure the finished length at both ends and record the reading on the traveler before unclamping."
    narrow = count_operation({"tool": "em", "instruction": paragraph})
    wide = count_operation({"instruction": paragraph})
    assert narrow.work >= wide.work


def test_shop_limits_enforce_max_work_and_check_lines():
    loaded = _plan(
        [
            {
                "tool": "em",
                "steps": [
                    {"kind": "action", "text": "Step one."},
                    {"kind": "action", "text": "Step two."},
                    {"kind": "check", "text": "Step three."},
                    {"kind": "stop", "text": "Step four."},
                ],
                "inspection": "Line one.\nLine two.\nLine three.",
            }
        ],
        limits={"max_work_lines": 3, "max_check_lines": 2},
    )
    with pytest.raises(
        CheckError,
        match=r"Work cell is 4 printed lines \(limit 3\).*Check paragraph is 3 printed lines \(limit 2\)",
    ):
        check(loaded, PRO)

    loaded.shop_data["limits"] = {"max_work_lines": 4, "max_check_lines": 3}
    check(loaded, PRO)


def test_profile_limits_override_shop_limits():
    loaded = _plan(
        [
            {
                "tool": "em",
                "instruction": "Line 1.\nLine 2.\nLine 3.",
                "inspection": "Check 1.\nCheck 2.",
            }
        ],
        limits={"max_work_lines": 2, "max_check_lines": 1},
    )
    relaxed = Profile(
        "relaxed",
        frozenset(),
        frozenset({"work_lines"}),
        max_work_lines=4,
        max_check_lines=2,
    )
    check(loaded, relaxed)
    strict = Profile("strict", frozenset(), frozenset({"work_lines"}), max_work_lines=2)
    with pytest.raises(CheckError, match=r"Work cell is 3 printed lines \(limit 2\)"):
        check(loaded, strict)


def test_measure_returns_op_numbers_in_route_order():
    loaded = _plan(
        [
            {"tool": "em", "instruction": "First."},
            {"tool": "em", "instruction": "Second.\nTwo lines.", "inspection": "Mic."},
        ]
    )
    rows = measure(loaded)
    assert [(r.op, r.work, r.check) for r in rows] == [(10, 1, 0), (20, 2, 1)]


@pytest.mark.parametrize("bad", [0, -1, 2.5, True, "6"])
def test_invalid_shop_work_line_limit_refuses(bad):
    loaded = _plan(
        [{"tool": "em", "instruction": "Face."}], limits={"max_work_lines": bad}
    )
    with pytest.raises(
        CheckError, match="shop.limits.max_work_lines: expected a positive integer"
    ):
        check(loaded, PRO)


def test_cli_enforces_work_lines_from_shop_and_profile_and_allows_disable(
    tmp_path, capsys
):
    (tmp_path / "shop.toml").write_text(
        "[limits]\nmax_work_lines = 2\nmax_check_lines = 1\n", encoding="utf-8"
    )
    profile = tmp_path / "lines.toml"
    profile.write_text(
        'name = "Lines"\nfeatures = ["detailed_instructions"]\nenforce = ["work_lines"]\n',
        encoding="utf-8",
    )
    plan = tmp_path / "plan.toml"
    plan.write_text(
        'shop = "shop.toml"\ntitle = "Compact"\npart = "DEMO"\nrevision = "A"\n'
        'material = "Al"\nstock = "Bar"\n'
        '[[tools]]\nid = "em"\ndescription = "End mill"\n'
        '[[setups]]\ntitle = "Face"\nmachine = "Mill"\n'
        '[[setups.operations]]\ntool = "em"\n'
        'instruction = "Compact."\n'
        'instruction_detailed = "One.\\nTwo.\\nThree."\n',
        encoding="utf-8",
    )
    out = tmp_path / "traveler.html"
    assert (
        main(["traveler", str(plan), "--profile", str(profile), "--out", str(out)]) == 2
    )
    err = capsys.readouterr().err
    assert "work_lines:" in err
    assert "Work cell is 3 printed lines (limit 2)" in err
    assert "--disable-check work_lines" in err
    assert not out.exists()

    # Profile without detailed_instructions checks compact instruction (1 line) -> passes.
    compact = tmp_path / "compact.toml"
    compact.write_text(
        'name = "Compact"\nfeatures = []\nenforce = ["work_lines"]\n',
        encoding="utf-8",
    )
    assert (
        main(["traveler", str(plan), "--profile", str(compact), "--out", str(out)]) == 0
    )
    assert out.exists()
    out.unlink()

    # Custom profile cap can enforce without a shop file, and --disable-check opts out.
    capped = tmp_path / "capped.toml"
    capped.write_text(
        'name = "Capped"\nfeatures = ["detailed_instructions"]\n'
        'enforce = ["work_lines"]\nmax_work_lines = 2\n',
        encoding="utf-8",
    )
    plan.write_text(
        plan.read_text(encoding="utf-8").replace('shop = "shop.toml"\n', ""),
        encoding="utf-8",
    )
    assert (
        main(["traveler", str(plan), "--profile", str(capped), "--out", str(out)]) == 2
    )
    assert not out.exists()
    assert (
        main(
            [
                "traveler",
                str(plan),
                "--profile",
                str(capped),
                "--disable-check",
                "work_lines",
                "--out",
                str(out),
            ]
        )
        == 0
    )
    assert out.exists()


def test_checks_run_wraps_work_lines_with_opt_out():
    loaded = _plan(
        [{"tool": "em", "instruction": "1.\n2.\n3."}], limits={"max_work_lines": 2}
    )
    with pytest.raises(CheckError, match="--disable-check work_lines"):
        checks.run("work_lines", loaded, profile=PRO)


def test_turning_step_and_floated_feed_contribute_to_work_lines():
    without_step = count_operation({"tool": "em", "instruction": "Turn spigot."})
    with_step = count_operation(
        {
            "tool": "em",
            "instruction": "Turn spigot.",
            "turning_step": {"length_mm": 6.35, "load_diameter_mm": 6.35},
        }
    )
    assert with_step.work > without_step.work

    # A floated feed on a no-tool op narrows line 1 and must actually force an
    # earlier wrap across subsequent words (not discard first_line_px after word 1).
    assert _wrap_paragraph("alpha beta gamma delta epsilon", 200.0) == 1
    assert (
        _wrap_paragraph("alpha beta gamma delta epsilon", 200.0, first_line_px=80.0)
        == 2
    )
    text = (
        "Touch off X0 and Y0 on the fixed jaw, then verify the indicator reads zero "
        "across the full length of the jaw."
    )
    plain = count_operation({"instruction": text})
    floated = count_operation(
        {
            "instruction": text,
            "feed": "Handwheel, slow",
            "fluid": "Cutting oil",
        }
    )
    assert plain.work == 1
    assert floated.work == 2
    assert floated.work > plain.work


def test_code_padding_punctuation_attachment_wide_tokens_and_blank_lines():
    # 1. Multi-word code span adds padding once for the span, not once per word.
    cmd = "`G10 L20 P1 X0 Y0 Z0 A0 B0`"
    assert _wrap_paragraph(cmd, 240.0) == 1

    # 2. Adjacent punctuation stays attached to inline markup and never orphans.
    # Measure width just wide enough for "aaaa **X0**," vs forcing "**X0**," onto line 2;
    # neither should ever split into 3 lines with "," orphaned.
    for width in (60.0, 75.0, 90.0, 120.0):
        assert _wrap_paragraph("aaa **X0**,", width) <= 2
        assert _wrap_paragraph("aaa `G54`.", width) <= 2

    # 3. Wide unbreakable token overflow: exact multiples and narrower first_line_px.
    assert _wrap_wide(100.0, 100.0, 100.0) == (0, 100.0)
    assert _wrap_wide(200.0, 100.0, 100.0) == (1, 100.0)
    assert _wrap_wide(201.0, 100.0, 100.0) == (2, 1.0)
    # first_line_px=50, full_width=100, token=150 -> fits in 2 lines (50 + 100), not 4.
    assert _wrap_wide(150.0, 50.0, 100.0) == (1, 100.0)
    assert _wrap_wide(160.0, 50.0, 100.0) == (2, 10.0)

    # 4. Blank lines in pre-wrap instructions, lists, steps, and inspections count.
    blank_instr = count_operation(
        {"tool": "em", "instruction": "Para 1.\n\nPara 2.", "inspection": "A.\n\nB."}
    )
    assert blank_instr.work == 3
    assert blank_instr.check == 3

    # A single trailing newline does not add an extra visual line.
    trailing_nl = count_operation({"tool": "em", "instruction": "One line.\n"})
    assert trailing_nl.work == 1

    # Blank line between list items counts as a gap; leading/trailing blanks do not.
    gap_list = count_operation({"tool": "em", "instruction": "\n* First\n\n* Second\n"})
    assert gap_list.work == 3

    # Blank line inside a step counts.
    blank_step = count_operation(
        {"tool": "em", "steps": [{"kind": "action", "text": "Part 1.\n\nPart 2."}]}
    )
    assert blank_step.work == 3
