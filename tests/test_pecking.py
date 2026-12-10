"""drill_pecking: the issue #403 control holes, band edges and check refusals."""

from pathlib import Path

import pytest

from prechips.checks import CheckError
from prechips.cli import main
from prechips.pecking import check, required_strategy
from prechips.traveler import LoadedPlan
from prechips.turning import load_config

CONFIG = load_config(None)
BANDS = CONFIG["pecking"]
DRILL_MM = 3.175  # 1/8 in


# (hole depth, drill Ø) in mm, from the oblique-jig drawings and drill sizes.
@pytest.mark.parametrize(
    ("depth", "diameter", "expected"),
    [
        (6.096, 3.2639, "none"),  # riser #30 through .24, L/D 1.9
        (12.7, 8.73125, "none"),  # feed lever 11/32 through .50, L/D 1.5
        (11.938, 3.4544, "chip_break"),  # base-bar rail #29 through .47, L/D 3.5
        (11.938, 4.8006, "none"),  # base-bar #12 through .47, L/D 2.5
        (11.938, 2.2606, "full"),  # carrier #43 through .47, L/D 5.3
        (24.384, 4.572, "full"),  # pivot/feed block #15 through .96, L/D 5.3
        (25.4, 3.4544, "full"),  # end bracket #29 through 1.000, L/D 7.4
    ],
)
def test_control_holes_match_the_issue_table(depth, diameter, expected):
    assert required_strategy(depth / diameter, BANDS) == expected


# Inch sizes at exactly 3, 5 and 10 diameters divide to just above the edge
# (9.525 / 3.175 == 3.0000000000000004); each stays in the lower band.
@pytest.mark.parametrize(
    ("depth", "diameter", "expected"),
    [
        (9.525, 3.175, "none"),  # 3/8 deep, 1/8 drill
        (19.05, 6.35, "none"),  # 3/4 deep, 1/4 drill
        (15.875, 3.175, "chip_break"),  # 5/8 deep, 1/8 drill
        (31.75, 3.175, "full"),  # 1-1/4 deep, 1/8 drill
    ],
)
def test_exact_inch_band_edges_stay_in_the_lower_band(depth, diameter, expected):
    assert required_strategy(depth / diameter, BANDS) == expected


def test_beyond_ten_diameters_refuses():
    with pytest.raises(CheckError):
        required_strategy(10.01, BANDS)


def _plan(**fields):
    """One drilling operation; a field set to None is left out."""
    operation = {
        "instruction": "Drill.",
        "tool": "drill",
        "drilling": "twist_drill",
        **fields,
    }
    operation = {key: value for key, value in operation.items() if value is not None}
    data = {
        "tools": [
            {"id": "drill", "description": "1/8 drill", "diameter_mm": DRILL_MM},
            {"id": "bare", "description": "No size"},
        ],
        "setups": [{"title": "Holes", "operations": [operation]}],
    }
    return LoadedPlan(data, Path("plan.toml"), None, {}, None, {})


def _peck(step=DRILL_MM, retract="chip_break"):
    return {"step_mm": step, "retract": retract}


@pytest.mark.parametrize(
    "fields",
    [
        {"hole_depth_mm": 9.525, "peck": "none"},
        {"hole_depth_mm": 12.7, "peck": _peck()},
        {"hole_depth_mm": 12.7, "peck": _peck(retract="full")},
        {"hole_depth_mm": 6.35, "peck": _peck(), "peck_reason": "stated"},
        {"drilling": "none"},  # spot, countersink, reamer, end mill
        {"tool": None, "drilling": None},  # inspection: no tool
    ],
)
def test_declared_pecking_passes(fields):
    check(_plan(**fields), CONFIG)


@pytest.mark.parametrize(
    "fields",
    [
        {},  # a twist-drilled hole without peck
        {"drilling": None, "hole_depth_mm": 6.35, "peck": "none"},
        {"drilling": "twist"},
        {"drilling": "none", "peck": "none"},
        {"tool": None},  # drilling declared without a tool
        {"peck": "none"},  # no hole depth
        {"hole_depth_mm": 12.7, "peck": "none"},  # too light at L/D 4
        {"hole_depth_mm": 19.05, "peck": _peck()},  # chip-break at L/D 6
        {"hole_depth_mm": 12.7, "peck": _peck(step=3.2)},  # step over 1 × Ø
        {"hole_depth_mm": 6.35, "peck": _peck()},  # pecking at L/D 2, no reason
        {"hole_depth_mm": 6.35, "peck": "none", "peck_reason": "x"},
        {"hole_depth_mm": 12.7, "peck": _peck(), "peck_reason": "x"},
        {"hole_depth_mm": 10**400, "peck": "none"},  # unbounded TOML integer
        {"hole_depth_mm": 6.35, "peck": _peck(step=10**400), "peck_reason": "x"},
        {"hole_depth_mm": 6.35, "peck": "none", "tool": "bare"},
    ],
)
def test_check_refuses(fields):
    with pytest.raises(CheckError):
        check(_plan(**fields), CONFIG)


def test_a_bad_peck_value_is_named_before_the_missing_depth():
    with pytest.raises(CheckError, match=r"\.peck:"):
        check(_plan(peck="other", peck_reason="spot"), CONFIG)


def _plan_with_flutes(flute_length_mm=None, **fields):
    loaded = _plan(**fields)
    if flute_length_mm is not None:
        loaded.data["tools"][0]["flute_length_mm"] = flute_length_mm
    return loaded


@pytest.mark.parametrize(
    ("flute_length_mm", "fields"),
    [
        # Valid reach, shallow (no peck) and deep (pecked).
        (25.4, {"hole_depth_mm": 9.525, "peck": "none"}),
        (25.4, {"hole_depth_mm": 20.0, "peck": _peck(retract="full")}),
        # Exact boundary.
        (25.4, {"hole_depth_mm": 25.4, "peck": _peck(retract="full")}),
        # Inch arithmetic that overshoots by one ULP (7.620000000000001 vs 7.62).
        (7.62, {"hole_depth_mm": 0.1 * 25.4 + 0.2 * 25.4, "peck": "none"}),
        # Tool without flute_length_mm is not refused.
        (None, {"hole_depth_mm": 30.0, "peck": _peck(retract="full")}),
        # Non-twist-drill operation does not check flute reach here.
        (1.0, {"drilling": "none"}),
    ],
)
def test_flute_length_reach_passes(flute_length_mm, fields):
    check(_plan_with_flutes(flute_length_mm, **fields), CONFIG)


@pytest.mark.parametrize(
    ("flute_length_mm", "fields", "message"),
    [
        # Shallow hole (L/D <= 3, peck = "none") still checks flute reach.
        (
            6.0,
            {"hole_depth_mm": 6.35, "peck": "none"},
            "tool 'drill' flutes 6 mm are shorter than the 6.35 mm hole",
        ),
        # Pecked hole deeper than stub drill flutes.
        (
            23.622,
            {"hole_depth_mm": 25.4, "peck": _peck(retract="full")},
            "tool 'drill' flutes 23.622 mm are shorter than the 25.4 mm hole",
        ),
        # Invalid flute_length_mm values refuse cleanly.
        (
            0,
            {"hole_depth_mm": 6.35, "peck": "none"},
            "tool 'drill' flute_length_mm: expected a positive number in mm",
        ),
        (
            -5.0,
            {"hole_depth_mm": 6.35, "peck": "none"},
            "tool 'drill' flute_length_mm: expected a positive number in mm",
        ),
        (
            "12",
            {"hole_depth_mm": 6.35, "peck": "none"},
            "tool 'drill' flute_length_mm: expected a positive number in mm",
        ),
        (
            True,
            {"hole_depth_mm": 6.35, "peck": "none"},
            "tool 'drill' flute_length_mm: expected a positive number in mm",
        ),
        (
            10**400,
            {"hole_depth_mm": 6.35, "peck": "none"},
            "tool 'drill' flute_length_mm: expected a positive number in mm",
        ),
    ],
)
def test_flute_length_reach_refuses(flute_length_mm, fields, message):
    with pytest.raises(CheckError, match=message):
        check(_plan_with_flutes(flute_length_mm, **fields), CONFIG)


def test_missing_tool_record_refuses_cleanly():
    loaded = _plan(hole_depth_mm=6.35, peck="none")
    loaded.data["tools"] = []
    with pytest.raises(CheckError, match="the operation tool must declare diameter_mm"):
        check(loaded, CONFIG)


def test_cli_flute_length_from_shop_and_local_tool(tmp_path, capsys):
    (tmp_path / "shop.toml").write_text(
        "[tools.stub-drill]\n"
        'description = "#4 stub drill"\n'
        "diameter_mm = 5.3086\n"
        "flute_length_mm = 23.622\n",
        encoding="utf-8",
    )
    profile = tmp_path / "profile.toml"
    profile.write_text(
        'name = "pecking"\nfeatures = []\nenforce = ["drill_pecking"]\n',
        encoding="utf-8",
    )
    template = (
        'title = "Drill reach"\npart = "DEMO"\nrevision = "v1"\n'
        'material = "1018"\nstock = "Bar"\n{shop_line}'
        "[[tools]]\n{tool_body}\n"
        '[[setups]]\ntitle = "Holes"\nmachine = "Mill"\n'
        '[[setups.operations]]\ntool = "drill"\ndrilling = "twist_drill"\n'
        'instruction = "Drill."\nhole_depth_mm = {depth}\n'
        'peck = {{ step_mm = 5.0, retract = "chip_break" }}\n'
    )
    plan = tmp_path / "plan.toml"
    out = tmp_path / "out.html"

    # Shop tool record with flute_length_mm passes at exact boundary.
    plan.write_text(
        template.format(
            shop_line='shop = "shop.toml"\n',
            tool_body='id = "drill"\nref = "stub-drill"\n',
            depth=23.622,
        ),
        encoding="utf-8",
    )
    assert (
        main(["traveler", str(plan), "--profile", str(profile), "--out", str(out)]) == 0
    )
    assert out.exists()

    # Shop tool record refuses when hole_depth_mm exceeds flute_length_mm.
    out.unlink()
    plan.write_text(
        template.format(
            shop_line='shop = "shop.toml"\n',
            tool_body='id = "drill"\nref = "stub-drill"\n',
            depth=25.4,
        ),
        encoding="utf-8",
    )
    assert (
        main(["traveler", str(plan), "--profile", str(profile), "--out", str(out)]) == 2
    )
    error = capsys.readouterr().err
    assert (
        "drill_pecking: setup 1 (Holes), Op 10: tool 'drill' flutes 23.622 mm" in error
    )
    assert "shorter than the 25.4 mm hole" in error
    assert not out.exists()

    # Operation without a shop tool record (local tool without flute_length_mm) passes.
    plan.write_text(
        template.format(
            shop_line="",
            tool_body='id = "drill"\ndescription = "#4 drill"\ndiameter_mm = 5.3086\n',
            depth=25.4,
        ),
        encoding="utf-8",
    )
    assert (
        main(["traveler", str(plan), "--profile", str(profile), "--out", str(out)]) == 0
    )
    assert out.exists()


def test_reduced_shank_drill_still_checks_flute_length_not_reach(tmp_path, capsys):
    # Silver & Deming drill: 3/4 in cutting dia on a 1/2 in reduced shank,
    # 3 in flutes, 5 in below chuck; a 90 mm hole still fails drill_pecking.
    loaded = _plan(
        hole_depth_mm=90.0,
        peck=_peck(step=15.0, retract="chip_break"),
    )
    loaded.data["tools"][0].update(
        diameter_mm=19.05,
        flute_length_mm=76.2,
        shank_diameter_mm=12.7,
        reach_mm=127.0,
    )
    with pytest.raises(
        CheckError,
        match="tool 'drill' flutes 76.2 mm are shorter than the 90 mm hole",
    ):
        check(loaded, CONFIG)

    # Same refusal end-to-end through the CLI with shop-authored shank & reach.
    (tmp_path / "shop.toml").write_text(
        "[tools.sd-drill-3q]\n"
        'description = "3/4 in Silver & Deming reduced-shank drill"\n'
        "diameter_mm = 19.05\n"
        "flute_length_mm = 76.2\n"
        "shank_diameter_mm = 12.7\n"
        "reach_mm = 127.0\n",
        encoding="utf-8",
    )
    profile = tmp_path / "profile.toml"
    profile.write_text(
        'name = "pecking"\nfeatures = []\nenforce = ["tool_sizing", "drill_pecking"]\n',
        encoding="utf-8",
    )
    plan = tmp_path / "plan.toml"
    out = tmp_path / "out.html"
    plan.write_text(
        'title = "Deep drill"\npart = "DEMO"\nrevision = "v1"\n'
        'material = "1018"\nstock = "Bar"\nshop = "shop.toml"\n'
        '[[tools]]\nid = "drill"\nref = "sd-drill-3q"\n'
        '[[setups]]\ntitle = "Holes"\nmachine = "Mill"\n'
        '[[setups.operations]]\ntool = "drill"\ndrilling = "twist_drill"\n'
        'sizing = "other"\ninstruction = "Drill."\nhole_depth_mm = 90.0\n'
        'peck = { step_mm = 15.0, retract = "chip_break" }\n',
        encoding="utf-8",
    )
    assert (
        main(["traveler", str(plan), "--profile", str(profile), "--out", str(out)]) == 2
    )
    error = capsys.readouterr().err
    assert "drill_pecking: setup 1 (Holes), Op 10: tool 'drill' flutes 76.2 mm" in error
    assert "shorter than the 90 mm hole" in error
    assert not out.exists()
