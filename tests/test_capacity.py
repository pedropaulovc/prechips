from pathlib import Path

import pytest

from prechips.capacity import check
from prechips.checks import CheckError
from prechips.cli import main
from prechips.traveler import LoadedPlan

SHOP = {
    "machines": {
        "mill": {
            "kind": "mill",
            "travel_mm": {"x": 500.0, "y": 200.0, "z": 300.0},
            "spindle_to_table_mm": [60.0, 400.0],
        },
        "lathe": {
            "kind": "lathe",
            "swing_over_bed_mm": 250.0,
            "swing_over_cross_slide_mm": 150.0,
            "between_centres_mm": 600.0,
            "spindle_bore_mm": 38.1,
        },
        "lathe_no_bore": {
            "kind": "lathe",
            "swing_over_bed_mm": 250.0,
            "swing_over_cross_slide_mm": 150.0,
            "between_centres_mm": 600.0,
        },
    },
    "workholding": {
        "chuck": {
            "kind": "chuck",
            "grip_range_mm": [3.0, 140.0],
            "body_diameter_mm": 160.0,
            "body_length_mm": 70.0,
        },
        "chuck_4jaw": {
            "kind": "chuck",
            "jaws": "four_independent",
            "grip_range_mm": [7.2771, 140.0],
            "body_diameter_mm": 160.0,
            "body_length_mm": 70.0,
        },
        "collet": {
            "kind": "collet",
            "grip_sizes_mm": [6.35, 10.0],
            "body_diameter_mm": 100.0,
            "body_length_mm": 60.0,
        },
    },
    "limits": {"tool_change_clearance_mm": 25.0},
}


def _envelope(**changes):
    # Tool change: 100 + 275 + 25 = 400; reach: 10 + 50 = 60. Both on the limit.
    envelope = {
        "x_span_mm": 500.0,
        "y_span_mm": [150.0, 50.0],
        "work_top_mm": [70.0, 30.0],
        "deepest_cut_mm": 10.0,
        "longest_tool_mm": [75.0, 200.0],
        "shortest_tool_mm": 50.0,
    }
    envelope.update(changes)
    return envelope


def _hold(**changes):
    hold = {
        "chuck": "chuck",
        "grip_diameter_mm": 10.0,
        "stock_diameter_mm": 150.0,
        "stickout_mm": 530.0,
        "minimum_diameter_mm": 10.0,
        "support": "tailstock",
    }
    hold.update(changes)
    return hold


def _plan(setup):
    setup = {"title": "Work", "operations": [], **setup}
    return LoadedPlan(
        data={"setups": [setup]},
        path=Path("synthetic.toml"),
        cad=None,
        parameters={},
        shop=None,
        shop_data=SHOP,
    )


def _mill(**changes):
    return _plan(
        {
            "machine_kind": "other",
            "machine_ref": "mill",
            "envelope": _envelope(**changes),
        }
    )


def _lathe(**changes):
    return _plan(
        {
            "machine_kind": "lathe",
            "machine_ref": "lathe",
            "lathe_hold": _hold(**changes),
        }
    )


def test_boundary_equalities_pass():
    check(_mill())
    # Stock = cross-slide swing, chuck body < bed swing, 530 + 70 = 600 centres.
    check(_lathe())
    check(_lathe(stock_diameter_mm=150.0, stickout_mm=1.0))
    check(_plan({"machine_kind": "other", "envelope": "other"}))
    check(_plan({"machine_kind": "lathe", "lathe_hold": "other"}))


@pytest.mark.parametrize(
    ("plan", "message"),
    [
        (
            _plan({"machine_kind": "other"}),
            r"setup 1 \(Work\): missing envelope coverage",
        ),
        (
            _plan({"machine_kind": "lathe"}),
            r"setup 1 \(Work\): missing lathe_hold coverage",
        ),
        (
            _plan({"machine_kind": "other", "envelope": _envelope()}),
            "machine capacity requires machine_ref",
        ),
        (
            _plan(
                {
                    "machine_kind": "other",
                    "machine_ref": "lathe",
                    "envelope": _envelope(),
                }
            ),
            "shop.machines.lathe is not a mill",
        ),
        (
            _mill(shortest_tool_mm=[]),
            "shortest_tool_mm: expected a number or a nonempty array",
        ),
        (
            _mill(x_span_mm=500.001),
            "X span 500.001 mm exceeds shop.machines.mill X travel 500 mm",
        ),
        (
            _mill(y_span_mm=[150.0, 50.001]),
            "Y span 200.001 mm exceeds shop.machines.mill Y travel 200 mm",
        ),
        (
            _mill(longest_tool_mm=[75.0, 200.5]),
            (
                r"work top 100 \+ longest tool 275.5 \+ tool-change clearance 25 = "
                "400.5 mm exceeds shop.machines.mill spindle-to-table maximum 400 mm"
            ),
        ),
        (
            _mill(deepest_cut_mm=9.5),
            (
                r"deepest cut 9.5 \+ shortest tool 50 = 59.5 mm is below "
                "shop.machines.mill spindle-to-table minimum 60 mm"
            ),
        ),
        (
            _lathe(stock_diameter_mm=150.5),
            "stock Ø150.5 mm exceeds shop.machines.lathe swing over cross slide 150",
        ),
        (
            _lathe(stickout_mm=530.5),
            (
                r"stickout 530.5 \+ chuck body length 70 = 600.5 mm exceeds "
                "shop.machines.lathe between centres 600 mm"
            ),
        ),
    ],
)
def test_refusals_locate_setup_and_state_numbers(plan, message):
    with pytest.raises(CheckError, match=message):
        check(plan)


def test_chuck_body_against_bed_swing():
    shop = {**SHOP, "machines": {**SHOP["machines"]}}
    shop["machines"]["lathe"] = {
        **SHOP["machines"]["lathe"],
        "swing_over_bed_mm": 159.0,
    }
    plan = _lathe()
    plan.shop_data = shop
    with pytest.raises(CheckError, match="body Ø160 mm exceeds .* swing over bed 159"):
        check(plan)


def test_non_round_diagonal_holder_swing_and_spindle_bore():
    # Rectangular stock diagonal 106 x 106 = 149.907 <= 150 cross-slide swing passes.
    check(
        _plan(
            {
                "machine_kind": "lathe",
                "machine_ref": "lathe",
                "lathe_hold": {
                    "chuck": "chuck_4jaw",
                    "stock_section_mm": [106.0, 106.0],
                    "stickout_mm": 20.0,
                    "minimum_diameter_mm": 106.0,
                    "support": "none",
                },
            }
        )
    )
    # 107 x 107 diagonal = 151.321 > 150 cross-slide swing refuses (even though flat < 150!).
    with pytest.raises(
        CheckError,
        match=r"stock swing Ø151\.321 mm \(107 × 107 mm diagonal\) exceeds shop\.machines\.lathe swing over cross slide 150 mm",
    ):
        check(
            _plan(
                {
                    "machine_kind": "lathe",
                    "machine_ref": "lathe",
                    "lathe_hold": {
                        "chuck": "chuck_4jaw",
                        "stock_section_mm": [107.0, 107.0],
                        "stickout_mm": 20.0,
                        "minimum_diameter_mm": 107.0,
                        "support": "none",
                    },
                }
            )
        )
    # Square backing plate on mandrel: 120 x 120 diagonal = 169.706 > 150 cross-slide swing
    # refuses even though mounted disc is only Ø90.
    with pytest.raises(
        CheckError,
        match=r"mandrel swing Ø169\.706 mm \(120 × 120 mm diagonal\) exceeds shop\.machines\.lathe swing over cross slide 150 mm",
    ):
        check(
            _plan(
                {
                    "machine_kind": "lathe",
                    "machine_ref": "lathe",
                    "lathe_hold": {
                        "chuck": "chuck_4jaw",
                        "grips": "mandrel",
                        "grip_section_mm": [120.0, 120.0],
                        "stock_diameter_mm": 90.0,
                        "stickout_mm": 16.0,
                        "minimum_diameter_mm": 90.0,
                        "support": "none",
                    },
                }
            )
        )
    # Oversized split bush (Ø155) exceeds cross-slide swing even for a Ø10 pin.
    with pytest.raises(
        CheckError,
        match=r"split-bush swing Ø155 mm exceeds shop\.machines\.lathe swing over cross slide 150 mm",
    ):
        check(
            _plan(
                {
                    "machine_kind": "lathe",
                    "machine_ref": "lathe",
                    "lathe_hold": {
                        "chuck": "chuck",
                        "grips": "split_bush",
                        "grip_diameter_mm": 155.0,
                        "stock_diameter_mm": 10.0,
                        "stickout_mm": 10.0,
                        "minimum_diameter_mm": 10.0,
                        "support": "none",
                    },
                }
            )
        )
    # Packing increases work swing over cross slide.
    with pytest.raises(
        CheckError,
        match=r"work swing Ø152 mm exceeds shop\.machines\.lathe swing over cross slide 150 mm",
    ):
        check(
            _lathe(
                grip_diameter_mm=148.0,
                stock_diameter_mm=148.0,
                packing_mm=2.0,
                stickout_mm=10.0,
            )
        )
    # Collet jaw/packing compatibility belongs to lathe_holding, not machine_capacity.
    check(
        _lathe(
            chuck="collet",
            grip_diameter_mm=6.35,
            stock_diameter_mm=6.35,
            packing_mm=1.0,
            minimum_diameter_mm=6.35,
            stickout_mm=10.0,
        )
    )
    check(
        _plan(
            {
                "machine_kind": "lathe",
                "machine_ref": "lathe",
                "lathe_hold": {
                    "chuck": "collet",
                    "stock_section_mm": [10.0, 10.0],
                    "stickout_mm": 10.0,
                    "minimum_diameter_mm": 10.0,
                    "support": "none",
                },
            }
        )
    )


def test_through_spindle_bore_clearance():
    # Round bar at exact spindle_bore_mm = 38.1 passes; 38.11 refuses.
    check(
        _lathe(
            grip_diameter_mm=38.1,
            stock_diameter_mm=38.1,
            stickout_mm=20.0,
            rear="spindle",
        )
    )
    with pytest.raises(
        CheckError,
        match=r"rear enclosing Ø38\.11 mm exceeds shop\.machines\.lathe spindle bore 38\.1 mm",
    ):
        check(
            _lathe(
                grip_diameter_mm=38.11,
                stock_diameter_mm=38.11,
                stickout_mm=20.0,
                rear="spindle",
            )
        )
    # Rectangular arm 9.525 x 25.4 (diagonal 27.13 <= 38.1) passes; 27 x 27 (38.18 > 38.1) refuses.
    check(
        _plan(
            {
                "machine_kind": "lathe",
                "machine_ref": "lathe",
                "lathe_hold": {
                    "chuck": "chuck_4jaw",
                    "stock_section_mm": [9.525, 25.4],
                    "grip_section_mm": [9.525, 13.5],
                    "stickout_mm": 10.0,
                    "minimum_diameter_mm": 9.525,
                    "support": "none",
                    "rear": "spindle",
                },
            }
        )
    )
    with pytest.raises(
        CheckError,
        match=r"rear enclosing Ø38\.1838 mm \(27 × 27 mm diagonal\) exceeds shop\.machines\.lathe spindle bore 38\.1 mm",
    ):
        check(
            _plan(
                {
                    "machine_kind": "lathe",
                    "machine_ref": "lathe",
                    "lathe_hold": {
                        "chuck": "chuck_4jaw",
                        "stock_section_mm": [27.0, 27.0],
                        "stickout_mm": 10.0,
                        "minimum_diameter_mm": 27.0,
                        "support": "none",
                        "rear": "spindle",
                    },
                }
            )
        )
    # Packing stays in the chuck jaws: 26 x 26 (diag 36.77 <= 38.1) with 5 mm packing passes.
    check(
        _plan(
            {
                "machine_kind": "lathe",
                "machine_ref": "lathe",
                "lathe_hold": {
                    "chuck": "chuck_4jaw",
                    "stock_section_mm": [26.0, 26.0],
                    "packing_mm": 5.0,
                    "stickout_mm": 10.0,
                    "minimum_diameter_mm": 26.0,
                    "support": "none",
                    "rear": "spindle",
                },
            }
        )
    )
    # Split bush checks the part's stock_diameter_mm through the spindle, not the bush OD.
    check(
        _plan(
            {
                "machine_kind": "lathe",
                "machine_ref": "lathe",
                "lathe_hold": {
                    "chuck": "chuck",
                    "grips": "split_bush",
                    "grip_diameter_mm": 50.0,
                    "stock_diameter_mm": 10.0,
                    "stickout_mm": 10.0,
                    "minimum_diameter_mm": 10.0,
                    "support": "none",
                    "rear": "spindle",
                },
            }
        )
    )
    # Mandrel checks the mandrel's gripped shank through the spindle, not the front disc.
    check(
        _plan(
            {
                "machine_kind": "lathe",
                "machine_ref": "lathe",
                "lathe_hold": {
                    "chuck": "chuck",
                    "grips": "mandrel",
                    "grip_diameter_mm": 20.0,
                    "stock_diameter_mm": 80.0,
                    "stickout_mm": 20.0,
                    "minimum_diameter_mm": 20.0,
                    "support": "none",
                    "rear": "spindle",
                },
            }
        )
    )
    with pytest.raises(
        CheckError,
        match=r"rear enclosing Ø40 mm exceeds shop\.machines\.lathe spindle bore 38\.1 mm",
    ):
        check(
            _plan(
                {
                    "machine_kind": "lathe",
                    "machine_ref": "lathe",
                    "lathe_hold": {
                        "chuck": "chuck",
                        "grips": "mandrel",
                        "grip_diameter_mm": 40.0,
                        "stock_diameter_mm": 80.0,
                        "stickout_mm": 20.0,
                        "minimum_diameter_mm": 20.0,
                        "support": "none",
                        "rear": "spindle",
                    },
                }
            )
        )
    # Machine without spindle_bore_mm passes when rear is omitted, refuses when rear = "spindle".
    check(
        _plan(
            {
                "machine_kind": "lathe",
                "machine_ref": "lathe_no_bore",
                "lathe_hold": _hold(stickout_mm=20.0),
            }
        )
    )
    with pytest.raises(
        CheckError, match=r"shop\.machines\.lathe_no_bore\.spindle_bore_mm: required"
    ):
        check(
            _plan(
                {
                    "machine_kind": "lathe",
                    "machine_ref": "lathe_no_bore",
                    "lathe_hold": _hold(
                        grip_diameter_mm=10.0,
                        stock_diameter_mm=10.0,
                        stickout_mm=20.0,
                        rear="spindle",
                    ),
                }
            )
        )


PLAN = """\
shop = "shop.toml"
title = "Test part"
part = "T1"
revision = "A"
material = "Aluminium"
stock = "Plate"

[parameters]
span = {span}

[[tools]]
id = "mill"
description = "End mill"

[[setups]]
title = "Mill pocket"
machine = "Mill"
machine_kind = "other"
machine_ref = "pm-30mv"
envelope = {{ x_span_mm = "{{{{process.span}}}}", y_span_mm = 100, work_top_mm = [73, 35, 12], deepest_cut_mm = 110, longest_tool_mm = [6, 57], shortest_tool_mm = [6, 57] }}

[[setups.operations]]
tool = "mill"
instruction = "Mill."
"""


@pytest.mark.parametrize(("span", "code"), [(584.2, 0), (584.3, 2)])
def test_cli_enforces_through_custom_profile(tmp_path, capsys, span, code):
    shop = Path(__file__).parents[1] / "examples/shop.toml"
    (tmp_path / "shop.toml").write_bytes(shop.read_bytes())
    plan = tmp_path / "plan.toml"
    plan.write_text(PLAN.format(span=span), encoding="utf-8")
    profile = tmp_path / "profile.toml"
    profile.write_text('name = "cap"\nfeatures = []\nenforce = ["machine_capacity"]\n')
    out = tmp_path / "out.html"
    args = ["traveler", str(plan), "--out", str(out), "--profile", str(profile)]
    assert main(args) == code
    assert out.exists() == (code == 0)
    if code:
        assert "setup 1 (Mill pocket): X span 584.3 mm exceeds" in (
            capsys.readouterr().err
        )
    assert main([*args, "--disable-check", "machine_capacity"]) == 0
