from pathlib import Path

import pytest

from prechips.checks import CheckError
from prechips.cli import main
from prechips.sizing import check
from prechips.traveler import LoadedPlan

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _plan(sizing, *, drill=4.9784, tap_drill=3.4544, tool="drill"):
    operation = {"instruction": "Drill."}
    if tool:
        operation["tool"] = tool
    if sizing is not None:
        operation["sizing"] = sizing
    data = {
        "tools": [
            {"id": "drill", "description": "Drill", "diameter_mm": drill},
            {"id": "tap", "description": "Tap", "tap_drill_mm": tap_drill},
            {"id": "bare", "description": "Unsized"},
        ],
        "setups": [
            {"title": "Holes", "operations": [{"instruction": "Set."}, operation]}
        ],
    }
    return LoadedPlan(data, Path("plan.toml"), None, {}, None, {})


BAND = {"kind": "band", "band_mm": [4.9784, 5.08]}
TAP = {"kind": "tap_drill", "tap": "tap"}


@pytest.mark.parametrize("drill", [4.9784, 5.0, 5.08])
def test_band_is_inclusive(drill):
    check(_plan(BAND, drill=drill))


@pytest.mark.parametrize("drill", [4.9783, 5.0801])
def test_outside_band_refuses_with_location(drill):
    with pytest.raises(CheckError) as error:
        check(_plan(BAND, drill=drill))
    assert str(error.value) == (
        f"setup 1 (Holes), Op 20, sizing: tool 'drill' diameter {drill:.6g} mm "
        "is outside band 4.9784–5.08 mm"
    )


@pytest.mark.parametrize("drill", [3.4544, 3.4544 + 0.9e-6, 3.4544 - 0.9e-6])
def test_tap_drill_matches_within_tolerance(drill):
    check(_plan(TAP, drill=drill))


@pytest.mark.parametrize("drill", [3.454, 3.4544 + 2e-6])
def test_tap_drill_mismatch_refuses(drill):
    with pytest.raises(CheckError, match="does not match tap 'tap' tap drill 3.4544"):
        check(_plan(TAP, drill=drill))


REF = {"kind": "ref", "ref_mm": 3.2004, "depth_mm": 9.0}


def test_a_ref_hole_takes_the_tool_of_its_printed_size():
    # A .1260 reamer for a hole printed Ø.1260 REAM with no band; its flutes
    # reach the depth or the shank would enter the hole.
    plan = _plan(REF, drill=0.126 * 25.4)
    plan.data["tools"][0]["flute_length_mm"] = 12.0
    check(plan)
    plan.data["tools"][0]["flute_length_mm"] = 8.0
    with pytest.raises(CheckError, match="flute"):
        check(plan)


def test_a_ref_hole_refuses_a_tool_of_another_size():
    # The .1255 reamer is not the .1260 the drawing prints.
    with pytest.raises(CheckError) as error:
        check(_plan(REF, drill=0.1255 * 25.4))
    assert str(error.value) == (
        "setup 1 (Holes), Op 20, sizing: tool 'drill' diameter 3.1877 mm is not "
        "the 3.2004 mm the drawing prints"
    )


@pytest.mark.parametrize(
    ("sizing", "options", "message"),
    [
        (None, {}, "tool 'drill' requires sizing"),
        ("other", {"tool": None}, "sizing declared without a tool"),
        ("band", {}, 'sizing must be "other" or a table'),
        ({"kind": "nearest"}, {}, "sizing.kind: expected band, ref or tap_drill"),
        (BAND, {"tool": "bare"}, "tool 'bare' diameter_mm is not declared"),
        ({"kind": "band", "band_mm": [5.1, 5.0]}, {}, "reversed band"),
        ({"kind": "band", "band_mm": "5.0"}, {}, "expected [low, high]"),
        ({"kind": "tap_drill", "tap": "missing"}, {}, "unknown tool 'missing'"),
        ({"kind": "tap_drill", "tap": "bare"}, {}, "'bare' tap_drill_mm is not"),
        (BAND, {"drill": "4.98"}, "tool 'drill' diameter_mm: expected a positive"),
    ],
)
def test_coverage_and_shape_refusals(sizing, options, message):
    with pytest.raises(CheckError) as error:
        check(_plan(sizing, **options))
    assert message in str(error.value)


def _base_bar(tmp_path, old, new):
    """The real base bar with one shop line replaced."""
    shop = (EXAMPLES / "shop.toml").read_text(encoding="utf-8")
    assert old in shop
    (tmp_path / "shop.toml").write_text(shop.replace(old, new), encoding="utf-8")
    plan = (EXAMPLES / "demo-base-bar.toml").read_text(encoding="utf-8")
    plan = plan.replace('"cad/', f'"{(EXAMPLES / "cad").as_posix()}/')
    path = tmp_path / "base-bar.toml"
    path.write_text(plan, encoding="utf-8")
    profile = tmp_path / "profile.toml"
    profile.write_text(
        'name = "sizing"\nfeatures = []\nenforce = ["tool_sizing"]\n', encoding="utf-8"
    )
    out = tmp_path / "out.html"
    return main(["traveler", str(path), "--out", str(out), "--profile", str(profile)])


def test_cli_base_bar_passes(tmp_path):
    assert _base_bar(tmp_path, "", "") == 0
    assert (tmp_path / "out.html").exists()


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (
            # The v47 #9 bracket drill no longer fits the v48 #12 band.
            "diameter_mm = 4.8006",
            "diameter_mm = 4.9784",
            (
                "tool_sizing: setup 4 (Drill / tap / counterbore), Op 110, "
                "sizing: tool 'bracket-drill' diameter 4.9784 mm is outside band "
                "4.8006–4.9022 mm"
            ),
        ),
        (
            "diameter_mm = 3.4544",
            "diameter_mm = 3.5814",
            (
                "tool_sizing: setup 4 (Drill / tap / counterbore), Op 90, "
                "sizing: tool 'rail-drill' diameter 3.5814 mm does not match tap "
                "'tap' tap drill 3.4544 mm"
            ),
        ),
        (
            # The slot path offsets assume the 12.7 mm cutter; a 12.0 mm one
            # would cut 12.0 + 2e = .502 in, under the .52 minimum.
            "diameter_mm = 12.7",
            "diameter_mm = 12.0",
            (
                "tool_sizing: setup 3 (Face, square ends, mill slots in vise), Op 60, "
                "sizing: tool 'em-half' diameter 12 mm is outside band "
                "12.446–12.954 mm"
            ),
        ),
    ],
)
def test_cli_base_bar_refuses_wrong_drill(tmp_path, capsys, old, new, message):
    assert _base_bar(tmp_path, old, new) == 2
    assert message in capsys.readouterr().err
    assert not (tmp_path / "out.html").exists()


def test_band_depth_checks_tool_flute_length():
    def with_flutes(depth_mm, flute_length_mm=None):
        loaded = _plan(
            {"kind": "band", "band_mm": [4.9784, 5.08], "depth_mm": depth_mm},
            drill=5.0,
        )
        if flute_length_mm is not None:
            loaded.data["tools"][0]["flute_length_mm"] = flute_length_mm
        return loaded

    check(with_flutes(10.0, 12.7))
    check(with_flutes(12.7, 12.7))
    check(with_flutes(0.1 * 25.4 + 0.2 * 25.4, 7.62))
    with pytest.raises(
        CheckError, match="tool 'drill' flutes 12.7 mm are shorter than the 15 mm cut"
    ):
        check(with_flutes(15.0, 12.7))
    with pytest.raises(
        CheckError, match="tool 'drill' flute_length_mm is not declared"
    ):
        check(with_flutes(10.0, None))


def test_band_depth_reduced_shank_reach():
    reamer_band = {"kind": "band", "band_mm": [11.1252, 11.1506]}

    def reamer_plan(sizing, *, drilling=None, **tool_fields):
        loaded = _plan(sizing, drill=11.1379)
        loaded.data["tools"][0].update(tool_fields)
        if drilling is not None:
            loaded.data["setups"][0]["operations"][1]["drilling"] = drilling
        return loaded

    reduced = {
        "flute_length_mm": 44.45,
        "shank_diameter_mm": 9.4742,
        "reach_mm": 152.4,
    }
    # Reduced-shank chucking reamer reaches deeper than its flutes up to reach_mm.
    check(reamer_plan(reamer_band | {"depth_mm": 72.0344}, drilling="none", **reduced))
    check(reamer_plan(reamer_band | {"depth_mm": 152.4}, **reduced))
    # Exact ULP slack on depth_mm <= reach_mm and reach_mm >= flute_length_mm.
    check(
        reamer_plan(
            {
                "kind": "band",
                "band_mm": [9.5, 9.6],
                "depth_mm": 0.1 * 25.4 + 0.2 * 25.4,
            },
            diameter_mm=9.525,
            flute_length_mm=0.1 * 25.4 + 0.2 * 25.4,
            shank_diameter_mm=7.9375,
            reach_mm=7.62,
        )
    )

    # Exceeding reach_mm refuses with a clear reach-vs-cut message.
    with pytest.raises(
        CheckError,
        match=(
            r"setup 1 \(Holes\), Op 20, sizing: "
            r"tool 'drill' reach 152.4 mm is shorter than the 160 mm cut"
        ),
    ):
        check(reamer_plan(reamer_band | {"depth_mm": 160.0}, **reduced))

    # A reduced-shank twist drill (drilling = "twist_drill") NEVER uses reach_mm,
    # even when tool_sizing runs alone without drill_pecking.
    sd_drill = {
        "diameter_mm": 19.05,
        "flute_length_mm": 76.2,
        "shank_diameter_mm": 12.7,
        "reach_mm": 127.0,
    }
    drill_band = {"kind": "band", "band_mm": [19.0, 19.1]}
    check(
        reamer_plan(drill_band | {"depth_mm": 76.2}, drilling="twist_drill", **sd_drill)
    )
    with pytest.raises(
        CheckError,
        match="tool 'drill' flutes 76.2 mm are shorter than the 90 mm cut",
    ):
        check(
            reamer_plan(
                drill_band | {"depth_mm": 90.0}, drilling="twist_drill", **sd_drill
            )
        )

    # shank_diameter_mm alone (without reach_mm) still enforces flute_length_mm,
    # and may be >= diameter_mm (e.g. small cutter on a larger shank).
    check(
        reamer_plan(
            reamer_band | {"depth_mm": 40.0},
            flute_length_mm=44.45,
            shank_diameter_mm=12.7,
        )
    )
    with pytest.raises(
        CheckError,
        match="tool 'drill' flutes 44.45 mm are shorter than the 72.0344 mm cut",
    ):
        check(
            reamer_plan(
                reamer_band | {"depth_mm": 72.0344},
                flute_length_mm=44.45,
                shank_diameter_mm=9.4742,
            )
        )
    with pytest.raises(
        CheckError, match="tool 'drill' flute_length_mm is not declared"
    ):
        check(
            reamer_plan(
                reamer_band | {"depth_mm": 40.0},
                shank_diameter_mm=9.4742,
            )
        )


@pytest.mark.parametrize(
    ("tool_override", "message"),
    [
        (
            {"flute_length_mm": 44.45, "reach_mm": 152.4},
            r"tool 'drill'\.reach_mm: requires shank_diameter_mm smaller than diameter_mm",
        ),
        (
            {
                "diameter_mm": None,
                "flute_length_mm": 44.45,
                "shank_diameter_mm": 9.4742,
                "reach_mm": 152.4,
            },
            r"tool 'drill'\.reach_mm: requires diameter_mm to verify shank_diameter_mm",
        ),
        (
            {
                "diameter_mm": 11.1379,
                "flute_length_mm": 44.45,
                "shank_diameter_mm": 11.1379,
                "reach_mm": 152.4,
            },
            (
                r"tool 'drill'\.reach_mm: shank_diameter_mm 11\.1379 mm must be smaller "
                r"than diameter_mm 11\.1379 mm"
            ),
        ),
        (
            {
                "diameter_mm": 11.1379,
                "flute_length_mm": 44.45,
                "shank_diameter_mm": 12.7,
                "reach_mm": 152.4,
            },
            (
                r"tool 'drill'\.reach_mm: shank_diameter_mm 12\.7 mm must be smaller "
                r"than diameter_mm 11\.1379 mm"
            ),
        ),
        (
            {
                "diameter_mm": 0.1 * 25.4 + 0.2 * 25.4,
                "flute_length_mm": 25.4,
                "shank_diameter_mm": 7.62,
                "reach_mm": 50.0,
            },
            (
                r"tool 'drill'\.reach_mm: shank_diameter_mm 7\.62 mm must be smaller "
                r"than diameter_mm 7\.62 mm"
            ),
        ),
        (
            {
                "diameter_mm": 11.1379,
                "shank_diameter_mm": 9.4742,
                "reach_mm": 152.4,
            },
            r"tool 'drill'\.reach_mm: requires flute_length_mm to bound cutting length",
        ),
        (
            {
                "diameter_mm": 11.1379,
                "flute_length_mm": 44.45,
                "shank_diameter_mm": 9.4742,
                "reach_mm": 40.0,
            },
            r"tool 'drill'\.reach_mm: 40 mm is shorter than flute_length_mm 44\.45 mm",
        ),
    ],
)
def test_reduced_shank_invariants_refuse_even_without_depth_mm(tool_override, message):
    loaded = _plan("other", drill=11.1379)
    tool = loaded.data["tools"][0]
    for key, value in tool_override.items():
        if value is None:
            tool.pop(key, None)
        else:
            tool[key] = value
    with pytest.raises(CheckError, match=message):
        check(loaded)


@pytest.mark.parametrize("field", ["shank_diameter_mm", "reach_mm"])
@pytest.mark.parametrize(
    "bad", [0, -5.0, float("nan"), float("inf"), True, False, "10", 10**400]
)
def test_invalid_shank_or_reach_refuses_in_sizing(field, bad):
    loaded = _plan("other", drill=11.1379)
    loaded.data["tools"][0].update(
        flute_length_mm=44.45, shank_diameter_mm=9.4742, reach_mm=152.4
    )
    loaded.data["tools"][0][field] = bad
    with pytest.raises(
        CheckError, match=rf"tool 'drill'\.{field}: expected a positive number in mm"
    ):
        check(loaded)


def test_cli_reduced_shank_reach_from_shop_and_plan_override(tmp_path, capsys):
    (tmp_path / "shop.toml").write_text(
        "[tools.reamer-4385]\n"
        'description = "7/16-over HSS straight-shank chucking reamer"\n'
        "diameter_mm = 11.1379\n"
        "flute_length_mm = 44.45\n"
        "shank_diameter_mm = 9.4742\n"
        "reach_mm = 152.4\n",
        encoding="utf-8",
    )
    profile = tmp_path / "profile.toml"
    profile.write_text(
        'name = "sizing"\nfeatures = []\nenforce = ["tool_sizing"]\n', encoding="utf-8"
    )
    template = (
        'title = "Ream bore"\npart = "DEMO"\nrevision = "v1"\n'
        'material = "1018"\nstock = "Bar"\nshop = "shop.toml"\n'
        "{params}"
        "[[tools]]\n{tool_body}\n"
        '[[setups]]\ntitle = "Ream"\nmachine = "Lathe"\n'
        '[[setups.operations]]\ntool = "reamer"\n'
        "{drilling_line}"
        'instruction = "Ream bore (shank {{{{shop.tools.reamer-4385.shank_diameter_mm:in.4f}}}} in, '
        'reach {{{{shop.tools.reamer-4385.reach_mm:in.2f}}}} in)."\n'
        'sizing = {{ kind = "band", band_mm = [11.1252, 11.1506], depth_mm = {depth} }}\n'
    )
    plan = tmp_path / "plan.toml"
    out = tmp_path / "out.html"
    command = ["traveler", str(plan), "--profile", str(profile), "--out", str(out)]

    # Shop-inherited shank_diameter_mm & reach_mm pass a bore deeper than flutes.
    plan.write_text(
        template.format(
            params="",
            tool_body='id = "reamer"\nref = "reamer-4385"\n',
            drilling_line='drilling = "none"\n',
            depth=72.0344,
        ),
        encoding="utf-8",
    )
    assert main(command) == 0
    html = out.read_text(encoding="utf-8")
    assert "shank 0.3730 in, reach 6.00 in" in html

    # Shop-inherited reach_mm refuses a bore deeper than reach_mm.
    out.unlink()
    plan.write_text(
        template.format(
            params="",
            tool_body='id = "reamer"\nref = "reamer-4385"\n',
            drilling_line='drilling = "none"\n',
            depth=160.0,
        ),
        encoding="utf-8",
    )
    assert main(command) == 2
    assert (
        "tool 'reamer' reach 152.4 mm is shorter than the 160 mm cut"
        in capsys.readouterr().err
    )
    assert not out.exists()

    # Plan-level reach_mm override via whole-field {{process.*}} binding wins over shop.
    plan.write_text(
        template.format(
            params="[parameters]\nreamer_choked_reach_mm = 70.0\n",
            tool_body=(
                'id = "reamer"\nref = "reamer-4385"\n'
                'reach_mm = "{{process.reamer_choked_reach_mm}}"\n'
            ),
            drilling_line='drilling = "none"\n',
            depth=72.0344,
        ),
        encoding="utf-8",
    )
    assert main(command) == 2
    assert (
        "tool 'reamer' reach 70 mm is shorter than the 72.0344 mm cut"
        in capsys.readouterr().err
    )
    assert not out.exists()

    # Plan-level override with enough reach (and bound shank_diameter_mm) passes cleanly.
    plan.write_text(
        template.format(
            params=(
                "[parameters]\n"
                "reamer_shank_mm = 9.4742\n"
                "reamer_choked_reach_mm = 80.0\n"
            ),
            tool_body=(
                'id = "reamer"\nref = "reamer-4385"\n'
                'shank_diameter_mm = "{{process.reamer_shank_mm}}"\n'
                'reach_mm = "{{process.reamer_choked_reach_mm}}"\n'
            ),
            drilling_line='drilling = "none"\n',
            depth=72.0344,
        ),
        encoding="utf-8",
    )
    assert main(command) == 0
    assert out.exists()

    # Twist drill (drilling = "twist_drill") refuses > flute_length_mm in tool_sizing alone.
    out.unlink()
    plan.write_text(
        template.format(
            params="",
            tool_body='id = "reamer"\nref = "reamer-4385"\n',
            drilling_line='drilling = "twist_drill"\n',
            depth=72.0344,
        ),
        encoding="utf-8",
    )
    assert main(command) == 2
    assert (
        "tool 'reamer' flutes 44.45 mm are shorter than the 72.0344 mm cut"
        in capsys.readouterr().err
    )
    assert not out.exists()
