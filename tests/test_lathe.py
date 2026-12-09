from pathlib import Path

import pytest

from prechips.checks import CheckError
from prechips.cli import main
from prechips.lathe import check
from prechips.traveler import LoadedPlan

SHOP = {
    "workholding": {
        "chuck": {"kind": "chuck", "grip_range_mm": [3.0, 140.0]},
        "chuck_3jaw": {
            "kind": "chuck",
            "jaws": "three_scroll",
            "grip_range_mm": [4.445, 140.0],
        },
        "chuck_4scroll": {
            "kind": "chuck",
            "jaws": "four_scroll",
            "grip_range_mm": [6.0, 140.0],
        },
        "chuck_4jaw": {
            "kind": "chuck",
            "jaws": "four_independent",
            "grip_range_mm": [7.2771, 140.0],
            "through_bore_mm": 44.45,
        },
        "chuck_4jaw_ulp": {
            "kind": "chuck",
            "jaws": "four_independent",
            "grip_range_mm": [7.9375, 140.0],
        },
        "chuck_ulp_high": {
            "kind": "chuck",
            "jaws": "four_independent",
            "grip_range_mm": [3.0, 7.62],
        },
        "collet": {"kind": "collet", "grip_sizes_mm": [6.35, 10.0, 12.7]},
        "vise": {"kind": "vise", "grip_range_mm": [3.0, 140.0]},
    },
    "limits": {"stickout_ld_max": 4.0},
}


def _hold(**changes):
    hold = {
        "chuck": "chuck",
        "grip_diameter_mm": 10.0,
        "stock_diameter_mm": 10.0,
        "stickout_mm": 40.0,
        "minimum_diameter_mm": 10.0,
        "support": "none",
    }
    hold.update(changes)
    return hold


def _plan(setup):
    setup = {"title": "Turn", "machine_kind": "lathe", "operations": [], **setup}
    return LoadedPlan(
        data={"setups": [setup]},
        path=Path("synthetic.toml"),
        cad=None,
        parameters={},
        shop=None,
        shop_data=SHOP,
    )


def test_boundaries_pass():
    # L/D equality: 40 = 4 x 10; grip at both range ends and on a collet size.
    check(_plan({"lathe_hold": _hold()}))
    check(_plan({"lathe_hold": _hold(grip_diameter_mm=3.0)}))
    check(_plan({"lathe_hold": _hold(grip_diameter_mm=140.0, stock_diameter_mm=140)}))
    check(_plan({"lathe_hold": _hold(chuck="collet", grip_diameter_mm=6.3500001)}))
    check(_plan({"lathe_hold": "other"}))
    check(_plan({"machine_kind": "other"}))


@pytest.mark.parametrize("support", ["tailstock", "steady_rest"])
def test_support_lifts_stickout_limit(support):
    check(_plan({"lathe_hold": _hold(stickout_mm=200.0, support=support)}))


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        ({}, r"setup 1 \(Turn\): missing lathe_hold coverage"),
        (
            {"machine_kind": "other", "lathe_hold": "other"},
            "machine_kind other contradicts lathe_hold",
        ),
        ({"lathe_hold": "none"}, 'expected "other" or a table'),
        (
            {"lathe_hold": {k: v for k, v in _hold().items() if k != "support"}},
            "missing field",
        ),
        (
            {"lathe_hold": _hold(stickout_mm=40.001)},
            r"unsupported stickout 40\.001 mm exceeds 4 × Ø10 = 40 mm",
        ),
        (
            {"lathe_hold": _hold(grip_diameter_mm=2.99, minimum_diameter_mm=2.99)},
            "grip Ø2.99 mm is outside shop.workholding.chuck grip range 3–140 mm",
        ),
        (
            {"lathe_hold": _hold(chuck="collet", grip_diameter_mm=8.0)},
            r"grip Ø8 mm is not a shop.workholding.collet size \(6.35, 10, 12.7 mm\)",
        ),
        (
            {"lathe_hold": _hold(chuck="vise")},
            "lathe_hold.chuck: shop.workholding.vise is not a chuck or collet",
        ),
        (
            {"lathe_hold": _hold(support=[])},
            r"lathe_hold\.support: expected none, tailstock or steady_rest",
        ),
        (
            {"lathe_hold": _hold(grips=[])},
            r"lathe_hold\.grips: expected part, split_bush or mandrel",
        ),
        (
            {"lathe_hold": _hold(rear={})},
            r"lathe_hold\.rear: expected none, chuck or spindle",
        ),
        (
            {"machine_kind": []},
            r"machine_kind must declare lathe or other",
        ),
        (
            {
                "lathe_hold": _hold(support="tailstock"),
                "turning_support": {"kind": "chuck_only", "chuck_z_mm": 0},
            },
            "support tailstock contradicts turning_support.kind chuck_only",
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
material = "Steel"
stock = "Ø10 bar"

[parameters]
stickout = {stickout}

[[tools]]
id = "hss"
description = "HSS bit"

[[setups]]
title = "Turn end"
machine = "Lathe"
machine_kind = "lathe"
lathe_hold = {{ chuck = "chuck-3jaw-6", grip_diameter_mm = 10, stock_diameter_mm = 10, stickout_mm = "{{{{process.stickout}}}}", minimum_diameter_mm = 6, support = "none" }}

[[setups.operations]]
tool = "hss"
instruction = "Face."
"""


@pytest.mark.parametrize(("stickout", "code"), [(24.0, 0), (24.5, 2)])
def test_cli_enforces_through_custom_profile(tmp_path, capsys, stickout, code):
    shop = Path(__file__).parents[1] / "examples/shop.toml"
    (tmp_path / "shop.toml").write_bytes(shop.read_bytes())
    plan = tmp_path / "plan.toml"
    plan.write_text(PLAN.format(stickout=stickout), encoding="utf-8")
    profile = tmp_path / "profile.toml"
    profile.write_text('name = "lathe"\nfeatures = []\nenforce = ["lathe_holding"]\n')
    out = tmp_path / "out.html"
    args = ["traveler", str(plan), "--out", str(out), "--profile", str(profile)]
    assert main(args) == code
    assert out.exists() == (code == 0)
    if code:
        assert "setup 1 (Turn end): unsupported stickout 24.5 mm" in (
            capsys.readouterr().err
        )
    assert main([*args, "--disable-check", "lathe_holding"]) == 0


def _step_setup(*operations, **hold):
    """Issue #515: Ø6.35 bar 30.7 mm out, a Ø1.4732 spigot step-turned toward
    the chuck (chuck Z0, free end Z30.7), faced first and parted off last."""
    spigot = {
        "cut_kind": "longitudinal_turning",
        "turning_step": {"length_mm": 2.032, "load_diameter_mm": 6.35},
        "turning_cuts": [
            {
                "name": "spigot",
                "start_z_mm": 30.7,
                "end_z_mm": 12.92,
                "start_diameter_mm": 6.35,
                "end_diameter_mm": 1.4732,
            },
        ],
    }
    face = {"cut_kind": "other", "tool": "ar", "load_diameter_mm": 6.35}
    part = {"cut_kind": "other", "tool": "blade", "load_diameter_mm": 6.35}
    return {
        "lathe_hold": _hold(
            grip_diameter_mm=6.35,
            stock_diameter_mm=6.35,
            stickout_mm=25.4,
            minimum_diameter_mm=1.4732,
            load_diameter_mm=6.35,
        )
        | hold,
        "turning_support": {"kind": "chuck_only", "chuck_z_mm": 0},
        "operations": list(operations) or [face, spigot, {"cut_kind": "other"}, part],
    }


def test_step_turned_hold_judges_the_load_section():
    # 25.4 = 4 × Ø6.35 passes; the finished Ø1.4732 alone would allow 5.9 mm.
    check(_plan(_step_setup()))
    with pytest.raises(CheckError, match=r"4 × Ø1\.4732 = 5\.8928 mm"):
        setup = _step_setup()
        del setup["lathe_hold"]["load_diameter_mm"]
        for operation in setup["operations"]:
            operation.pop("load_diameter_mm", None)
        check(_plan(setup))
    with pytest.raises(CheckError, match=r"4 × Ø6\.35 = 25\.4 mm \(the step-turned"):
        check(_plan(_step_setup(stickout_mm=25.41)))


def _cuts_again(change):
    setup = _step_setup()
    change(setup["operations"])
    return setup


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        # A chamfer or single-point thread on the finished spigot after it.
        (
            _cuts_again(
                lambda ops: ops.append({"tool": "t", "load_diameter_mm": 1.47})
            ),
            r"Op 50: cuts through Ø1\.47 mm, under the hold's Ø6\.35",
        ),
        (_cuts_again(lambda ops: ops.append({"tool": "t"})), "Op 50: missing load"),
        # A return pass away from the chuck.
        (
            _cuts_again(
                lambda ops: ops[1]["turning_cuts"][0].update(
                    start_z_mm=12.92, end_z_mm=30.7
                )
            ),
            "Op 20, cut 'spigot': runs away from the chuck",
        ),
        # A plain pass over the finished spigot.
        (
            _cuts_again(
                lambda ops: ops.append(
                    {
                        "cut_kind": "longitudinal_turning",
                        "turning_cuts": [
                            {"end_diameter_mm": 1.4732, "minimum_diameter_mm": 1.4732}
                        ],
                    }
                )
            ),
            r"a plain pass at Ø1\.4732 mm",
        ),
        (
            _cuts_again(
                lambda ops: ops[1]["turning_step"].update(load_diameter_mm=5.0)
            ),
            r"turning_step loads Ø5 mm",
        ),
        # A later step operation re-turning the finished spigot from Ø1.4732.
        (
            _cuts_again(
                lambda ops: ops.append(
                    {
                        **ops[1],
                        "turning_cuts": [
                            {
                                **ops[1]["turning_cuts"][0],
                                "start_diameter_mm": 1.4732,
                                "end_diameter_mm": 1.45,
                            }
                        ],
                    }
                )
            ),
            r"Op 50\.turning_step\.load_diameter_mm: Ø6\.35 mm is over the Ø1\.4732",
        ),
        (
            _cuts_again(lambda ops: ops[1].update(load_diameter_mm=6.35)),
            "states its load section in turning_step",
        ),
        (
            _cuts_again(lambda ops: ops[2].update(load_diameter_mm=6.35)),
            "load_diameter_mm without a tool",
        ),
        (
            _step_setup(support="tailstock"),
            "a step-turned hold is unsupported",
        ),
        (_step_setup(load_diameter_mm=1.0), "between minimum_diameter_mm and stock"),
        (_step_setup(load_diameter_mm=6.5), "between minimum_diameter_mm and stock"),
        (
            _step_setup() | {"turning_support": {"kind": "tailstock"}},
            "needs turning_support chuck_only",
        ),
        (
            {"lathe_hold": _hold(), "operations": [{"load_diameter_mm": 10.0}]},
            r"Op 10: load_diameter_mm needs a step-turned hold",
        ),
    ],
)
def test_step_turned_hold_refuses_cutting_the_finished_length_again(setup, message):
    with pytest.raises(CheckError, match=message):
        check(_plan(setup))


def _rect_hold(**changes):
    hold = {
        "chuck": "chuck_4jaw",
        "stock_section_mm": [25.4, 25.4],
        "stickout_mm": 60.0,
        "minimum_diameter_mm": 25.4,
        "support": "none",
    }
    hold.update(changes)
    return hold


def test_four_jaw_non_round_stock_and_packing_pass():
    # Uniform square at both ends of grip_range_mm, plus L/D equality (4 x 25.4 = 101.6).
    check(_plan({"lathe_hold": _rect_hold(stickout_mm=101.6)}))
    check(
        _plan(
            {
                "lathe_hold": _rect_hold(
                    stock_section_mm=[7.2771, 7.2771],
                    minimum_diameter_mm=7.2771,
                    stickout_mm=20.0,
                )
            }
        )
    )
    check(
        _plan(
            {
                "lathe_hold": _rect_hold(
                    stock_section_mm=[140.0, 140.0],
                    minimum_diameter_mm=140.0,
                    stickout_mm=20.0,
                )
            }
        )
    )
    # Rectangular tapered bar with narrower grip_section_mm (axis order swapped).
    check(
        _plan(
            {
                "lathe_hold": _rect_hold(
                    stock_section_mm=[25.4, 9.525],
                    grip_section_mm=[9.525, 13.5],
                    minimum_diameter_mm=9.525,
                    stickout_mm=10.0,
                    rear="spindle",
                )
            }
        )
    )
    # Square bar in a four_scroll chuck passes.
    check(_plan({"lathe_hold": _rect_hold(chuck="chuck_4scroll")}))
    # Small square bar below chuck min grip held over soft packing strips.
    check(
        _plan(
            {
                "lathe_hold": _rect_hold(
                    stock_section_mm=[5.0, 5.0],
                    packing_mm=1.27,
                    minimum_diameter_mm=5.0,
                    stickout_mm=12.7,
                    rear="spindle",
                )
            }
        )
    )
    # Packing on exact lower grip bound: 5.0 + 2 * 1.13855 = 7.2771.
    check(
        _plan(
            {
                "lathe_hold": _rect_hold(
                    stock_section_mm=[5.0, 5.0],
                    packing_mm=1.13855,
                    minimum_diameter_mm=5.0,
                    stickout_mm=12.7,
                )
            }
        )
    )
    # Packing on round bar in a chuck brings bare diameter into jaw range.
    check(
        _plan(
            {
                "lathe_hold": _hold(
                    chuck="chuck_4jaw",
                    grip_diameter_mm=6.0,
                    stock_diameter_mm=6.0,
                    packing_mm=1.0,
                    minimum_diameter_mm=6.0,
                    stickout_mm=20.0,
                )
            }
        )
    )
    # Inch-converted sums landing 1 ULP outside exact grip bounds still pass:
    # 3/16 in + 2*(1/16 in) = 7.937499999999999 vs 5/16 in = 7.9375;
    # 0.1 in + 2*(0.1 in) = 7.620000000000001 vs 0.3 in = 7.62.
    check(
        _plan(
            {
                "lathe_hold": _rect_hold(
                    chuck="chuck_4jaw_ulp",
                    stock_section_mm=[0.1875 * 25.4, 0.1875 * 25.4],
                    packing_mm=0.0625 * 25.4,
                    minimum_diameter_mm=0.1875 * 25.4,
                    stickout_mm=10.0,
                )
            }
        )
    )
    check(
        _plan(
            {
                "lathe_hold": _hold(
                    chuck="chuck_4jaw_ulp",
                    grip_diameter_mm=0.1875 * 25.4,
                    stock_diameter_mm=0.1875 * 25.4,
                    packing_mm=0.0625 * 25.4,
                    minimum_diameter_mm=0.1875 * 25.4,
                    stickout_mm=10.0,
                )
            }
        )
    )
    check(
        _plan(
            {
                "lathe_hold": _rect_hold(
                    chuck="chuck_ulp_high",
                    stock_section_mm=[0.1 * 25.4, 0.1 * 25.4],
                    packing_mm=0.1 * 25.4,
                    minimum_diameter_mm=0.1 * 25.4,
                    stickout_mm=5.0,
                )
            }
        )
    )
    check(
        _plan(
            {
                "lathe_hold": _hold(
                    chuck="chuck_ulp_high",
                    grip_diameter_mm=0.1 * 25.4,
                    stock_diameter_mm=0.1 * 25.4,
                    packing_mm=0.1 * 25.4,
                    minimum_diameter_mm=0.1 * 25.4,
                    stickout_mm=5.0,
                )
            }
        )
    )


@pytest.mark.parametrize(
    ("hold_data", "message"),
    [
        (
            _rect_hold(chuck="chuck_3jaw"),
            r"non-round grip 25\.4 × 25\.4 mm cannot be held in three_scroll chuck",
        ),
        (
            _rect_hold(chuck="chuck"),
            r'requires shop\.workholding\.chuck to declare jaws = "four_independent" or "four_scroll"',
        ),
        (
            _rect_hold(
                chuck="chuck", stock_section_mm=[10.0, 20.0], minimum_diameter_mm=10.0
            ),
            r'requires shop\.workholding\.chuck to declare jaws = "four_independent"',
        ),
        (
            _rect_hold(chuck="collet"),
            r"non-round grip 25\.4 × 25\.4 mm cannot be held in collet",
        ),
        (
            _rect_hold(
                chuck="chuck_4scroll",
                stock_section_mm=[10.0, 20.0],
                minimum_diameter_mm=10.0,
            ),
            r"rectangular grip 10 × 20 mm requires four_independent jaws, not four_scroll",
        ),
        (
            _rect_hold(
                stock_section_mm=[5.0, 5.0],
                minimum_diameter_mm=5.0,
                stickout_mm=12.7,
            ),
            r"grip 5 × 5 mm is outside shop\.workholding\.chuck_4jaw grip range 7\.2771–140 mm",
        ),
        (
            _rect_hold(
                stock_section_mm=[5.0, 5.0],
                packing_mm=1.0,
                minimum_diameter_mm=5.0,
                stickout_mm=12.7,
            ),
            r"grip 7 × 7 mm \(5 × 5 mm with 1 mm packing\) is outside",
        ),
        (
            _rect_hold(
                stock_section_mm=[10.0, 141.0],
                minimum_diameter_mm=10.0,
                stickout_mm=10.0,
            ),
            r"grip 10 × 141 mm is outside",
        ),
        (
            _rect_hold(
                stock_section_mm=[135.0, 135.0],
                packing_mm=3.0,
                minimum_diameter_mm=10.0,
                stickout_mm=10.0,
            ),
            r"grip 141 × 141 mm \(135 × 135 mm with 3 mm packing\) is outside",
        ),
        (
            _rect_hold(stock_section_mm=[10.0, 25.0], minimum_diameter_mm=15.0),
            r"minimum_diameter_mm 15 mm exceeds the smaller stock flat 10 mm",
        ),
        (
            _rect_hold(
                stock_section_mm=[10.0, 25.0],
                grip_section_mm=[12.0, 20.0],
                minimum_diameter_mm=10.0,
            ),
            r"grip_section_mm 12 × 20 mm exceeds stock_section_mm 10 × 25 mm",
        ),
        (
            _rect_hold(stock_diameter_mm=25.4),
            r"declare stock_diameter_mm or stock_section_mm, not both",
        ),
        (
            _rect_hold(grip_diameter_mm=25.4),
            r"rectangular stock_section_mm uses grip_section_mm",
        ),
        (
            _hold(grip_section_mm=[10.0, 10.0]),
            r"declare grip_diameter_mm or grip_section_mm, not both",
        ),
        (
            {
                "chuck": "chuck_4jaw",
                "stock_diameter_mm": 20.0,
                "grip_section_mm": [10.0, 10.0],
                "stickout_mm": 10.0,
                "minimum_diameter_mm": 10.0,
                "support": "none",
            },
            r"rectangular grip requires stock_section_mm or grips = mandrel",
        ),
        (
            _rect_hold(stock_section_mm=[25.4]),
            r"stock_section_mm: expected \[a, b\] in mm",
        ),
        (
            _rect_hold(stock_section_mm=[True, 25.4]),
            r"stock_section_mm\[1\]: expected a positive number",
        ),
        (
            _rect_hold(stock_section_mm=[1.5e308, 1.5e308]),
            r"stock_section_mm: numerical range exceeded",
        ),
        (
            _hold(
                grip_diameter_mm=1e308,
                stock_diameter_mm=1e308,
                packing_mm=1e308,
            ),
            r"packing_mm: numerical range exceeded",
        ),
        (
            _rect_hold(
                stock_section_mm=[1e308, 1e308],
                packing_mm=1e308,
            ),
            r"packing_mm: numerical range exceeded",
        ),
        (
            _rect_hold(
                stock_section_mm=[1e308, 1e308],
                packing_mm=2e307,
            ),
            r"packing_mm: numerical range exceeded",
        ),
        (
            _hold(chuck="collet", grip_diameter_mm=6.35, packing_mm=0.5),
            r"packing strips cannot be used in collet",
        ),
        (
            _rect_hold(chuck="collet", packing_mm=0.5),
            r"non-round grip 25\.4 × 25\.4 mm cannot be held in collet",
        ),
        (
            _rect_hold(packing_mm=0),
            r"packing_mm: expected a positive number",
        ),
        (
            _rect_hold(
                stock_section_mm=[5.0, 5.0],
                packing_mm=1.27,
                minimum_diameter_mm=3.15,
                stickout_mm=12.7,
            ),
            # Packing never inflates stickout L/D: 12.7 > 4 x 3.15 = 12.6.
            r"unsupported stickout 12\.7 mm exceeds 4 × Ø3\.15 = 12\.6 mm",
        ),
    ],
)
def test_four_jaw_non_round_refusals(hold_data, message):
    with pytest.raises(CheckError, match=message):
        check(_plan({"lathe_hold": hold_data}))


def test_rear_through_bore_clearance_in_lathe_holding():
    # Exact boundary on chuck_4jaw through_bore_mm = 44.45 (round and diagonal).
    check(
        _plan(
            {
                "lathe_hold": _hold(
                    chuck="chuck_4jaw",
                    grip_diameter_mm=44.45,
                    stock_diameter_mm=44.45,
                    minimum_diameter_mm=44.45,
                    stickout_mm=10.0,
                    rear="chuck",
                )
            }
        )
    )
    # 31.4 x 31.4 diagonal = 44.406 <= 44.45 passes; 31.5 x 31.5 = 44.548 refuses.
    check(
        _plan(
            {
                "lathe_hold": _rect_hold(
                    stock_section_mm=[31.4, 31.4],
                    minimum_diameter_mm=31.4,
                    stickout_mm=10.0,
                    rear="chuck",
                )
            }
        )
    )
    with pytest.raises(
        CheckError,
        match=r"rear enclosing Ø44\.5477 mm \(31\.5 × 31\.5 mm diagonal\) exceeds shop\.workholding\.chuck_4jaw through-bore 44\.45 mm",
    ):
        check(
            _plan(
                {
                    "lathe_hold": _rect_hold(
                        stock_section_mm=[31.5, 31.5],
                        minimum_diameter_mm=31.5,
                        stickout_mm=10.0,
                        rear="chuck",
                    )
                }
            )
        )
    # rear = "spindle" checks chuck through_bore_mm when declared, skips when absent.
    with pytest.raises(
        CheckError,
        match=r"exceeds shop\.workholding\.chuck_4jaw through-bore 44\.45 mm",
    ):
        check(
            _plan(
                {
                    "lathe_hold": _hold(
                        chuck="chuck_4jaw",
                        grip_diameter_mm=45.0,
                        stock_diameter_mm=45.0,
                        minimum_diameter_mm=45.0,
                        stickout_mm=10.0,
                        rear="spindle",
                    )
                }
            )
        )
    check(
        _plan(
            {
                "lathe_hold": _hold(
                    chuck="chuck_3jaw",
                    grip_diameter_mm=10.0,
                    stock_diameter_mm=10.0,
                    rear="spindle",
                )
            }
        )
    )
    # rear = "chuck" requires through_bore_mm on the chuck record.
    with pytest.raises(
        CheckError, match=r"shop\.workholding\.chuck_3jaw\.through_bore_mm: required"
    ):
        check(_plan({"lathe_hold": _hold(chuck="chuck_3jaw", rear="chuck")}))
    # Packing does not enter the chuck bore: 31.4 square + 10 mm packing still passes 44.45 bore.
    check(
        _plan(
            {
                "lathe_hold": _rect_hold(
                    stock_section_mm=[31.4, 31.4],
                    packing_mm=10.0,
                    minimum_diameter_mm=31.4,
                    stickout_mm=10.0,
                    rear="chuck",
                )
            }
        )
    )
    with pytest.raises(
        CheckError, match=r"lathe_hold\.rear: expected none, chuck or spindle"
    ):
        check(_plan({"lathe_hold": _hold(rear="outboard")}))


def test_split_bush_hold_checks_bush_grip_and_part_stickout():
    # Ø1.5875 rod held in Ø12.7 split bush in 4-jaw (min grip 7.2771): passes.
    bush_hold = {
        "chuck": "chuck_4jaw",
        "grips": "split_bush",
        "grip_diameter_mm": 12.7,
        "stock_diameter_mm": 1.5875,
        "stickout_mm": 6.268,
        "minimum_diameter_mm": 1.567,
        "support": "none",
    }
    check(_plan({"lathe_hold": bush_hold}))
    # Split bush in a collet matches the bush OD against collet sizes.
    check(_plan({"lathe_hold": {**bush_hold, "chuck": "collet"}}))
    # Headed part in split bush: head Ø16 > bush Ø12.7 while shank min Ø5.1 < 12.7.
    check(
        _plan(
            {
                "lathe_hold": {
                    **bush_hold,
                    "stock_diameter_mm": 16.0,
                    "minimum_diameter_mm": 5.1,
                    "stickout_mm": 10.16,
                    "rear": "chuck",
                }
            }
        )
    )
    # Stickout L/D uses part minimum_diameter_mm (4 x 1.567 = 6.268), NOT bush Ø12.7!
    with pytest.raises(
        CheckError,
        match=r"unsupported stickout 6\.27 mm exceeds 4 × Ø1\.567 = 6\.268 mm",
    ):
        check(_plan({"lathe_hold": {**bush_hold, "stickout_mm": 6.27}}))
    # Step-turned slender pin inside a split bush!
    step_bush = {
        "lathe_hold": {
            "chuck": "chuck_4jaw",
            "grips": "split_bush",
            "grip_diameter_mm": 12.7,
            "stock_diameter_mm": 1.5875,
            "stickout_mm": 6.268,
            "minimum_diameter_mm": 0.927,
            "load_diameter_mm": 1.567,
            "support": "none",
        },
        "turning_support": {"kind": "chuck_only", "chuck_z_mm": 0},
        "operations": [
            {"cut_kind": "other", "tool": "ar", "load_diameter_mm": 1.567},
            {
                "cut_kind": "longitudinal_turning",
                "turning_step": {"length_mm": 0.762, "load_diameter_mm": 1.567},
                "turning_cuts": [
                    {
                        "name": "tip",
                        "start_z_mm": 4.5,
                        "end_z_mm": 2.0,
                        "start_diameter_mm": 1.5875,
                        "end_diameter_mm": 0.927,
                    }
                ],
            },
        ],
    }
    check(_plan(step_bush))
    # Rear clearance on split bush checks part stock_diameter_mm, not bush OD.
    check(
        _plan(
            {
                "lathe_hold": {
                    **bush_hold,
                    "grip_diameter_mm": 50.0,
                    "stock_diameter_mm": 10.0,
                    "minimum_diameter_mm": 10.0,
                    "rear": "chuck",
                }
            }
        )
    )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        # Bush OD below chuck minimum grip.
        ({"grip_diameter_mm": 6.0}, r"split-bush grip Ø6 mm is outside"),
        # Bush OD not a collet size.
        (
            {"chuck": "collet", "grip_diameter_mm": 8.0},
            r"split-bush grip Ø8 mm is not a",
        ),
        # Conflating bush OD with part minimum diameter is refused.
        (
            {"stock_diameter_mm": 12.7, "minimum_diameter_mm": 12.7},
            r"minimum_diameter_mm 12\.7 mm must be smaller than split-bush grip_diameter_mm 12\.7 mm",
        ),
        (
            {"minimum_diameter_mm": 2.0},
            r"stock_diameter_mm 1\.5875 mm is smaller than minimum_diameter_mm 2 mm",
        ),
        (
            {"packing_mm": 1.0},
            r"packing strips are not used with a split bush",
        ),
        (
            {"grip_section_mm": [12.7, 12.7], "grip_diameter_mm": None},
            r"a split bush is round",
        ),
        (
            {"stock_section_mm": [5.0, 5.0], "stock_diameter_mm": None},
            r"a split bush holds round stock",
        ),
        (
            {"load_diameter_mm": 12.7, "stock_diameter_mm": 16.0},
            r"load_diameter_mm: must be smaller than split-bush grip_diameter_mm 12\.7 mm",
        ),
        (
            {
                "stock_diameter_mm": 16.0,
                "minimum_diameter_mm": 5.1,
                "load_diameter_mm": 4.0,
            },
            r"load_diameter_mm: expected at least minimum_diameter_mm \(5\.1 mm\) and smaller than split-bush grip_diameter_mm \(12\.7 mm\)",
        ),
        (
            {
                "stock_diameter_mm": 5.0,
                "minimum_diameter_mm": 2.0,
                "load_diameter_mm": 6.0,
            },
            r"load_diameter_mm: expected between minimum_diameter_mm \(2 mm\) and 5 mm",
        ),
    ],
)
def test_split_bush_refusals(changes, message):
    hold_data = {
        "chuck": "chuck_4jaw",
        "grips": "split_bush",
        "grip_diameter_mm": 12.7,
        "stock_diameter_mm": 1.5875,
        "stickout_mm": 4.0,
        "minimum_diameter_mm": 1.567,
        "support": "none",
    }
    for key, val in changes.items():
        if val is None:
            hold_data.pop(key, None)
        else:
            hold_data[key] = val
    with pytest.raises(CheckError, match=message):
        check(_plan({"lathe_hold": hold_data}))


def test_mandrel_and_backing_plate_holds():
    # Bolt mandrel: Ø9.525 shank gripped in 3-jaw, Ø67.49 disc on nose, Ø7.5 root.
    check(
        _plan(
            {
                "lathe_hold": {
                    "chuck": "chuck_3jaw",
                    "grips": "mandrel",
                    "grip_diameter_mm": 9.525,
                    "stock_diameter_mm": 67.49,
                    "stickout_mm": 21.0,
                    "minimum_diameter_mm": 7.5,
                    "support": "none",
                }
            }
        )
    )
    # Stub mandrel: Ø25.4 body gripped in 3-jaw, smaller Ø15.0 sleeve mounted on Ø10.0 stub.
    check(
        _plan(
            {
                "lathe_hold": {
                    "chuck": "chuck_3jaw",
                    "grips": "mandrel",
                    "grip_diameter_mm": 25.4,
                    "stock_diameter_mm": 15.0,
                    "stickout_mm": 25.0,
                    "minimum_diameter_mm": 10.0,
                    "support": "none",
                }
            }
        )
    )
    # Square backing plate in 4-jaw holding round blank bonded on front face.
    check(
        _plan(
            {
                "lathe_hold": {
                    "chuck": "chuck_4jaw",
                    "grips": "mandrel",
                    "grip_section_mm": [101.6, 101.6],
                    "stock_diameter_mm": 92.57,
                    "stickout_mm": 16.0,
                    "minimum_diameter_mm": 92.57,
                    "support": "none",
                }
            }
        )
    )
    # Mandrel rear clearance checks mandrel shank (20 <= 44.45), not front disc (Ø80).
    check(
        _plan(
            {
                "lathe_hold": {
                    "chuck": "chuck_4jaw",
                    "grips": "mandrel",
                    "grip_diameter_mm": 20.0,
                    "stock_diameter_mm": 80.0,
                    "stickout_mm": 20.0,
                    "minimum_diameter_mm": 20.0,
                    "support": "none",
                    "rear": "chuck",
                }
            }
        )
    )
    # Refusals: cheating minimum_diameter_mm above mandrel grip or above stock,
    # missing grip, square plate in 3-jaw, invalid grips enum, rear mandrel shank over bore.
    for hold_data, message in (
        (
            {
                "chuck": "chuck_3jaw",
                "grips": "mandrel",
                "grip_diameter_mm": 9.525,
                "stock_diameter_mm": 67.49,
                "stickout_mm": 21.0,
                "minimum_diameter_mm": 50.0,
                "support": "none",
            },
            r"minimum_diameter_mm 50 mm exceeds mandrel grip size 9\.525 mm",
        ),
        (
            {
                "chuck": "chuck_3jaw",
                "grips": "mandrel",
                "grip_diameter_mm": 25.4,
                "stock_diameter_mm": 15.0,
                "stickout_mm": 25.0,
                "minimum_diameter_mm": 20.0,
                "support": "none",
            },
            r"minimum_diameter_mm 20 mm exceeds stock size 15 mm",
        ),
        (
            {
                "chuck": "chuck_3jaw",
                "grips": "mandrel",
                "grip_section_mm": [76.2, 76.2],
                "stock_diameter_mm": 67.49,
                "stickout_mm": 16.0,
                "minimum_diameter_mm": 67.49,
                "support": "none",
            },
            r"non-round mandrel grip 76\.2 × 76\.2 mm cannot be held in three_scroll chuck",
        ),
        (
            {
                "chuck": "chuck_3jaw",
                "grips": "mandrel",
                "stock_diameter_mm": 67.49,
                "stickout_mm": 16.0,
                "minimum_diameter_mm": 10.0,
                "support": "none",
            },
            r"grips mandrel requires grip_diameter_mm or grip_section_mm",
        ),
        (
            {
                "chuck": "chuck_4jaw",
                "grips": "mandrel",
                "grip_diameter_mm": 50.0,
                "stock_diameter_mm": 20.0,
                "stickout_mm": 10.0,
                "minimum_diameter_mm": 10.0,
                "support": "none",
                "rear": "chuck",
            },
            r"rear enclosing Ø50 mm exceeds shop\.workholding\.chuck_4jaw through-bore 44\.45 mm",
        ),
        (
            _hold(grips="collet"),
            r"lathe_hold\.grips: expected part, split_bush or mandrel",
        ),
    ):
        with pytest.raises(CheckError, match=message):
            check(_plan({"lathe_hold": hold_data}))


FOUR_JAW_PLAN = """\
shop = "shop.toml"
title = "Square bar test"
part = "T2"
revision = "A"
material = "Brass"
stock = "5 mm square"

[parameters]
flat_mm = 5.0
pack_mm = {pack}

[[tools]]
id = "hss"
description = "HSS bit"

[[setups]]
title = "Face square end"
machine = "Lathe"
machine_kind = "lathe"
machine_ref = "pm-1127vf-lb"
lathe_hold = {{ chuck = "chuck-4jaw-6", stock_section_mm = ["{{{{process.flat_mm}}}}", "{{{{process.flat_mm}}}}"], packing_mm = "{{{{process.pack_mm}}}}", stickout_mm = 12.7, minimum_diameter_mm = "{{{{process.flat_mm}}}}", support = "none", rear = "spindle" }}

[[setups.operations]]
tool = "hss"
instruction = "Face."
"""


@pytest.mark.parametrize(("pack", "code"), [(1.0, 0), (0.4, 2)])
def test_cli_binds_section_and_packing_parameters(tmp_path, capsys, pack, code):
    # examples/shop.toml chuck-4jaw-6 has grip_range_mm = [6.0, 150.0].
    shop = Path(__file__).parents[1] / "examples/shop.toml"
    (tmp_path / "shop.toml").write_bytes(shop.read_bytes())
    plan = tmp_path / "plan.toml"
    plan.write_text(FOUR_JAW_PLAN.format(pack=pack), encoding="utf-8")
    profile = tmp_path / "profile.toml"
    profile.write_text(
        'name = "lathe"\nfeatures = []\nenforce = ["lathe_holding", "machine_capacity"]\n'
    )
    out = tmp_path / "out.html"
    args = ["traveler", str(plan), "--out", str(out), "--profile", str(profile)]
    assert main(args) == code
    assert out.exists() == (code == 0)
    if code:
        assert "5.8 × 5.8 mm (5 × 5 mm with 0.4 mm packing) is outside" in (
            capsys.readouterr().err
        )


def test_operation_turning_support_withdraw_allowed_but_unearned_tailstock_refused():
    # A tailstock setup may withdraw the centre for one chuck_only op (e.g. parting)
    # when at least one other operation uses the setup's tailstock support.
    check(
        _plan(
            {
                "lathe_hold": _hold(stickout_mm=100.0, support="tailstock"),
                "turning_support": {
                    "kind": "tailstock",
                    "chuck_z_mm": 0,
                    "centre_z_mm": 100,
                },
                "operations": [
                    {"cut_kind": "longitudinal_turning"},
                    {
                        "cut_kind": "parting",
                        "turning_support": {"kind": "chuck_only", "chuck_z_mm": 0},
                    },
                ],
            }
        )
    )
    # Setup-level tailstock turning_support cannot mask a setup where every
    # operation overrides turning_support to chuck_only (bypassing stickout_ld_max).
    with pytest.raises(
        CheckError,
        match="lathe_hold\\.support tailstock contradicts operations declaring only turning_support chuck_only",
    ):
        check(
            _plan(
                {
                    "lathe_hold": _hold(stickout_mm=100.0, support="tailstock"),
                    "turning_support": {
                        "kind": "tailstock",
                        "chuck_z_mm": 0,
                        "centre_z_mm": 100,
                    },
                    "operations": [
                        {
                            "cut_kind": "parting",
                            "turning_support": {"kind": "chuck_only", "chuck_z_mm": 0},
                        }
                    ],
                }
            )
        )
    # Without setup-level turning_support, a tailstock setup still passes when at
    # least one operation uses tailstock or follower and another withdraws to chuck_only.
    check(
        _plan(
            {
                "lathe_hold": _hold(stickout_mm=100.0, support="tailstock"),
                "operations": [
                    {
                        "cut_kind": "longitudinal_turning",
                        "turning_support": {
                            "kind": "follower",
                            "side": "leading",
                            "chuck_z_mm": 0,
                            "centre_z_mm": 100,
                            "disengage_z_mm": 20,
                            "offset_mm": 8,
                            "pad_width_mm": 4,
                        },
                    },
                    {
                        "cut_kind": "longitudinal_turning",
                        "turning_support": {
                            "kind": "tailstock",
                            "chuck_z_mm": 0,
                            "centre_z_mm": 100,
                        },
                    },
                    {
                        "cut_kind": "facing",
                        "turning_support": {
                            "kind": "follower",
                            "side": "leading",
                            "chuck_z_mm": 0,
                            "centre_z_mm": 100,
                            "disengage_z_mm": 20,
                            "offset_mm": 8,
                            "pad_width_mm": 4,
                        },
                    },
                    {
                        "cut_kind": "boring",
                        "turning_support": {"kind": "chuck_only", "chuck_z_mm": 0},
                    },
                ],
            }
        )
    )
    # A steady rest supports the OD and does not block internal boring.
    check(
        _plan(
            {
                "lathe_hold": _hold(stickout_mm=100.0, support="steady_rest"),
                "operations": [{"cut_kind": "boring"}],
            }
        )
    )
    # Claiming tailstock/steady_rest while every operation declaring turning_support
    # is chuck_only (and no setup turning_support) refuses.
    for support in ("tailstock", "steady_rest"):
        with pytest.raises(
            CheckError,
            match=f"lathe_hold\\.support {support} contradicts operations declaring only turning_support chuck_only",
        ):
            check(
                _plan(
                    {
                        "lathe_hold": _hold(stickout_mm=100.0, support=support),
                        "operations": [
                            {
                                "cut_kind": "parting",
                                "turning_support": {
                                    "kind": "chuck_only",
                                    "chuck_z_mm": 0,
                                },
                            }
                        ],
                    }
                )
            )
    # Boring and parting under lathe_hold.support tailstock require an explicit
    # chuck_only operation override, even when setup turning_support is omitted.
    for cut_kind in ("boring", "parting"):
        with pytest.raises(
            CheckError,
            match=f"Op 10: {cut_kind} contradicts lathe_hold\\.support tailstock",
        ):
            check(
                _plan(
                    {
                        "lathe_hold": _hold(stickout_mm=100.0, support="tailstock"),
                        "operations": [{"cut_kind": cut_kind}],
                    }
                )
            )
    # An unsupported setup refuses an operation claiming tailstock or follower support.
    for kind in ("tailstock", "follower"):
        for cut_kind in ("grooving", "facing"):
            with pytest.raises(
                CheckError,
                match=f"Op 10: lathe_hold.support none contradicts operation turning_support.kind {kind}",
            ):
                check(
                    _plan(
                        {
                            "lathe_hold": _hold(support="none"),
                            "operations": [
                                {
                                    "cut_kind": cut_kind,
                                    "turning_support": {"kind": kind, "chuck_z_mm": 0},
                                }
                            ],
                        }
                    )
                )


def test_step_turned_hold_uses_operation_turning_support():
    # Setup omits turning_support; step operation supplies its own chuck_only.
    setup = _step_setup()
    del setup["turning_support"]
    setup["operations"][1]["turning_support"] = {
        "kind": "chuck_only",
        "chuck_z_mm": 0.0,
    }
    check(_plan(setup))

    # Setup omits turning_support and has only non-longitudinal op with op-level
    # chuck_only turning_support: accepted rather than rejected for missing
    # longitudinal op.
    face_only = _step_setup(
        {
            "cut_kind": "facing",
            "tool": "ar",
            "load_diameter_mm": 6.35,
            "turning_support": {"kind": "chuck_only", "chuck_z_mm": 0.0},
        }
    )
    del face_only["turning_support"]
    check(_plan(face_only))

    # Operation overrides chuck_z_mm to 40: a pass 10 -> 27.78 moves toward Z40
    # and passes, while 30.7 -> 12.92 moves away from Z40 and refuses.
    setup = _step_setup()
    setup["operations"][1]["turning_support"] = {
        "kind": "chuck_only",
        "chuck_z_mm": 40.0,
    }
    with pytest.raises(
        CheckError, match="Op 20, cut 'spigot': runs away from the chuck"
    ):
        check(_plan(setup))
    setup["operations"][1]["turning_cuts"][0].update(start_z_mm=10.0, end_z_mm=27.78)
    check(_plan(setup))

    # Step-turned setup with neither setup nor operation turning_support refuses.
    empty_step = _step_setup(
        {"cut_kind": "other", "tool": "ar", "load_diameter_mm": 6.35}
    )
    del empty_step["turning_support"]
    with pytest.raises(CheckError, match="needs turning_support chuck_only"):
        check(_plan(empty_step))

    # Active non-longitudinal cut_kind operations require load_diameter_mm under
    # a step-turned hold even if tool is omitted.
    for cut_kind in ("parting", "grooving", "boring", "facing", "threading"):
        with pytest.raises(CheckError, match="Op 10: missing load_diameter_mm"):
            check(_plan(_step_setup({"cut_kind": cut_kind})))
        with pytest.raises(CheckError, match=r"Op 10: cuts through Ø1\.5 mm"):
            check(_plan(_step_setup({"cut_kind": cut_kind, "load_diameter_mm": 1.5})))
