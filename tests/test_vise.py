from math import sqrt
from pathlib import Path

import pytest

from prechips.checks import CheckError
from prechips.cli import main
from prechips.traveler import LoadedPlan
from prechips.vise import check

LIMITS = {
    "vise_grip_min_mm": 6.0,
    "vise_grip_fraction_min": 0.5,
    "vise_centre_fraction_max": 0.25,
}
SHOP = {
    "workholding": {
        "vise": {
            "kind": "vise",
            "jaw_width_mm": 100.0,
            "jaw_height_mm": 40.0,
            "opening_mm": 80.0,
        },
        "chuck": {"kind": "chuck", "grip_range_mm": [3.0, 140.0]},
    },
    "limits": LIMITS,
}


def _hold(**changes):
    # Grip min(10, 40 - 30) = 10 of a 10 mm part, exactly the jaw width long.
    hold = {
        "vise": "vise",
        "across_jaws_mm": 25.0,
        "along_jaws_mm": 100.0,
        "part_height_mm": 10.0,
        "parallel_height_mm": 30.0,
        "overhang_mm": [0.0, 0.0],
        "jaw_offset": "centred",
        "fixed_jaw_face": "as_bought",
        "moving_jaw_face": "as_bought",
        "moving_jaw_contact": "flat",
    }
    hold.update(changes)
    return hold


def _twin(**changes):
    # 40 mm part at the left jaw end, 10 mm out: it spans -10..30 mm.
    twin = {
        "along_jaws_mm": 40.0,
        "overhang_mm": [10.0, "rest"],
        "jaw_offset": "balanced",
        "balance": "twin_part",
    }
    return _hold(**{**twin, **changes})


def _hex(across=12.7, **changes):
    # Regular hex bar corner-up on two 1/8 in parallels: 12.7 AF gives
    # 14.6647 AC, 7.3323 vertical flat, 1.8331 drop/rise; on 25.4 parallels
    # flat runs 27.2331..34.5654 and top corner sits at 38.2316 <= 40 jaw.
    ac = 2 * across / sqrt(3)
    hex_hold = {
        "seating": "hex_corner",
        "across_jaws_mm": across,
        "along_jaws_mm": 30.0,
        "part_height_mm": ac,
        "parallel_height_mm": 25.4,
        "parallel_thickness_mm": 3.175,
        "overhang_mm": [-35.0, "rest"],
    }
    return _hold(**{**hex_hold, **changes})


def _fixture(**changes):
    # Ground V-block (38.1 x 50.8 x 38.1 mm) on a 12.7 mm parallel, centred.
    fixture_hold = {
        "grips": "fixture",
        "across_jaws_mm": 38.1,
        "along_jaws_mm": 50.8,
        "part_height_mm": 38.1,
        "parallel_height_mm": 12.7,
        "overhang_mm": [-24.6, "rest"],
        "fixed_jaw_face": "machined",
        "moving_jaw_face": "machined",
    }
    return _hold(**{**fixture_hold, **changes})


def _plan(setup, limits=LIMITS):
    setup = {"title": "Mill", "machine_kind": "other", "operations": [], **setup}
    return LoadedPlan(
        data={"setups": [setup]},
        path=Path("synthetic.toml"),
        cad=None,
        parameters={},
        shop=None,
        shop_data={**SHOP, "limits": limits},
    )


@pytest.mark.parametrize(
    "hold",
    [
        _hold(),
        _hold(across_jaws_mm=80.0),  # opening
        _hold(part_height_mm=6.0),  # grip minimum
        # Under the 6 mm minimum but held over its full height (Pedro 2026-11-16).
        _hold(part_height_mm=5.84),
        _hold(part_height_mm=20.0),  # grip 10 = 0.5 x part height 20
        _hold(along_jaws_mm=400.0, overhang_mm=[150.0, "rest"]),  # overhang unjudged
        _hold(along_jaws_mm=120.0, overhang_mm=["rest", 20.0]),
        _hold(along_jaws_mm=100.009, overhang_mm=[0.0, 0.0]),  # authored rounding
        # Gripped 0-75: midpoint 12.5 off centre = 0.25 x half width 50.
        _hold(along_jaws_mm=75.0, overhang_mm=[0.0, "rest"]),
        _hold(
            along_jaws_mm=40.0,
            overhang_mm=[0.0, "rest"],
            jaw_offset="balanced",
            balance="spacer",
        ),
        _twin(),
        _twin(along_jaws_mm=60.0),  # ends at the jaw centre: the twin still fits
        _hold(
            fixed_jaw_face="machined", moving_jaw_face="sawn", moving_jaw_contact="rod"
        ),
        _hold(fixed_jaw_face="machined", moving_jaw_face="machined"),
        _hold(moving_jaw_face="sawn"),
        _hold(grips="plate"),  # a fixture plate in the jaws: the same rules
        _hold(seating="flat"),  # explicit default seating
        _fixture(),  # V-block on a parallel in the vise
        # Setup blocks standing directly on the vise bed (parallel_height_mm = 0).
        _fixture(
            across_jaws_mm=58.8,
            along_jaws_mm=90.0,
            part_height_mm=76.2,
            parallel_height_mm=0.0,
            overhang_mm=[-5.0, -5.0],
        ),
        # Paired setup blocks at opposite jaw ends, balanced.
        _fixture(
            along_jaws_mm=40.0,
            overhang_mm=[-5.0, "rest"],
            jaw_offset="balanced",
            balance="twin_part",
        ),
        _fixture(
            along_jaws_mm=30.0,
            overhang_mm=[0.0, "rest"],
            jaw_offset="balanced",
            balance="spacer",
        ),
        _hex(),  # 1/2 in hex corner-up on two 1/8 in parallels, wholly in jaws
        _hex(part_height_mm=14.66),  # authored across-corners rounding (0.0047 mm)
        _hex(part_height_mm=14.67),
        # 3/8 in hex (flat 5.50 < 6 mm min) wholly below jaw tops passes min grip,
        # including right at the flush top-corner boundary (top == jaw).
        _hex(across=9.525, parallel_height_mm=25.4),
        _hex(
            across=9.525,
            parallel_height_mm=40.0
            - (2 * 9.525 / sqrt(3) - (9.525 - 6.35) / (2 * sqrt(3))),
        ),
        # Hex bar overhanging left jaw with a balancing spacer.
        _hex(
            across=11.1125,
            along_jaws_mm=70.0,
            overhang_mm=[12.7, "rest"],
            jaw_offset="balanced",
            balance="spacer",
        ),
        # Hex fixture (e.g. hex collet block) seated corner-up on parallels.
        _hex(grips="fixture", fixed_jaw_face="machined", moving_jaw_face="machined"),
        # The cut need not be square to the machined fixed-jaw face: stock holds.
        _hold(
            fixed_jaw_face="machined",
            square_basis="stock",
            square_basis_reason="the title block's 1° holds the cut",
        ),
    ],
)
def test_boundaries_pass(hold):
    check(_plan({"vise_hold": hold}))


def test_coverage_and_reholds():
    check(_plan({"vise_hold": "other"}))
    check(_plan({"machine_kind": "lathe"}))
    check(_plan({"vise_hold": [_hold(), _hold(part_height_mm=20.0)]}))
    with pytest.raises(CheckError, match=r"setup 1 \(Mill\) hold 2: grip depth 10 mm"):
        check(_plan({"vise_hold": [_hold(), _hold(part_height_mm=20.5)]}))


def test_limits_must_be_declared():
    with pytest.raises(
        CheckError,
        match=r"setup 1 \(Mill\): grip depth 10 mm needs "
        r"shop.limits.vise_grip_fraction_min: required but not declared",
    ):
        check(_plan({"vise_hold": _hold()}, {"vise_grip_min_mm": 6.0}))
    # A percent typo is a shop error, not a per-setup refusal.
    for key in ("vise_grip_fraction_min", "vise_centre_fraction_max"):
        with pytest.raises(
            CheckError, match=rf"^shop\.limits\.{key}: expected a fraction above 0"
        ):
            check(_plan({"vise_hold": _hold()}, {**LIMITS, key: 33.33}))
    check(_plan({"vise_hold": _hold()}, {**LIMITS, "vise_centre_fraction_max": 1}))


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        ({}, r"setup 1 \(Mill\): missing vise_hold coverage"),
        (
            {"machine_kind": "lathe", "vise_hold": "other"},
            "lathe setups use lathe_hold",
        ),
        ({"vise_hold": "none"}, 'expected "other", a table or an array'),
        ({"vise_hold": _hold(vise="chuck")}, "is not a vise"),
        (
            {"vise_hold": _hold(overhang_mm=["rest", "rest"])},
            'at most one side may be "rest"',
        ),
        ({"vise_hold": _hold(jaw_offset="balanced")}, r"missing field\(s\): balance"),
        ({"vise_hold": _hold(balance="spacer")}, r"unknown field\(s\): balance"),
        (
            {"vise_hold": _hold(grips="vblock")},
            "grips: expected part, plate or fixture",
        ),
        ({"vise_hold": _hold(seating="edge")}, "seating: expected flat or hex_corner"),
        (
            {"vise_hold": _hold(grips="plate", seating="hex_corner")},
            "seating: a fixture plate seats flat, not hex_corner",
        ),
        (
            {"vise_hold": _hold(parallel_thickness_mm=3.175)},
            r"unknown field\(s\): parallel_thickness_mm",
        ),
        (
            {"vise_hold": _hold(seating="flat", parallel_thickness_mm=3.175)},
            r"unknown field\(s\): parallel_thickness_mm",
        ),
        (
            {"vise_hold": _hold(seating="hex_corner")},
            r"missing field\(s\): parallel_thickness_mm",
        ),
        (
            {"vise_hold": _hex(parallel_thickness_mm=0.0)},
            "parallel_thickness_mm: expected a positive number",
        ),
        (
            {"vise_hold": _hex(parallel_thickness_mm=-1.0)},
            "parallel_thickness_mm: expected a positive number",
        ),
        (
            {"vise_hold": _hex(parallel_height_mm=0.0)},
            "parallel_height_mm: hex_corner seating requires parallels above the vise bed",
        ),
        (
            # Passing across-flats instead of across-corners contradicts hex geometry.
            {"vise_hold": _hex(part_height_mm=12.7)},
            (
                r"part_height_mm 12\.7 mm contradicts 12\.7 mm across flats "
                r"\(regular hex across corners is 14\.6647 mm\)"
            ),
        ),
        (
            {"vise_hold": _hex(part_height_mm=14.68)},
            "contradicts 12.7 mm across flats",
        ),
        (
            # Two 6.35 mm parallels span the full 12.7 mm across flats: zero gap.
            {"vise_hold": _hex(parallel_thickness_mm=6.35)},
            (
                r"two 6\.35 mm parallels leave no gap between the jaws "
                r"\(12\.7 mm across flats\) for the lower corner"
            ),
        ),
        (
            {"vise_hold": _hex(parallel_thickness_mm=7.0)},
            "leave no gap between the jaws",
        ),
        (
            {"vise_hold": _hex(parallel_height_mm=40.0)},
            "parallels 40 mm are not below shop.workholding.vise jaw height 40 mm",
        ),
        (
            # 25.4 AF, 3.175 parallels -> gap 19.05, drop 5.4993 mm hits the bed.
            {"vise_hold": _hex(across=25.4, parallel_height_mm=5.49)},
            (
                r"lower corner drops 5\.49926 mm below parallels 5\.49 mm "
                r"\(gap 19\.05 mm\) and does not clear the vise bed"
            ),
        ),
        (
            # Exact zero clearance to the bed still refuses.
            {"vise_hold": _hex(across=25.4, parallel_height_mm=19.05 / (2 * sqrt(3)))},
            "does not clear the vise bed",
        ),
        (
            # Parallels below 40 mm jaws, but vertical flats start at 38.5 + 1.833 = 40.333.
            {"vise_hold": _hex(across=25.4, parallel_height_mm=38.5)},
            (
                r"hex vertical flats start at 40\.3331 mm "
                r"\(parallels 38\.5 mm \+ 1\.83309 mm\), not below "
                r"shop\.workholding\.vise jaw height 40 mm"
            ),
        ),
        (
            # 3/8 in hex (flat 5.50 < 6 mm min) whose top corner pokes above the 40 mm jaw.
            {"vise_hold": _hex(across=9.525, parallel_height_mm=31.0)},
            r"grip depth 5\.49926 mm is below vise_grip_min_mm 6 mm",
        ),
        (
            # 1 in hex standing out of jaws with only 5.17 mm vertical flat gripped.
            {"vise_hold": _hex(across=25.4, parallel_height_mm=33.0)},
            r"grip depth 5\.16691 mm is below vise_grip_min_mm 6 mm",
        ),
        (
            # 1 in hex on 25.4 parallels: 12.77 mm flat gripped < 0.5 x 29.33 = 14.66.
            {"vise_hold": _hex(across=25.4, parallel_height_mm=25.4)},
            (
                r"grip depth 12\.7669 mm is below vise_grip_fraction_min 0\.5 × "
                r"hex height 29\.3294 = 14\.6647 mm"
            ),
        ),
        (
            {"vise_hold": _hex(across=80.001)},
            "80.001 mm across the jaws exceeds shop.workholding.vise opening 80 mm",
        ),
        (
            # Off-centre hex bar without a balancing spacer.
            {"vise_hold": _hex(along_jaws_mm=50.0, overhang_mm=[0.0, "rest"])},
            "centre the part or declare it balanced",
        ),
        (
            # Fixture-in-vise refusals: opening, grip depth, fraction, centering, faces.
            {"vise_hold": _fixture(across_jaws_mm=80.001)},
            "80.001 mm across the jaws exceeds shop.workholding.vise opening 80 mm",
        ),
        (
            {"vise_hold": _fixture(parallel_height_mm=35.0)},
            "grip depth 5 mm is below vise_grip_min_mm 6 mm",
        ),
        (
            # 85 mm tall fixture on vise bed: 40 mm jaw grip < 0.5 x 85 = 42.5 mm.
            {"vise_hold": _fixture(part_height_mm=85.0, parallel_height_mm=0.0)},
            (
                r"grip depth 40 mm is below vise_grip_fraction_min 0\.5 × "
                r"fixture height 85 = 42\.5 mm"
            ),
        ),
        (
            {"vise_hold": _fixture(overhang_mm=[0.0, "rest"])},
            "centre the fixture or declare it balanced",
        ),
        (
            {"vise_hold": _fixture(fixed_jaw_face="sawn")},
            "a sawn face must not seat",
        ),
        (
            {"vise_hold": _fixture(moving_jaw_face="as_bought")},
            "moving-jaw face as_bought needs moving_jaw_contact = rod",
        ),
        (
            {"vise_hold": _twin(balance="block")},
            "balance: expected twin_part or spacer",
        ),
        (
            {"vise_hold": _hold(across_jaws_mm=80.001)},
            "80.001 mm across the jaws exceeds shop.workholding.vise opening 80 mm",
        ),
        (
            {"vise_hold": _hold(parallel_height_mm=40.0)},
            "parallels 40 mm are not below shop.workholding.vise jaw height 40 mm",
        ),
        (
            # The same 5.84 mm grip on a part standing out of the jaws.
            {"vise_hold": _hold(part_height_mm=10.0, parallel_height_mm=34.16)},
            "grip depth 5.84 mm is below vise_grip_min_mm 6 mm",
        ),
        (
            {"vise_hold": _hold(part_height_mm=20.001)},
            "grip depth 10 mm is below vise_grip_fraction_min 0.5 × part height 20.001",
        ),
        (
            {"vise_hold": _hold(along_jaws_mm=100.0, overhang_mm=[5.0, 5.0])},
            r"overhangs 5 \+ 5 mm and shop.workholding.vise jaw width 100 mm contradict",
        ),
        (
            {"vise_hold": _hold(along_jaws_mm=74.999, overhang_mm=[0.0, "rest"])},
            (
                r"gripped 0–74.999 mm along the jaws is centred 12.5005 mm off the "
                r"jaw centre, over vise_centre_fraction_max 0.25 × jaw width 100 / 2 "
                r"= 12.5 mm"
            ),
        ),
        (
            {"vise_hold": _twin(along_jaws_mm=60.001)},
            "spans -10–50.001 mm along the jaws, across the jaw centre 50 mm",
        ),
        (
            {"vise_hold": _hold(along_jaws_mm=10.0, overhang_mm=[-100.0, "rest"])},
            "the part does not reach between the jaws",
        ),
        ({"vise_hold": _hold(fixed_jaw_face="sawn")}, "a sawn face must not seat"),
        (
            {"vise_hold": _hold(fixed_jaw_face="machined")},
            "moving-jaw face as_bought needs moving_jaw_contact = rod",
        ),
        (
            {"vise_hold": _hold(fixed_jaw_face="machined", square_basis="stock")},
            "square_basis_reason: expected the stated justification",
        ),
        (
            {"vise_hold": _hold(square_basis_reason="because")},
            "square_basis_reason: needs square_basis",
        ),
        (
            {"vise_hold": _hold(square_basis="rod", square_basis_reason="x")},
            "square_basis: expected stock",
        ),
        (
            # Nothing to waive: both jaws on as-bought faces.
            {"vise_hold": _hold(square_basis="stock", square_basis_reason="x")},
            "square_basis declares the stock as bought only for a machined",
        ),
        (
            # A sawn face carries none of the stock's flatness: always a rod.
            {
                "vise_hold": _hold(
                    fixed_jaw_face="machined",
                    moving_jaw_face="sawn",
                    square_basis="stock",
                    square_basis_reason="x",
                )
            },
            "moving-jaw face sawn needs moving_jaw_contact = rod$",
        ),
    ],
)
def test_refusals_locate_setup_and_state_numbers(setup, message):
    with pytest.raises(CheckError, match=message):
        check(_plan(setup))


PLAN = """\
shop = "shop.toml"
title = "Test part"
part = "T1"
revision = "A"
material = "Aluminium"
stock = "1/2 x 1 bar"

[parameters]
height = {height}

[[tools]]
id = "em"
description = "End mill"

[[setups]]
title = "Face"
machine = "Mill"
machine_kind = "other"
vise_hold = {{ vise = "vise-pm-6", across_jaws_mm = 25.4, along_jaws_mm = 158.6738, part_height_mm = "{{{{process.height}}}}", parallel_height_mm = 39.0, overhang_mm = [0, 0], jaw_offset = "centred", fixed_jaw_face = "as_bought", moving_jaw_face = "as_bought", moving_jaw_contact = "flat" }}

[[setups.operations]]
tool = "em"
instruction = "Face."
"""


# 39 mm parallels leave 5.9453 mm of the PM 6 in jaw: a 5.9 part sits wholly
# in it, a 6.0 part stands out with only 5.9453 gripped.
@pytest.mark.parametrize(("height", "code"), [(5.9, 0), (6.0, 2)])
def test_cli_enforces_through_custom_profile(tmp_path, capsys, height, code):
    shop = Path(__file__).parents[1] / "examples/shop.toml"
    (tmp_path / "shop.toml").write_bytes(shop.read_bytes())
    plan = tmp_path / "plan.toml"
    plan.write_text(PLAN.format(height=height), encoding="utf-8")
    profile = tmp_path / "profile.toml"
    profile.write_text('name = "vise"\nfeatures = []\nenforce = ["vise_holding"]\n')
    out = tmp_path / "out.html"
    args = ["traveler", str(plan), "--out", str(out), "--profile", str(profile)]
    assert main(args) == code
    assert out.exists() == (code == 0)
    if code:
        assert "setup 1 (Face): grip depth 5.9453 mm is below vise_grip_min_mm 6" in (
            capsys.readouterr().err
        )
    assert main([*args, "--disable-check", "vise_holding"]) == 0


def test_hex_corner_standing_out_of_jaws_uses_shop_fraction():
    # With the typical one-third grip fraction, a 1 in hex on 25.4 x 3.175 mm
    # parallels stands out (top 49.23 > 40 jaw) with 12.77 mm of vertical flat
    # gripped: passes >= 6 mm and >= 0.3333 x 29.33 = 9.78 mm; taller parallels
    # (29 mm -> 9.17 mm grip) fail the fraction even while clearing 6 mm.
    limits = {**LIMITS, "vise_grip_fraction_min": 1 / 3}
    check(_plan({"vise_hold": _hex(across=25.4, parallel_height_mm=25.4)}, limits))
    with pytest.raises(
        CheckError,
        match=r"grip depth 9\.16691 mm is below vise_grip_fraction_min .* × hex height",
    ):
        check(_plan({"vise_hold": _hex(across=25.4, parallel_height_mm=29.0)}, limits))


def test_cli_accepts_fixture_and_hex_corner_holds(tmp_path):
    shop = Path(__file__).parents[1] / "examples/shop.toml"
    (tmp_path / "shop.toml").write_bytes(shop.read_bytes())
    plan = tmp_path / "plan.toml"
    plan.write_text(
        """\
shop = "shop.toml"
title = "Fixture and hex holds"
part = "T2"
revision = "A"
material = "Brass"
stock = "1/2 in hex bar"

[parameters]
af = 12.7
ac = 14.6647
par_h = 25.4
par_t = 3.175

[[tools]]
id = "drill"
description = "Drill"

[[setups]]
title = "V-block hold"
machine = "Mill"
machine_kind = "other"
vise_hold = { vise = "vise-pm-6", grips = "fixture", across_jaws_mm = 38.1, along_jaws_mm = 50.8, part_height_mm = 38.1, parallel_height_mm = 12.7, overhang_mm = [-53.94, "rest"], jaw_offset = "centred", fixed_jaw_face = "machined", moving_jaw_face = "machined", moving_jaw_contact = "flat" }

[[setups.operations]]
tool = "drill"
instruction = "Mill flat."

[[setups]]
title = "Hex cross bore"
machine = "Mill"
machine_kind = "other"
vise_hold = { vise = "vise-pm-6", seating = "hex_corner", across_jaws_mm = "{{process.af}}", along_jaws_mm = 30.0, part_height_mm = "{{process.ac}}", parallel_height_mm = "{{process.par_h}}", parallel_thickness_mm = "{{process.par_t}}", overhang_mm = [-64.34, "rest"], jaw_offset = "centred", fixed_jaw_face = "as_bought", moving_jaw_face = "as_bought", moving_jaw_contact = "flat" }

[[setups.operations]]
tool = "drill"
instruction = "Drill through corners."
""",
        encoding="utf-8",
    )
    profile = tmp_path / "profile.toml"
    profile.write_text('name = "vise"\nfeatures = []\nenforce = ["vise_holding"]\n')
    out = tmp_path / "out.html"
    assert (
        main(["traveler", str(plan), "--out", str(out), "--profile", str(profile)]) == 0
    )
    assert out.exists()
