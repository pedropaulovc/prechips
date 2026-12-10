"""Smoke control plus handbook oracles for the milling/drilling bending screen."""

import copy
import math
import re
from types import SimpleNamespace

import pytest

from prechips import milling, speeds
from prechips.checks import CHECKS, CheckError
from prechips.cli import main
from prechips.milling import (
    cantilever_mm,
    drill_thrust_n,
    milling_force_n,
    overhang_mm,
    pinned_mm,
    section_inertia_mm4,
)
from prechips.turning import LBF_N, TurningError, load_config, table_factor

# The former base-bar Setup 3 (examples/demo-base-bar.toml before the 2026-11-14
# traveler review, which moved the squaring into the vise): the bar stays on
# its Setup 2 blocks, two straps at blank mid-length are the only clamp, and
# the 1/2 in 2-flute end mill (1250 rpm, 6 in/min) runs .04 below the bar:
# .020 in passes make ZERO END, .010 in passes take the right end to length.
# Blank 17.4375 x 5.50 (milled) x .5 in 6061-T6511. Kept as the check's
# positive control.
PLAN = """\
title = "Base bar"
part = "DEMO"
revision = "v48"
material = "6061-T6511"
stock = "Blank"

[[tools]]
id = "em"
description = "1/2 in 2-flute end mill"

[[setups]]
machine_kind = "other"
title = "Square both ends"
machine = "PM-30MV"
beam = {beam}

[[setups.operations]]
speed_kind = "spindle"
tool = "em"
instruction = "Square both ends."
milling_cuts = [
  {{ name = "left end", kind = "side", phase = "finish", material = "aluminum_6061", cutter_dia_mm = 12.7, flutes = 2, axial_doc_mm = {thickness}, radial_woc_mm = 0.508, rpm = 1250, feed_mm_min = 152.4, stations_mm = 0 }},
  {{ name = "right end", kind = "side", phase = "finish", material = "aluminum_6061", cutter_dia_mm = 12.7, flutes = 2, axial_doc_mm = {thickness}, radial_woc_mm = 0.254, rpm = 1250, feed_mm_min = 152.4, stations_mm = 442.9125 }},
]
"""
STRAPS = (
    '{ axis = "x", hold = "cantilever", extent_mm = [0, 442.9125], '
    "clamp_mm = 221.45625, section_mm = { y = 139.7, z = 12.7 } }"
)
# Reviewer's fix: square in the Setup 4 clamping, blank centred in the
# 158.6738 mm jaws, after facing to .47 in (the thinner, worse section).
VISE = (
    '{ axis = "x", hold = "cantilever", extent_mm = [0, 442.9125], '
    "clamp_mm = [142.11935, 300.79315], section_mm = { y = 139.7, z = 11.938 } }"
)
ONLY_MILLING = [
    argument
    for name in ("stock_fit", "setup_diagrams", *CHECKS)
    if name != "milling_deflection"
    for argument in ("--disable-check", name)
]


@pytest.mark.parametrize("profile", ["pro", "hobby"])
def test_base_bar_ends_refuse_on_the_mid_strap_and_pass_in_the_vise(
    tmp_path, capsys, profile
):
    plan = tmp_path / "plan.toml"
    out = tmp_path / "out" / "bar.html"
    command = ["traveler", str(plan), "--profile", profile, "--out", str(out)]

    plan.write_text(PLAN.format(beam=STRAPS, thickness=12.7), encoding="utf-8")
    assert main([*command, *ONLY_MILLING]) == 2
    error = capsys.readouterr().err
    assert "milling_deflection: setup 1 (Square both ends), Op 10, cut 'left end'" in (
        error
    )
    assert "finish limit 0.025 mm" in error
    assert "cantilever 221.456 mm from the clamp edge" in error
    bending = float(re.search(r"estimated bending ([0-9.]+) mm along z", error)[1])
    assert bending == pytest.approx(0.0574, abs=5e-4)
    assert not out.exists()

    plan.write_text(PLAN.format(beam=VISE, thickness=11.938), encoding="utf-8")
    assert main([*command, *ONLY_MILLING]) == 0
    html = out.read_text(encoding="utf-8").lower()
    assert "bending" not in html and "milling_deflection" not in html

    override = tmp_path / "bad.toml"
    override.write_text('[limits]\nrough_mm = "x"\n', encoding="utf-8")
    assert main([*command, *ONLY_MILLING, "--turning-config", str(override)]) == 2
    error = capsys.readouterr().err
    assert "milling_deflection" in error
    assert "--disable-check milling_deflection" in error


def test_beam_formulas_agree_with_their_limiting_cases():
    rigidity = 70300 * 23846.6
    # Case 3 with the load at mid-span is case 2, F*l^3/(48EI).
    assert pinned_mm(30.0, 150.0, 150.0, rigidity) == pytest.approx(
        30.0 * 300.0**3 / (48 * rigidity)
    )
    assert pinned_mm(30.0, 100.0, 200.0, rigidity) == pytest.approx(
        pinned_mm(30.0, 200.0, 100.0, rigidity)
    )
    # Two coincident pins fix the root: case 8 becomes the case 11 cantilever,
    # and any real span lets the support rotate, so the overhang bends more.
    assert overhang_mm(30.0, 120.0, 0.0, rigidity) == pytest.approx(
        cantilever_mm(30.0, 120.0, rigidity)
    )
    assert overhang_mm(30.0, 120.0, 200.0, rigidity) == pytest.approx(
        cantilever_mm(30.0, 120.0, rigidity) * (120.0 + 200.0) / 120.0
    )
    bar = {"y": 139.7, "z": 12.7}
    assert section_inertia_mm4(bar, "z") == pytest.approx(139.7 * 12.7**3 / 12)
    assert section_inertia_mm4(bar, "y") == pytest.approx(12.7 * 139.7**3 / 12)
    assert section_inertia_mm4({"diameter": 10.0}, "y") == pytest.approx(
        math.pi * 10.0**4 / 64
    )


def test_milling_force_matches_the_handbook_power_example():
    # Machinery's Handbook printed pp. 1089-1090: 8 in, 10-tooth face mill,
    # .012 in/tooth, 6 x .125 in cut, Kp .52, C 1.00, W 1.20 uses Pc = 8.0 hp at
    # V = 298.3 fpm, so the mean tangential force is 33000 * 8.0 / 298.3 lbf.
    force = milling_force_n(
        0.52, 1.00, 1.20, 6 * 25.4, 0.125 * 25.4, 0.012 * 25.4, 10, 8 * 25.4
    )
    assert force / LBF_N == pytest.approx(33000 * 8.0 / 298.3, rel=1e-3)
    pairs = load_config(None)["force"]["feed_factors"]
    assert table_factor(0.012, pairs, "feed", "in/tooth", "feed-factor") == 1.00


def test_drill_thrust_matches_the_handbook_example_with_packaged_tables():
    # Printed pp. 1091-1092: standard 7/8 in drill, 200 Bhn steel, .008 in/rev,
    # W 1.30, T = 2313 lb.
    drilling = load_config(None)["drilling"]
    thrust = drill_thrust_n(
        24000,
        table_factor(0.008, drilling["feed_factors"], "feed", "in/rev", "Ff"),
        table_factor(0.875, drilling["diameter_factors"], "diameter", "in", "FT"),
        drilling["chisel_thrust_b"],
        drilling["chisel_thrust_j"],
        drilling["wear"],
        0.875 * 25.4,
    )
    assert thrust / LBF_N == pytest.approx(2313, abs=1)


def test_a_sixteenth_drill_reads_table_11s_first_row():
    # Table 11's first row is 1/16 in, printed .063: an exact 1/16 drill is in
    # range and takes that row's FT; anything smaller is still refused.
    pairs = load_config(None)["drilling"]["diameter_factors"]
    assert table_factor(0.0625, pairs, "diameter", "in", "FT") == 0.110
    with pytest.raises(TurningError, match="no extrapolation"):
        table_factor(0.0595, pairs, "diameter", "in", "FT")


def test_a_cutter_below_table_11_is_bounded_at_its_first_row():
    # A .062 miniature end mill plunged: FT and the chisel term rise with
    # diameter, so it is checked as a 1/16 in (.0625) drill, never below.
    config = load_config(None)
    brass = ("brass", config["materials"]["brass"])
    small = milling._forces(
        {}, "plunge", brass, config, (1.5748, 3, 0.00762), None, "c"
    )
    sixteenth = milling._forces(
        {}, "plunge", brass, config, (1.5875, 3, 0.00762), None, "c"
    )
    assert small[milling._SPINDLE][0] == pytest.approx(sixteenth[milling._SPINDLE][0])
    assert "bounded at the 0.0625 in table row" in small[milling._SPINDLE][1]
    assert "bounded" not in sixteenth[milling._SPINDLE][1]


def test_gray_iron_cuts_at_its_unit_power_and_drills_on_the_cast_iron_row():
    # Table 3a: gray iron 220-240 HB Kp .91 against medium brass .50; Table 8:
    # cast iron and most brasses share Kd 14,000.
    config = load_config(None)
    iron = ("gray_iron", config["materials"]["gray_iron"])
    brass = ("brass", config["materials"]["brass"])
    cutter = (6.35, 2, 0.0508)
    side = {"axial_doc_mm": 2.54, "radial_woc_mm": 0.635}
    across = [
        milling._forces(side, "side", m, config, cutter, None, "c")["across"][0]
        for m in (iron, brass)
    ]
    assert across[0] / across[1] == pytest.approx(0.91 / 0.50)
    thrust = [
        milling._forces({}, "drill", m, config, cutter, None, "c")[milling._SPINDLE][0]
        for m in (iron, brass)
    ]
    assert thrust[0] == pytest.approx(thrust[1])


# The vise-fix squaring cut on its own, for declaration edge cases.
SETUP = {
    "title": "Square both ends",
    "machine_kind": "other",
    "beam": {
        "axis": "x",
        "hold": "cantilever",
        "extent_mm": [0, 442.9125],
        "clamp_mm": [142.11935, 300.79315],
        "section_mm": {"y": 139.7, "z": 11.938},
    },
    "operations": [
        {
            "tool": "em",
            "speed_kind": "spindle",
            "rpm": 1250,
            "milling_cuts": [
                {
                    "name": "left end",
                    "kind": "side",
                    "phase": "finish",
                    "material": "aluminum_6061",
                    "cutter_dia_mm": 12.7,
                    "flutes": 2,
                    "axial_doc_mm": 11.938,
                    "radial_woc_mm": 0.508,
                    "rpm": 1250,
                    "feed_mm_min": 152.4,
                    "stations_mm": 0,
                }
            ],
        }
    ],
}


SHOP = {
    "workholding": {
        "vise-pm-6": {
            "kind": "vise",
            "jaw_width_mm": 158.6738,
            "jaw_height_mm": 44.9453,
        }
    }
}


def _check(setup: dict, **plan) -> None:
    milling.check(
        SimpleNamespace(data={"setups": [setup], **plan}, shop_data=SHOP),
        load_config(None),
    )


def test_thrust_on_a_seat_or_along_an_upright_beam_passes():
    setup = copy.deepcopy(SETUP)
    _check(setup)
    del setup["operations"][0]["rpm"]
    setup["operations"][0]["milling_cuts"] = [
        {
            "name": "end hole",
            "kind": "drill",
            "phase": "finish",
            "material": "aluminum_6061",
            "cutter_dia_mm": 3.454,
            "flutes": 2,
            "feed_per_tooth_mm": 0.05,
            "stations_mm": 60,
        }
    ]
    # Drilled on a parallel under the hole.
    setup["beam"] = {
        "axis": "x",
        "hold": "solid",
        "extent_mm": [0, 442.9125],
        "seat": "parallel under the hole",
        "seat_mm": [50, 70],
    }
    _check(setup)
    # A part on end in the vise, drilled #29 into its top end.
    setup["beam"] = {
        "axis": "z",
        "hold": "cantilever",
        "extent_mm": [0, 60],
        "clamp_mm": [0, 20],
        "section_mm": {"x": 25.4, "y": 12.7},
    }
    _check(setup)
    # Upright, the thrust is never computed: no drill_kd or table range needed.
    setup["operations"][0]["milling_cuts"][0].update(
        material="bronze", cutter_dia_mm=1.0
    )
    _check(setup)
    # A rough pilot naming its finish cut loads no axis upright: its empty
    # finish_stock_mm compares nothing, but declares no "through" either.
    finish = setup["operations"][0]["milling_cuts"][0]
    pilot = {**finish, "name": "pilot", "phase": "rough", "finish_cut": "end hole"}
    setup["operations"][0]["milling_cuts"] = [pilot | {"finish_stock_mm": {}}, finish]
    _check(setup)


def test_a_traverse_is_judged_at_its_worst_point():
    setup = copy.deepcopy(SETUP)
    setup["beam"].update(clamp_mm=221.45625, section_mm={"y": 139.7, "z": 12.7})
    cut = setup["operations"][0]["milling_cuts"][0]
    cut.update(name="long edge", axial_doc_mm=12.7, stations_mm=221.45625)
    # One station under the mid-length straps reads 0 mm.
    _check(setup)
    del cut["stations_mm"]
    cut["traverse_mm"] = [0, 442.9125]
    with pytest.raises(CheckError, match=r"cantilever 221\.456 mm"):
        _check(setup)
    del setup["beam"]["clamp_mm"]
    setup["beam"].update(hold="between", supports_mm=[0, 400])
    cut.update(traverse_mm=[50, 350], max_deflection_mm=0.01)
    with pytest.raises(CheckError, match="at station 200 mm, pinned span 400 mm"):
        _check(setup)


def _rpm(setup):
    setup["operations"][0]["rpm"] = 2500


def _hold(setup):
    setup["beam"]["hold"] = ["cantilever"]


def _overflow(setup):
    setup["beam"]["extent_mm"] = [-1e200, 442.9125]
    setup["operations"][0]["milling_cuts"][0]["stations_mm"] = -1e200


def _lathe(setup):
    setup["machine_kind"] = "lathe"
    del setup["beam"]
    setup["operations"][0] = {"tool": "em", "beam": "other"}


def _other(setup):
    setup["operations"][0]["beam"] = setup["beam"]
    setup["beam"] = "other"


def _solid_side(setup):
    setup["beam"] = {
        "axis": "x",
        "hold": "solid",
        "extent_mm": [0, 442.9125],
        "seat": "table",
        "seat_mm": [0, 442.9125],
    }


def _huge(setup):
    setup["beam"]["extent_mm"] = [0, 10**400]


def _both(setup):
    setup["operations"][0]["milling_cuts"][0]["traverse_mm"] = [0, 10]


def _upright_plate(setup):
    setup["beam"] = PLATE | {"axis": "z", "section_mm": {"x": 38.1, "y": 2.49}}


def _one_clamp(setup):
    setup["beam"] = PLATE | {"clamps_mm": [152.4]}


def _clamp_off_part(setup):
    setup["beam"] = PLATE | {"clamps_mm": [38.1, 310]}


def _wide_tab_section(setup):
    setup["beam"] = copy.deepcopy(TABBED)
    setup["beam"]["tabs"]["section_mm"] = {"y": 3.0, "z": 0.5}


def _bending(setup):
    # Loaded axes are derived; a declaration could drop the governing one.
    setup["operations"][0]["milling_cuts"][0]["bending"] = "y"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (_rpm, "rpm: 1250 disagrees with the operation's 2500 rpm"),
        (_hold, "beam.hold: expected cantilever, between, solid or plate"),
        (_overflow, "numerical range exceeded"),
        (_lathe, "lathe setups take no beam or milling_cuts"),
        (_other, 'beam "other" is only for setups that cut nothing'),
        (_solid_side, "a solid seat resists only the downward push of a drill"),
        (_huge, "beam.extent_mm: expected a finite number"),
        (_both, "declare stations_mm (points) or traverse_mm"),
        (_bending, "unknown field(s): bending"),
        (_upright_plate, "beam.axis: a plate seats a part lying along x or y"),
        (_one_clamp, "beam.clamps_mm: expected two or more stations"),
        (_clamp_off_part, "beam.clamps_mm: must lie within extent_mm"),
        (_wide_tab_section, "beam.tabs.section_mm: expected { x, z }"),
    ],
)
def test_contradictory_or_out_of_range_declarations_refuse(change, message):
    setup = copy.deepcopy(SETUP)
    change(setup)
    with pytest.raises(CheckError, match=re.escape(message)):
        _check(setup)


def _z_bending(caught) -> float:
    found = re.search(r"estimated bending ([0-9.]+) mm along z", str(caught.value))
    return float(found[1])


def test_a_stated_tool_ratio_or_helix_replaces_the_default_axial_ratio():
    # The strapped end squaring, where the axial force governs.
    setup = copy.deepcopy(SETUP)
    setup["beam"].update(clamp_mm=221.45625, section_mm={"y": 139.7, "z": 12.7})
    cut = setup["operations"][0]["milling_cuts"][0]
    cut["axial_doc_mm"] = 12.7
    with pytest.raises(CheckError, match="× 1, configured axial_ratio") as default:
        _check(setup, tools=[{"id": "em"}])
    with pytest.raises(CheckError, match="tan 30° helix of 'em'") as helix:
        _check(setup, tools=[{"id": "em", "helix_deg": 30}])
    assert _z_bending(helix) == pytest.approx(
        _z_bending(default) * math.tan(math.radians(30)), rel=5e-3
    )
    # A stated ratio wins over the helix: 0.2 × 0.0574 mm passes 0.025 mm.
    _check(setup, tools=[{"id": "em", "helix_deg": 30, "axial_ratio": 0.2}])
    # End teeth push rather than lift: the helix does not apply to an end cut.
    cut["kind"] = "end"
    with pytest.raises(CheckError, match="× 1, configured axial_ratio"):
        _check(setup, tools=[{"id": "em", "helix_deg": 30}])
    with pytest.raises(CheckError, match="helix_deg: expected an angle below 90"):
        _check(setup, tools=[{"id": "em", "helix_deg": 90}])


def test_a_rough_cut_is_judged_per_axis_against_its_declared_finish_stock():
    # Issue #430: the base-bar edge roughed 4.1 mm wide and 7.366 mm deep with
    # the cutter tip below the underside, between straps 392 mm apart; a
    # 0.254 mm finish pass follows.
    rough = {
        "name": "edge rough",
        "kind": "side",
        "phase": "rough",
        "material": "aluminum_6061",
        "cutter_dia_mm": 12.7,
        "flutes": 2,
        "axial_doc_mm": 7.366,
        "radial_woc_mm": 4.1,
        "rpm": 2250,
        "feed_mm_min": 400.05,
        "traverse_mm": [0, 442.9125],
    }
    finish = {**rough, "name": "edge finish", "phase": "finish", "radial_woc_mm": 0.254}
    setup = copy.deepcopy(SETUP)
    setup["beam"] = {
        "axis": "x",
        "hold": "between",
        "extent_mm": [0, 442.9125],
        "supports_mm": [25.4, 417.5125],
        "section_mm": {"y": 139.7, "z": 12.7},
    }
    setup["operations"][0].update(rpm=2250, milling_cuts=[rough, finish])
    with pytest.raises(CheckError, match=r"along z exceeds the rough limit 0\.1 mm"):
        _check(setup)
    rough.update(finish_cut="edge finish", finish_stock_mm={"y": 0.254, "z": "through"})
    _check(setup)
    rough["finish_stock_mm"]["z"] = 0.1
    with pytest.raises(
        CheckError, match="the finish stock 0.1 mm that 'edge finish' leaves along z"
    ):
        _check(setup)
    rough["finish_stock_mm"] = {"y": 0.254}
    with pytest.raises(
        CheckError, match=re.escape("finish_stock_mm: expected { y, z }")
    ):
        _check(setup)
    rough["finish_stock_mm"] = {"y": 0.254, "z": "through"}
    rough["max_deflection_mm"] = 0.01
    with pytest.raises(CheckError, match="along z exceeds the max_deflection_mm 0.01"):
        _check(setup)
    del rough["max_deflection_mm"]
    # Every axis "through" with no max_deflection_mm would compare nothing.
    rough["finish_stock_mm"] = {"y": "through", "z": "through"}
    with pytest.raises(CheckError, match="compares nothing"):
        _check(setup)
    rough["finish_stock_mm"] = {"y": 0.254, "z": "through"}
    setup["operations"][0]["milling_cuts"] = [finish, rough]
    with pytest.raises(CheckError, match="'edge finish' is not the next finish cut"):
        _check(setup)
    setup["operations"][0]["milling_cuts"] = [rough, finish, dict(finish)]
    with pytest.raises(CheckError, match="'edge finish' must name exactly one cut"):
        _check(setup)


HOLD = {
    "vise": "vise-pm-6",
    "across_jaws_mm": 139.7,
    "along_jaws_mm": 442.9125,
    "part_height_mm": 11.938,
    "parallel_height_mm": 34.925,
    "overhang_mm": [142.11935, "rest"],
    "jaw_offset": "centred",
    "fixed_jaw_face": "machined",
    "moving_jaw_face": "machined",
    "moving_jaw_contact": "flat",
}


def test_a_vise_cantilever_clamp_is_the_grip_its_hold_declares():
    setup = copy.deepcopy(SETUP)
    setup["vise_hold"] = dict(HOLD)
    with pytest.raises(CheckError, match="missing vise_left"):
        _check(setup)
    setup["beam"]["vise_left"] = "start"
    _check(setup)
    # Overhang 150 at the jaws' left: 150..308.67 from that end of the part.
    setup["vise_hold"]["overhang_mm"] = [150, "rest"]
    with pytest.raises(CheckError, match=r"vise hold 1 grips 150\.\.308\.674 mm"):
        _check(setup)
    setup["beam"].update(vise_left="end", clamp_mm=[134.2387, 292.9125])
    _check(setup)
    # A machined beam shorter than the held part: the grip is measured from
    # the end whose overhang the hold declares.
    setup["vise_hold"]["overhang_mm"] = ["rest", 150]
    setup["beam"].update(
        vise_left="start", extent_mm=[0, 430], clamp_mm=[121.3262, 280]
    )
    _check(setup)
    # The hold is read only for a start/end link.
    setup["vise_hold"]["vise"] = "no-such-vise"
    setup["beam"]["vise_left"] = "other"
    _check(setup)


def test_an_operation_cantilever_links_only_its_own_hold():
    setup = copy.deepcopy(SETUP)
    setup["vise_hold"] = [dict(HOLD), dict(HOLD, vise="no-such-vise")]
    setup["beam"].update(vise_left="start", vise_hold=1)
    operation = setup["operations"][0]
    # Replaces the setup's beam for its cuts, so it must link too.
    operation["beam"] = copy.deepcopy(SETUP["beam"])
    with pytest.raises(CheckError, match=r"Op 10\.beam: missing vise_left"):
        _check(setup)
    # Hold 2 is broken, but nothing links it.
    operation["beam"].update(vise_left="start", vise_hold=1)
    _check(setup)
    # The linked hold's own fault is reported at its path in the setup.
    operation["beam"]["vise_hold"] = 2
    with pytest.raises(
        CheckError, match=re.escape("(Square both ends).vise_hold[2].vise:")
    ):
        _check(setup)


def test_cuts_take_or_must_match_the_settings_chip_load_and_flutes():
    setup = copy.deepcopy(SETUP)
    operation = setup["operations"][0]
    # As the plan reader carries them from a chip-load shared setting.
    shared = {"chip_load_mm_per_tooth": 0.0254, "flutes": 2}
    printed = speeds.chip_load_feed(shared, operation["rpm"])[1]
    operation.update(shared, feed_mm_min=printed)
    cut = operation["milling_cuts"][0]
    with pytest.raises(CheckError, match="not rpm with feed_mm_min"):
        _check(setup)
    for key in ("rpm", "feed_mm_min", "flutes"):
        del cut[key]
    _check(setup)
    cut["flutes"] = 4
    with pytest.raises(CheckError, match="flutes: 4 disagrees"):
        _check(setup)
    cut.update(flutes=2, feed_per_tooth_mm=0.05)
    with pytest.raises(CheckError, match="feed_per_tooth_mm: 0.05 disagrees"):
        _check(setup)


# A strap-like flat on a fixture plate: 1018 flat 2.49 x 38.1 x 304.8 mm, fully
# backed, pushed against a fence by four edge clamps 76.2 mm apart, cut with a
# 1/8 in 3-flute 30° end mill at .001 in/tooth. Later its 16 mm wide outline
# hangs on four 3 x 0.5 mm tabs across the 3.175 mm slot, one at each clamp.
CLAMPS = [38.1, 114.3, 190.5, 266.7]
PLATE = {
    "axis": "x",
    "hold": "plate",
    "extent_mm": [0, 304.8],
    "seat": "faced sub-plate",
    "seat_mm": [-12.7, 317.5],
    "clamps_mm": CLAMPS,
    "section_mm": {"y": 38.1, "z": 2.49},
}
TABBED = {
    **PLATE,
    "extent_mm": [6.35, 298.45],
    "section_mm": {"y": 16.0, "z": 2.49},
    "tabs": {
        "stations_mm": CLAMPS,
        "section_mm": {"x": 3.0, "z": 0.5},
        "length_mm": 3.175,
    },
}
SLOT = {
    "name": "outline",
    "kind": "slot",
    "phase": "rough",
    "material": "steel_1018",
    "cutter_dia_mm": 3.175,
    "flutes": 3,
    "feed_per_tooth_mm": 0.0254,
    "axial_doc_mm": 0.5,
    "radial_woc_mm": 3.175,
}
SKIM = {
    "name": "skim",
    "kind": "face",
    "phase": "finish",
    "material": "steel_1018",
    "cutter_dia_mm": 50.8,
    "flutes": 2,
    "feed_per_tooth_mm": 0.0508,
    "axial_doc_mm": 0.343,
    "radial_woc_mm": 38.1,
    "traverse_mm": [0, 304.8],
}


def _strap(beam: dict, cut: dict, tool: dict | None = None, **setup) -> None:
    operation = {"tool": "em", "speed_kind": "spindle", "milling_cuts": [cut]}
    _check(
        {
            "title": "Strap",
            "machine_kind": "other",
            "beam": beam,
            "operations": [operation],
            **setup,
        },
        # A key set to None in ``tool`` drops the default.
        tools=[
            {
                key: value
                for key, value in {"id": "em", "helix_deg": 30, **(tool or {})}.items()
                if value is not None
            }
        ],
    )


def _refused(beam: dict, cut: dict, **setup) -> tuple[float, str]:
    """The refusal's estimated bending (mm) and its text."""
    with pytest.raises(CheckError) as caught:
        _strap(beam, cut, **setup)
    text = str(caught.value)
    return float(re.search(r"estimated bending ([0-9.e-]+) mm", text)[1]), text


def test_a_flat_on_a_plate_bends_only_under_lift_and_side_load_between_clamps():
    # The face skim pushes down onto the plate and bends nothing along z;
    # across, its 43.8 N bends the 38.1 mm width 0.001 mm at the blank ends.
    _strap(PLATE, SKIM)
    bending, text = _refused(PLATE, SKIM | {"max_deflection_mm": 1e-9})
    assert "along y" in text and "cross-spindle force 43.8 N" in text
    assert bending == pytest.approx(0.00102, abs=1e-5)
    # A bare seat cannot take that side load, and the plate ends where stated.
    seat = {key: PLATE[key] for key in ("axis", "hold", "extent_mm", "seat", "seat_mm")}
    with pytest.raises(CheckError, match="a solid seat resists only"):
        _strap(seat | {"hold": "solid", "seat_mm": [0, 304.8]}, SKIM)
    with pytest.raises(CheckError, match=r"station 304\.8 mm is off the stated seat"):
        _strap(PLATE | {"seat_mm": [0, 300]}, SKIM)
    # The hub hole's drill thrust goes straight into the plate.
    drill = {"kind": "drill", "phase": "finish", "cutter_dia_mm": 9.921875}
    drill |= {"name": "hub", "material": "steel_1018", "flutes": 2}
    _strap(PLATE, drill | {"feed_per_tooth_mm": 0.05, "stations_mm": 152.4})

    # A .5 mm deep slot pass lifts 26.2 N (45.5 N × tan 30°): 0.0238 mm at
    # mid-span of the 2.49 mm thickness between two clamps, inside 0.10 rough.
    between = SLOT | {"traverse_mm": [38.1, 266.7]}
    _strap(PLATE, between)
    bending, text = _refused(PLATE, between | {"max_deflection_mm": 1e-6})
    assert "pinned span 76.2 mm between clamps at" in text
    assert "load 38.1 mm from the first" in text
    assert "axial force 26.2 N" in text and "I 49.0164 mm^4" in text
    assert bending == pytest.approx(0.0238, abs=1e-4)
    # The full thickness in one pass lifts 131 N and refuses: 0.119 mm.
    bending, text = _refused(PLATE, between | {"axial_doc_mm": 2.49})
    assert "exceeds the rough limit 0.1 mm" in text
    assert bending == pytest.approx(0.119, abs=1e-3)
    # So does the shallow pass run out to the blank end, 38.1 mm past the
    # last clamp: nothing holds the end down.
    bending, text = _refused(PLATE, SLOT | {"traverse_mm": [0, 304.8]})
    assert "overhang 38.1 mm beyond the clamp at" in text
    assert bending == pytest.approx(0.143, abs=1e-3)


def test_a_cut_out_part_is_judged_on_its_tabs_or_refused():
    finish = SLOT | {"kind": "side", "phase": "finish"}
    finish |= {"axial_doc_mm": 2.49, "radial_woc_mm": 0.2}
    # A .2 mm finish pass lifts 8.23 N. Mid-way between tabs the 16 mm part
    # bends 0.0178 mm and the two tabs give 0.0069 mm: 0.0248 of 0.025 mm.
    middle = finish | {"stations_mm": 152.4}
    _strap(TABBED, middle)
    bending, text = _refused(TABBED, middle | {"max_deflection_mm": 1e-6})
    assert "between tabs at 114.3 and 190.5 mm" in text
    assert "0.00694 mm of it the tabs giving" in text
    assert bending == pytest.approx(0.0248, abs=1e-4)
    # The part end, 31.75 mm past the last tab, refuses: 0.100 mm.
    bending, text = _refused(TABBED, finish | {"traverse_mm": [6.35, 298.45]})
    assert "overhang 31.75 mm beyond the tab at 38.1 mm" in text
    assert "exceeds the finish limit 0.025 mm" in text
    assert bending == pytest.approx(0.100, abs=1e-3)
    # Only its tabs hold a cut-out part along its length: they share the
    # cross-spindle force, so that axis is loaded too.
    floor = SLOT | {"kind": "end", "phase": "finish", "axial_doc_mm": 0.1}
    floor |= {"stations_mm": 114.3, "max_deflection_mm": 1e-9}
    bending, text = _refused(TABBED, floor)
    assert "along x" in text and "4 tabs 3.175 mm long sharing the force" in text
    assert bending == pytest.approx(0.000266, abs=1e-6)
    # A tab between clamps hangs the part on an unclamped strip: not judged.
    stray = copy.deepcopy(TABBED)
    stray["tabs"]["stations_mm"] = [38.1, 150.0, 266.7]
    with pytest.raises(CheckError, match="the tab at 150 mm is not at a clamp"):
        _strap(stray, middle)
    # Clamps bear on the blank's margin, which runs past the cut-out part;
    # only the tabs must be on the part.
    wide = copy.deepcopy(TABBED)
    wide["clamps_mm"] = [3.0, 38.1, 114.3, 190.5, 266.7, 302.0]
    _strap(wide, middle)
    wide["clamps_mm"][-1] = 320.0
    with pytest.raises(CheckError, match="clamps_mm: must lie within seat_mm"):
        _strap(wide, middle)


# The same flat bonded to the plate with double-sided tape, 0.69 MPa in shear
# and tension derated to a quarter: 0.1725 MPa.
BONDED = {
    key: value for key, value in PLATE.items() if key not in ("clamps_mm", "section_mm")
}
BONDED["bond"] = {
    "shear_mpa": 0.69,
    "tensile_mpa": 0.69,
    "derating": 0.25,
    "pieces": [
        {"name": "strap", "kind": "part", "area_mm2": 4424.0, "width_mm": 16.0},
        {"name": "waste", "kind": "waste", "area_mm2": 1372.0},
    ],
}


def test_a_bonded_flat_is_judged_on_the_bond_under_every_piece():
    through = SLOT | {"traverse_mm": [6.35, 298.45]}
    # A .17 mm slot level lifts 8.92 N: at the strap's edge 4 × 8.92 N over a
    # 16 × 16 mm patch, 0.139 MPa; a .5 mm level lifts 26.2 N, 0.41 MPa.
    _strap(BONDED, through | {"axial_doc_mm": 0.17})
    with pytest.raises(CheckError) as caught:
        _strap(BONDED, through)
    text = str(caught.value)
    assert "axial force 26.2 N" in text and "lifts 'strap' at its edge" in text
    assert "0.41 MPa (4 × force over 256 mm²)" in text
    assert "derated 0.172 MPa in tension" in text
    # Waste only has to stay on the plate: its whole area resists the lift.
    wide = copy.deepcopy(BONDED)
    wide["bond"]["pieces"][0]["width_mm"] = 38.1
    _strap(wide, through)
    # Every piece takes the cross-spindle force in shear: 64.4 N on 200 mm².
    small = copy.deepcopy(wide)
    small["bond"]["pieces"][1]["area_mm2"] = 200.0
    with pytest.raises(CheckError, match="exceeds the bond under 'waste', 34.5 N"):
        _strap(small, through)
    # A downward push goes into the plate, whatever the bond.
    drill = {"kind": "drill", "phase": "finish", "cutter_dia_mm": 9.921875}
    drill |= {"name": "hub", "material": "steel_1018", "flutes": 2}
    _strap(small, drill | {"feed_per_tooth_mm": 0.05, "stations_mm": 152.4})
    # Nothing bends, so no deflection limit applies.
    with pytest.raises(CheckError, match="max_deflection_mm: a bonded part bends"):
        _strap(BONDED, through | {"max_deflection_mm": 0.01})


def test_a_downcut_or_straight_flute_tool_lifts_no_bonded_piece():
    through = SLOT | {"traverse_mm": [6.35, 298.45]}
    # The .5 mm level that lifts 26.2 N at the strap's edge with an upcut
    # helix (0.41 MPa) pushes the strap down with a downcut: the plate takes it.
    with pytest.raises(CheckError, match="lifts 'strap' at its edge"):
        _strap(BONDED, through, {"axial_direction": "up"})
    _strap(BONDED, through, {"axial_direction": "down"})
    # Straight flutes have no helix force at all.
    straight = {"axial_direction": "none", "helix_deg": None}
    _strap(BONDED, through, straight)
    # The cross-spindle force is unchanged: shear still refuses a small piece.
    small = copy.deepcopy(BONDED)
    small["bond"]["pieces"][1]["area_mm2"] = 200.0
    small["bond"]["pieces"][0]["width_mm"] = 38.1
    for tool in ({"axial_direction": "down"}, straight):
        with pytest.raises(CheckError, match="exceeds the bond under 'waste'"):
            _strap(small, through, tool)
    with pytest.raises(CheckError, match="axial_direction: expected up, down or none"):
        _strap(BONDED, through, {"axial_direction": "left"})
    # Straight flutes cannot also have a helix (here inherited from _strap's
    # helix_deg 30, as a plan tool inherits a shop record's).
    with pytest.raises(CheckError, match="contradicts its helix_deg 30"):
        _strap(BONDED, through, {"axial_direction": "none", "helix_deg": 30})


def test_a_feed_below_the_table_is_checked_at_its_first_row_under_the_makers_load():
    through = SLOT | {"traverse_mm": [6.35, 298.45], "axial_doc_mm": 0.17}
    # .00065 in/tooth: below Table 4's first row, .001 in.
    light = through | {"feed_per_tooth_mm": 0.01651}
    with pytest.raises(CheckError, match="below the feed-factor table's first row"):
        _strap(BONDED, light)
    maker = {
        "maker_chip_load_mm_per_tooth": {"steel_1018": 0.01651},
        "maker_chip_load_source": "the cutter maker's speeds and feeds sheet",
    }
    _strap(BONDED, light, maker)
    # Checked at the first row's force: on a small piece in shear it refuses
    # with the force the .001 in slot gives.
    small = copy.deepcopy(BONDED)
    small["bond"]["pieces"][1]["area_mm2"] = 200.0
    small["bond"]["pieces"][0]["width_mm"] = 38.1
    force = r"cross-spindle force ([0-9.]+) N"
    with pytest.raises(CheckError) as row:
        _strap(small, through | {"axial_doc_mm": 0.5})
    with pytest.raises(CheckError) as caught:
        _strap(small, light | {"axial_doc_mm": 0.5}, maker)
    text = str(caught.value)
    assert re.search(force, text)[1] == re.search(force, str(row.value))[1]
    assert "(bounded at the 0.001 in/tooth table row)" in text
    # Never above the maker's figure, inside the table too.
    with pytest.raises(
        CheckError, match="exceeds the maker's chip load for steel_1018"
    ):
        _strap(BONDED, through, maker)
    # Another material's figure does not cover this cut.
    brass = {**maker, "maker_chip_load_mm_per_tooth": {"brass": 0.01651}}
    with pytest.raises(CheckError, match="below the feed-factor table's first row"):
        _strap(BONDED, light, brass)
    with pytest.raises(CheckError, match="each require the other"):
        _strap(BONDED, light, {**maker, "maker_chip_load_source": None})
    unknown = {**maker, "maker_chip_load_mm_per_tooth": {"unobtainium": 0.01}}
    with pytest.raises(CheckError, match="must name a configured material"):
        _strap(BONDED, light, unknown)


def test_a_downcut_bends_a_clamped_plate_part_only_across_the_spindle():
    between = SLOT | {"traverse_mm": [38.1, 266.7], "max_deflection_mm": 1e-6}
    # Upcut, the slot's 26.2 N lift bends the strap between clamps (along z).
    _bending, text = _refused(PLATE, between)
    assert "along z" in text
    # Downcut, the same force pushes it onto the plate: only the cross-spindle
    # force is left to bend it, along y.
    with pytest.raises(CheckError) as caught:
        _strap(PLATE, between, {"axial_direction": "down"})
    assert "along y" in str(caught.value)
    # On a cantilever the downcut's force bends as much as the upcut's.
    cantilever = {
        "axis": "x",
        "hold": "cantilever",
        "extent_mm": [0, 100],
        "clamp_mm": [0, 20],
        "section_mm": {"y": 16.0, "z": 2.49},
    }
    cut = SLOT | {"stations_mm": 100, "axial_doc_mm": 0.17}
    with pytest.raises(CheckError) as up:
        _strap(cantilever, cut)
    with pytest.raises(CheckError) as down:
        _strap(cantilever, cut, {"axial_direction": "down"})
    bend = r"estimated bending ([0-9.e-]+) mm along z"
    up_bend, down_bend = (
        re.search(bend, str(up.value)),
        re.search(bend, str(down.value)),
    )
    assert up_bend and down_bend and up_bend[1] == down_bend[1]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"clamps_mm": CLAMPS}, "declare clamps_mm .* or bond"),
        ({"section_mm": {"y": 16.0, "z": 2.49}}, "section_mm: a bonded part"),
        ({"tabs": TABBED["tabs"]}, "tabs: a bonded part"),
    ],
)
def test_a_plate_hold_is_clamped_or_bonded_not_both(change, message):
    cut = SLOT | {"stations_mm": 152.4, "axial_doc_mm": 0.17}
    with pytest.raises(CheckError, match=message):
        _strap(BONDED | change, cut)
    unheld = {key: value for key, value in BONDED.items() if key != "bond"}
    with pytest.raises(CheckError, match="declare clamps_mm .* or bond"):
        _strap(unheld, cut)
    loose = copy.deepcopy(BONDED)
    loose["bond"]["derating"] = 1.5
    with pytest.raises(CheckError, match="derating"):
        _strap(loose, cut)


def test_an_accepted_bond_is_judged_on_its_strengths_as_written():
    through = SLOT | {"traverse_mm": [6.35, 298.45]}
    accepted = copy.deepcopy(BONDED)
    del accepted["bond"]["derating"]
    accepted["bond"] |= {"accepted_by": "the shop owner, 2026-01-05"}
    # 0.69 MPa as written: the .5 mm level (0.41 MPa) the derated bond refuses.
    _strap(accepted, through)
    accepted["bond"]["tensile_mpa"] = 0.4
    with pytest.raises(CheckError) as caught:
        _strap(accepted, through)
    text = str(caught.value)
    assert "over the bond's accepted 0.4 MPa in tension" in text
    assert "the accepted strength, not a data-sheet or measured one" in text
    both = copy.deepcopy(accepted)
    both["bond"]["derating"] = 0.25
    neither = copy.deepcopy(BONDED)
    del neither["bond"]["derating"]
    for bad in (both, neither):
        with pytest.raises(CheckError, match="derating .* or accepted_by"):
            _strap(bad, through)
    accepted["bond"]["accepted_by"] = " "
    with pytest.raises(CheckError, match="accepted_by: expected who"):
        _strap(accepted, through)


# The flat's 330.2 mm sub-plate, 76.2 × 6.35 mm 6061, centred in the 158.67 mm
# jaws: 85.76 mm past the left jaw side, 85.77 past the right. In the beam's
# frame the jaws hold 73.06..231.734 mm; the flat's ends hang about 73 mm past.
PLATE_HOLD = dict(
    HOLD,
    grips="plate",
    across_jaws_mm=76.2,
    along_jaws_mm=330.2,
    part_height_mm=6.35,
    parallel_height_mm=25.4,
    overhang_mm=[85.76, "rest"],
)
HANGING = PLATE | {"vise_left": "start", "plate_material": "aluminum_6061"}
# A jack under each plate end, 6.35 mm in from it.
JACKS = [
    {"kind": "jack", "station_mm": -6.35, "rests_on": "table"},
    {"kind": "jack_screw", "station_mm": 311.15, "rests_on": "block"},
]


def test_a_plate_in_a_vise_is_gripped_by_its_plate_not_the_part():
    cut = SLOT | {"stations_mm": 152.4}
    # Clamped to the table: no vise hold to link, and no overhang to support.
    _strap(PLATE, cut, vise_hold="other")
    for key, value in (("vise_hold", 1), ("supports", "none")):
        with pytest.raises(CheckError, match=f"{key}: the setup declares no vise"):
            _strap(PLATE | {key: value}, cut, vise_hold="other")
    with pytest.raises(CheckError, match="vise hold 1 grips the part, but a plate"):
        _strap(PLATE, cut, vise_hold=dict(HOLD))
    # Jaws longer than the plate: nothing hangs past them, nothing to declare.
    within = dict(PLATE_HOLD, along_jaws_mm=150, overhang_mm=[-4, "rest"])
    _strap(PLATE, cut, vise_hold=within)
    _strap(PLATE | {"vise_hold": 2}, cut, vise_hold=[dict(HOLD), within])
    with pytest.raises(CheckError, match="supports: vise hold 1 holds the plate"):
        _strap(PLATE | {"supports": "none"}, cut, vise_hold=within)
    # A cantilever cannot take its clamp from jaws that grip a plate.
    beam = copy.deepcopy(SETUP["beam"]) | {"vise_left": "start"}
    with pytest.raises(CheckError, match="vise hold 1 grips a plate, not this part"):
        _strap(beam, cut, vise_hold=within)


def test_a_plate_hanging_past_the_jaws_bends_unless_supported_under_it():
    hold = {"vise_hold": dict(PLATE_HOLD)}
    # The overhang must be declared: which seat end is at the left jaw, the
    # plate's material and what stands under it, if anything.
    with pytest.raises(CheckError, match="plate hangs 85.76 and 85.7662 mm past"):
        _strap(PLATE, SKIM, **hold)
    for bad, message in (
        ({"vise_left": "other"}, 'vise_left: expected "start" or "end"'),
        ({"plate_material": "unobtainium"}, "plate_material: 'unobtainium' must"),
        ({"seat_mm": [0, 317.5]}, "the plate 0..317.5 mm is 317.5 mm long"),
        ({"supports": []}, 'supports: expected support tables, or "none"'),
    ):
        with pytest.raises(CheckError, match=re.escape(message)):
            _strap(HANGING | {"supports": "none"} | bad, SKIM, **hold)

    # Unsupported, the finish face skim's 31 N downward push at the flat's
    # right end bends the 6.35 mm plate 0.0353 mm, over the 0.025 mm finish
    # limit, though the flat itself, seated on the plate, bends nothing.
    with pytest.raises(CheckError) as caught:
        _strap(HANGING | {"supports": "none"}, SKIM, **hold)
    text = str(caught.value)
    assert "exceeds the finish limit 0.025 mm at station 304.8 mm" in text
    assert "seated on faced sub-plate, plus the plate" in text
    assert "cantilever 73.0662 mm from the jaw side at 231.734 mm" in text
    push = float(re.search(r"axial force ([0-9.]+) N", text)[1])
    rigidity = 70.3e3 * section_inertia_mm4({"y": 76.2, "z": 6.35}, "z")
    bending = float(re.search(r"estimated bending ([0-9.]+) mm", text)[1])
    assert bending == pytest.approx(cantilever_mm(push, 73.0662, rigidity), rel=1e-2)
    assert bending == pytest.approx(0.0353, abs=5e-4)

    # A jack under each plate end carries the push, and the skim passes.
    # Pinned from the jaw side to the jack, a drill's thrust at the flat's
    # end (its only load, along z) bends the plate as that span.
    supported = HANGING | {"supports": JACKS}
    _strap(supported, SKIM, **hold)
    drill = {"name": "end hole", "kind": "drill", "phase": "finish"}
    drill |= {"material": "steel_1018", "cutter_dia_mm": 9.921875, "flutes": 2}
    drill |= {"feed_per_tooth_mm": 0.05, "stations_mm": 0}
    with pytest.raises(CheckError, match="exceeds the rough limit"):
        _strap(HANGING | {"supports": "none"}, drill | {"phase": "rough"}, **hold)
    bending, text = _refused(supported, drill | {"max_deflection_mm": 1e-9}, **hold)
    assert "pinned span 79.41 mm between the jaw side at 73.06 mm and the support" in (
        text
    )
    thrust = float(re.search(r"drill thrust ([0-9.e+]+) N", text)[1])
    assert bending == pytest.approx(pinned_mm(thrust, 73.06, 6.35, rigidity), rel=1e-2)
    # A jack only pushes up: the slot's helix lift bends the bare cantilever
    # all the same, here 34.96 mm past the jaw at a clamp, where the flat
    # itself does not bend.
    lift = SLOT | {"stations_mm": 38.1, "max_deflection_mm": 1e-9}
    alone, _ = _refused(HANGING | {"supports": "none"}, lift, **hold)
    propped, text = _refused(supported, lift, **hold)
    assert propped == alone and "cantilever 34.96 mm from the jaw side" in text

    # A support stands under the plate's overhang, never off the plate or
    # between the jaws.
    for station, message in (
        (320, "the support at 320 mm is off the plate -12.7..317.5 mm"),
        (100, "the support at 100 mm is between the jaws 73.06..231.734 mm"),
    ):
        jacks = [JACKS[0] | {"station_mm": station}]
        with pytest.raises(CheckError, match=re.escape(message)):
            _strap(HANGING | {"supports": jacks}, SKIM, **hold)
    for bad, message in (
        ({"kind": "clamp"}, "kind: expected jack, jack_screw, stand, other"),
        ({"rests_on": "air"}, "rests_on: expected table, block, other"),
    ):
        with pytest.raises(CheckError, match=re.escape(message)):
            _strap(HANGING | {"supports": [JACKS[0] | bad]}, SKIM, **hold)
    # Two supports at one station would make a zero span.
    twice = [JACKS[0], JACKS[0] | {"kind": "stand"}]
    with pytest.raises(CheckError, match="two supports at -6.35 mm"):
        _strap(HANGING | {"supports": twice}, SKIM, **hold)
    # Overhangs that put the jaws off the plate are refused, not inverted.
    off = dict(PLATE_HOLD, overhang_mm=[400, "rest"])
    with pytest.raises(CheckError, match="put the jaws off the plate"):
        _strap(HANGING | {"supports": "none"}, SKIM, vise_hold=off)


def test_a_bonded_part_rides_on_a_hanging_plate():
    hanging = BONDED | {"vise_left": "start", "plate_material": "aluminum_6061"}
    hold = {"vise_hold": dict(PLATE_HOLD)}
    with pytest.raises(CheckError) as caught:
        _strap(hanging | {"supports": "none"}, SKIM, **hold)
    assert "bonded to the faced sub-plate, plus the plate" in str(caught.value)
    _strap(hanging | {"supports": JACKS}, SKIM, **hold)
    # Between the jaws the bond alone is judged, as before.
    _strap(hanging | {"supports": "none"}, SKIM | {"traverse_mm": [80, 220]}, **hold)
    # There a deflection limit compares nothing and is refused; past the jaws
    # it tightens the plate's.
    tight = SKIM | {"max_deflection_mm": 1e-9}
    with pytest.raises(CheckError, match="a bonded part bends nothing"):
        _strap(
            hanging | {"supports": JACKS}, tight | {"traverse_mm": [80, 220]}, **hold
        )
    with pytest.raises(CheckError, match="exceeds the finish limit 1e-09 mm"):
        _strap(hanging | {"supports": JACKS}, tight, **hold)


def test_supports_under_a_cantilever_carry_only_its_downward_push():
    setup = copy.deepcopy(SETUP)
    setup["beam"].update(clamp_mm=[142.11935, 300.79315])
    drill = setup["operations"][0]["milling_cuts"][0] | {"max_deflection_mm": 1e-9}
    drill |= {"name": "hole", "kind": "drill", "stations_mm": 60}
    drill |= {"cutter_dia_mm": 3.454, "feed_per_tooth_mm": 0.05}
    for key in ("axial_doc_mm", "radial_woc_mm", "rpm", "feed_mm_min"):
        drill.pop(key, None)
    setup["operations"][0]["milling_cuts"] = [drill]
    del setup["operations"][0]["rpm"]

    def bending(beam):
        setup["beam"] = beam
        with pytest.raises(CheckError) as caught:
            _check(setup)
        text = str(caught.value)
        return float(re.search(r"estimated bending ([0-9.e-]+) mm", text)[1]), text

    alone, text = bending(dict(setup["beam"]))
    assert "cantilever 82.1193 mm from the clamp edge" in text
    jack = {"kind": "jack", "station_mm": 10, "rests_on": "table"}
    propped, text = bending(setup["beam"] | {"supports": [jack]})
    assert "between the clamp edge at 142.119 mm and the support at 10 mm" in text
    # Pinned 82.12 mm from the clamp edge and 50 mm from the jack, the
    # cantilever's a³ becomes a²b²/(a + b).
    assert propped / alone == pytest.approx(50**2 / (82.11935 * 132.11935), rel=1e-2)
    for station, message in ((-5, "is off the part"), (200, "is inside the clamp")):
        setup["beam"]["supports"] = [jack | {"station_mm": station}]
        with pytest.raises(CheckError, match=f"support at {station} mm {message}"):
            _check(setup)
    # A side cut's helix lift bends the bare cantilever: the jack only pushes up.
    side = SETUP["operations"][0]["milling_cuts"][0] | {"stations_mm": 60}
    setup["operations"][0] = copy.deepcopy(SETUP["operations"][0])
    setup["operations"][0]["milling_cuts"] = [side | {"max_deflection_mm": 1e-9}]
    beam = dict(SETUP["beam"], clamp_mm=[142.11935, 300.79315])
    assert bending(beam | {"supports": [jack]}) == bending(beam)


def test_fixture_and_hex_corner_vise_holds_link_in_milling():
    cut = SLOT | {"stations_mm": 152.4}
    fixture = dict(
        HOLD,
        grips="fixture",
        across_jaws_mm=38.1,
        along_jaws_mm=50.8,
        part_height_mm=38.1,
        parallel_height_mm=12.7,
        overhang_mm=[-53.94, "rest"],
    )
    # A plate hold refuses a fixture-in-vise hold.
    with pytest.raises(CheckError, match="vise hold 1 grips a fixture, but a plate"):
        _strap(PLATE, cut, vise_hold=fixture)
    # A cantilever cannot take its clamp from jaws that grip a fixture; it must
    # declare vise_left = "other" (e.g. rod cantilevered out of a V-block).
    cantilever = copy.deepcopy(SETUP["beam"])
    with pytest.raises(
        CheckError,
        match='vise hold 1 grips a fixture, not this part; declare vise_left = "other"',
    ):
        _strap(cantilever | {"vise_left": "start"}, cut, vise_hold=fixture)
    _strap(cantilever | {"vise_left": "other"}, cut, vise_hold=fixture)
    # A solid seat in a fixture-in-vise hold (e.g. rim between 1-2-3 blocks) passes.
    solid = {
        "axis": "x",
        "hold": "solid",
        "extent_mm": [0, 100],
        "seat": "rim on the vise bed between setup blocks",
        "seat_mm": [0, 100],
    }
    drill = {
        "name": "radial hole",
        "kind": "drill",
        "phase": "rough",
        "material": "steel_1018",
        "cutter_dia_mm": 2.0,
        "flutes": 2,
        "feed_per_tooth_mm": 0.02,
        "stations_mm": 50,
    }
    _strap(solid, drill, vise_hold=fixture)
    # A hex bar seated corner-up on parallels still grips the part: a cantilever
    # along the jaws links its clamp to the vise hold as usual.
    hex_hold = dict(
        HOLD,
        seating="hex_corner",
        across_jaws_mm=11.1125,
        along_jaws_mm=99.06,
        part_height_mm=12.8316,
        parallel_height_mm=25.4,
        parallel_thickness_mm=3.175,
        overhang_mm=[12.7, "rest"],
        jaw_offset="balanced",
        balance="spacer",
        fixed_jaw_face="as_bought",
        moving_jaw_face="as_bought",
    )
    hex_beam = {
        "axis": "x",
        "hold": "cantilever",
        "extent_mm": [0, 99.06],
        "clamp_mm": [12.7, 99.06],
        "section_mm": {"diameter": 11.1125},
        "vise_left": "start",
    }
    _strap(hex_beam, drill | {"stations_mm": 12.446}, vise_hold=hex_hold)
    with pytest.raises(CheckError, match=r"vise hold 1 grips 12\.7\.\.99\.06 mm"):
        _strap(
            hex_beam | {"clamp_mm": [20.0, 99.06]},
            drill | {"stations_mm": 12.446},
            vise_hold=hex_hold,
        )


# A 50 mm upright square bar standing on 25.4 mm parallels in the 44.9453 mm
# vise jaws: grip depth is 44.9453 - 25.4 = 19.5453 mm.
UPRIGHT_HOLD = dict(
    HOLD,
    across_jaws_mm=25.4,
    along_jaws_mm=25.4,
    part_height_mm=50.0,
    parallel_height_mm=25.4,
    overhang_mm=[-66.6369, "rest"],
)
UPRIGHT_BEAM = {
    "axis": "z",
    "hold": "cantilever",
    "extent_mm": [0, 50.0],
    "clamp_mm": [0, 19.5453],
    "section_mm": {"x": 25.4, "y": 25.4},
}


def _upright_setup(beam: dict | None = None, **setup) -> dict:
    return {
        "title": "Upright end",
        "machine_kind": "other",
        "beam": copy.deepcopy(UPRIGHT_BEAM if beam is None else beam),
        "operations": [
            {
                "tool": "em",
                "speed_kind": "spindle",
                "milling_cuts": [
                    {
                        "name": "end face",
                        "kind": "end",
                        "phase": "finish",
                        "material": "aluminum_6061",
                        "cutter_dia_mm": 12.7,
                        "flutes": 2,
                        "axial_doc_mm": 0.254,
                        "radial_woc_mm": 6.35,
                        "feed_per_tooth_mm": 0.0508,
                        "stations_mm": 50.0,
                    }
                ],
            }
        ],
        **setup,
    }


def test_an_upright_vise_cantilever_links_its_clamp_to_the_holds_grip_depth():
    # Full grip depth passes with vise_left omitted or "other".
    _check(_upright_setup(vise_hold=dict(UPRIGHT_HOLD)))
    _check(
        _upright_setup(
            UPRIGHT_BEAM | {"vise_left": "other"}, vise_hold=dict(UPRIGHT_HOLD)
        )
    )
    # Rounding slack (within 0.01 mm) passes; beyond it refuses.
    _check(
        _upright_setup(
            UPRIGHT_BEAM | {"clamp_mm": [0, 19.55]}, vise_hold=dict(UPRIGHT_HOLD)
        )
    )
    with pytest.raises(
        CheckError,
        match=(
            r"clamp_mm: 0\.\.20 mm reaches past vise hold 1's grip 0\.\.19\.5453 mm "
            r"\(jaw height 44\.9453 mm less parallels 25\.4 mm = 19\.5453 mm\)"
        ),
    ):
        _check(
            _upright_setup(
                UPRIGHT_BEAM | {"clamp_mm": [0, 20.0]}, vise_hold=dict(UPRIGHT_HOLD)
            )
        )
    # Even with vise_left = "other", an upright clamp cannot reach above the jaw top.
    with pytest.raises(CheckError, match=r"reaches past vise hold 1's grip"):
        _check(
            _upright_setup(
                UPRIGHT_BEAM | {"clamp_mm": [0, 20.0], "vise_left": "other"},
                vise_hold=dict(UPRIGHT_HOLD),
            )
        )
    # A scalar clamp station above the jaw top refuses too.
    with pytest.raises(CheckError, match=r"clamp_mm: 22\.\.22 mm reaches past"):
        _check(
            _upright_setup(
                UPRIGHT_BEAM | {"clamp_mm": 22.0}, vise_hold=dict(UPRIGHT_HOLD)
            )
        )
    # Partial-height upright clamp (e.g. a raised boss on a stepped part sitting
    # directly on the vise bed with parallel_height_mm = 0) passes inside [0, grip].
    bed_hold = dict(UPRIGHT_HOLD, part_height_mm=94.742, parallel_height_mm=0.0)
    stepped = _upright_setup(
        {
            "axis": "z",
            "hold": "cantilever",
            "extent_mm": [0, 94.742],
            "clamp_mm": [2.6924, 24.5364],
            "section_mm": {"diameter": 25.4},
        },
        vise_hold=bed_hold,
    )
    stepped["operations"][0]["milling_cuts"][0]["stations_mm"] = 94.742
    _check(stepped)
    stepped["beam"]["clamp_mm"] = [2.6924, 46.0]
    with pytest.raises(
        CheckError, match=r"reaches past vise hold 1's grip 0\.\.44\.9453"
    ):
        _check(stepped)
    # Shifted coordinate origin (e.g. Z0 at the cut face, bottom at -50) works
    # relative to extent_mm[0] and refuses an inflated clamp.
    shifted = _upright_setup(
        UPRIGHT_BEAM | {"extent_mm": [-50.0, 0.0], "clamp_mm": [-50.0, -30.4547]},
        vise_hold=dict(UPRIGHT_HOLD),
    )
    shifted["operations"][0]["milling_cuts"][0]["stations_mm"] = 0.0
    _check(shifted)
    shifted["beam"]["clamp_mm"] = [-50.0, -25.0]
    with pytest.raises(
        CheckError,
        match=r"clamp_mm: -50\.\.-25 mm reaches past vise hold 1's grip -50\.\.-30\.4547",
    ):
        _check(shifted)


def test_upright_vise_beam_bounds_part_height_parallels_and_linkage():
    # Short upright part wholly inside the jaws passes; exceeding part_height refuses.
    short_hold = dict(UPRIGHT_HOLD, part_height_mm=12.0)
    short_setup = _upright_setup(
        UPRIGHT_BEAM | {"extent_mm": [0, 12.0], "clamp_mm": [0, 12.0]},
        vise_hold=short_hold,
    )
    short_setup["operations"][0]["milling_cuts"][0]["stations_mm"] = 12.0
    _check(short_setup)
    # Machined-shorter beam on a taller hold passes.
    _check(copy.deepcopy(short_setup) | {"vise_hold": dict(UPRIGHT_HOLD)})
    # Extent taller than part_height_mm refuses even when within jaw height.
    tall_setup = _upright_setup(
        UPRIGHT_BEAM | {"extent_mm": [0, 15.0], "clamp_mm": [0, 15.0]},
        vise_hold=short_hold,
    )
    tall_setup["operations"][0]["milling_cuts"][0]["stations_mm"] = 15.0
    with pytest.raises(
        CheckError, match="15 mm tall, taller than vise hold 1's 12 mm part height"
    ):
        _check(tall_setup)
    # Clamp outside [0, part_height] (below 0 or above extent top) refuses.
    for bad_clamp in ([-1.0, 15.0], [0.0, 55.0]):
        with pytest.raises(CheckError, match="clamp_mm: must lie within extent_mm"):
            _check(
                _upright_setup(
                    UPRIGHT_BEAM | {"clamp_mm": bad_clamp},
                    vise_hold=dict(UPRIGHT_HOLD),
                )
            )
    # Parallels at or above jaw height refuse at the hold's path.
    with pytest.raises(
        CheckError,
        match=re.escape(
            "(Upright end).vise_hold: parallels 44.9453 mm are not below "
            "shop.workholding.vise-pm-6 jaw height 44.9453 mm"
        ),
    ):
        _check(_upright_setup(vise_hold=dict(UPRIGHT_HOLD, parallel_height_mm=44.9453)))
    # A vise record missing jaw_height_mm refuses cleanly.
    no_height_shop = {
        "workholding": {"vise-pm-6": {"kind": "vise", "jaw_width_mm": 158.6738}}
    }
    with pytest.raises(
        CheckError,
        match=re.escape("shop.workholding.vise-pm-6.jaw_height_mm: required"),
    ):
        milling.check(
            SimpleNamespace(
                data={"setups": [_upright_setup(vise_hold=dict(UPRIGHT_HOLD))]},
                shop_data=no_height_shop,
            ),
            load_config(None),
        )
    # vise_left start/end makes no sense on an upright beam.
    for side in ("start", "end"):
        with pytest.raises(
            CheckError, match=r"vise_left: an upright \(z\) beam does not run along"
        ):
            _check(
                _upright_setup(
                    UPRIGHT_BEAM | {"vise_left": side}, vise_hold=dict(UPRIGHT_HOLD)
                )
            )
    # Combining vise_left (even "other") with vise_hold on an upright beam refuses.
    for side in ("other", "start", "end"):
        with pytest.raises(
            CheckError,
            match=r"vise_hold: cannot be combined with vise_left on an upright \(z\) beam",
        ):
            _check(
                _upright_setup(
                    UPRIGHT_BEAM | {"vise_left": side, "vise_hold": 1},
                    vise_hold=dict(UPRIGHT_HOLD),
                )
            )
    # Multi-hold setup requires vise_hold and validates only the linked hold.
    broken = dict(UPRIGHT_HOLD, vise="no-such-vise")
    with pytest.raises(CheckError, match="missing vise_hold, the number of its vise"):
        _check(_upright_setup(vise_hold=[broken, dict(UPRIGHT_HOLD)]))
    _check(
        _upright_setup(
            UPRIGHT_BEAM | {"vise_hold": 2}, vise_hold=[broken, dict(UPRIGHT_HOLD)]
        )
    )
    with pytest.raises(CheckError, match=re.escape("(Upright end).vise_hold[1].vise:")):
        _check(
            _upright_setup(
                UPRIGHT_BEAM | {"vise_hold": 1}, vise_hold=[broken, dict(UPRIGHT_HOLD)]
            )
        )
    # Operation-level upright beam links to its hold too.
    op_setup = _upright_setup(
        UPRIGHT_BEAM | {"vise_hold": 2}, vise_hold=[broken, dict(UPRIGHT_HOLD)]
    )
    op_setup["operations"][0]["beam"] = UPRIGHT_BEAM | {
        "vise_hold": 2,
        "clamp_mm": [0, 30.0],
    }
    with pytest.raises(
        CheckError, match=r"Op 10\.beam\.clamp_mm: 0\.\.30 mm reaches past vise hold 2"
    ):
        _check(op_setup)


def test_upright_vise_exemptions_and_non_upright_beams_unchanged():
    # grips = "plate" and grips = "fixture" hold a plate or fixture, not the upright part: exempt.
    plate_hold = dict(PLATE_HOLD, part_height_mm=6.35, parallel_height_mm=25.4)
    fixture_hold = dict(
        UPRIGHT_HOLD, grips="fixture", part_height_mm=25.4, parallel_height_mm=30.1625
    )
    for exempt_hold in (plate_hold, fixture_hold):
        _check(
            _upright_setup(
                UPRIGHT_BEAM | {"clamp_mm": [0, 40.0]}, vise_hold=exempt_hold
            )
        )
    # In a multi-hold setup, linking a plate or fixture hold exempts; linking the part hold checks.
    for exempt_hold in (plate_hold, fixture_hold):
        _check(
            _upright_setup(
                UPRIGHT_BEAM | {"clamp_mm": [0, 40.0], "vise_hold": 2},
                vise_hold=[dict(UPRIGHT_HOLD), exempt_hold],
            )
        )
    with pytest.raises(CheckError, match=r"reaches past vise hold 1's grip"):
        _check(
            _upright_setup(
                UPRIGHT_BEAM | {"clamp_mm": [0, 40.0], "vise_hold": 1},
                vise_hold=[dict(UPRIGHT_HOLD), plate_hold],
            )
        )
    # hex_corner seating describes a horizontal hex bar on parallel edges, not a
    # flat-seated upright part: refused for grips = "part", exempt for grips = "fixture".
    hex_hold = dict(
        UPRIGHT_HOLD,
        seating="hex_corner",
        across_jaws_mm=11.1125,
        along_jaws_mm=50.0,
        part_height_mm=12.8316,
        parallel_height_mm=25.4,
        parallel_thickness_mm=3.175,
    )
    hex_upright = _upright_setup(
        UPRIGHT_BEAM | {"extent_mm": [0, 12.8316], "clamp_mm": [0, 6.0]},
        vise_hold=hex_hold,
    )
    hex_upright["operations"][0]["milling_cuts"][0]["stations_mm"] = 12.8316
    with pytest.raises(
        CheckError,
        match=r"vise hold 1 uses seating = 'hex_corner'; an upright \(z\) cantilever requires flat seating",
    ):
        _check(hex_upright)
    _check(hex_upright | {"vise_hold": hex_hold | {"grips": "fixture"}})
    # vise_hold = "other": no vise link; upright beam passes freely, vise fields refuse.
    _check(_upright_setup(UPRIGHT_BEAM | {"clamp_mm": [0, 40.0]}, vise_hold="other"))
    for key, value in (("vise_left", "other"), ("vise_hold", 1)):
        with pytest.raises(CheckError, match=f"{key}: the setup declares no vise hold"):
            _check(_upright_setup(UPRIGHT_BEAM | {key: value}, vise_hold="other"))
    # Upright solid seat (drill/plunge only) is unaffected by cantilever vise linking.
    solid_upright = _upright_setup(
        {
            "axis": "z",
            "hold": "solid",
            "extent_mm": [0, 9.0],
            "seat": "parallels under the part",
            "seat_mm": [0, 9.0],
        },
        vise_hold=dict(UPRIGHT_HOLD, part_height_mm=9.0, parallel_height_mm=34.925),
    )
    solid_upright["operations"][0]["milling_cuts"] = [
        {
            "name": "bore",
            "kind": "drill",
            "phase": "finish",
            "material": "aluminum_6061",
            "cutter_dia_mm": 6.35,
            "flutes": 2,
            "feed_per_tooth_mm": 0.05,
            "stations_mm": 9.0,
        }
    ]
    _check(solid_upright)
    # Non-upright (horizontal) cantilever behavior is unaffected: vise_hold still
    # requires vise_left start/end, and vise_left = "other" still skips the hold.
    horiz = copy.deepcopy(SETUP)
    horiz["vise_hold"] = dict(HOLD, vise="no-such-vise")
    horiz["beam"]["vise_left"] = "other"
    _check(horiz)
    horiz["beam"]["vise_hold"] = 1
    with pytest.raises(CheckError, match="vise_hold: requires vise_left start or end"):
        _check(horiz)


@pytest.mark.parametrize("kind", ["side", "end", "face", "slot"])
def test_milling_cut_axial_doc_checked_against_tool_flute_length(kind):
    def run(doc, tool=None, *, drop_tool_key=False):
        setup = copy.deepcopy(SETUP)
        # Keep the cut inside the clamp so deflection does not interfere.
        setup["operations"][0]["milling_cuts"][0].update(
            kind=kind,
            axial_doc_mm=doc,
            radial_woc_mm=12.7 if kind == "slot" else 0.508,
            stations_mm=200.0,
        )
        if drop_tool_key:
            del setup["operations"][0]["tool"]
        extra = {"tools": [tool]} if tool is not None else {}
        _check(setup, **extra)

    # Valid reach and exact boundary pass.
    run(10.0, {"id": "em", "flute_length_mm": 12.7})
    run(12.7, {"id": "em", "flute_length_mm": 12.7})
    # Inch arithmetic that overshoots by one ULP (7.620000000000001 vs 7.62).
    run(0.1 * 25.4 + 0.2 * 25.4, {"id": "em", "flute_length_mm": 7.62})
    # Exceeded flute_length_mm refuses.
    with pytest.raises(
        CheckError,
        match=re.escape(
            "setup 1 (Square both ends), Op 10, cut 'left end': "
            "tool 'em' flutes 12.7 mm are shorter than the 15 mm axial cut"
        ),
    ):
        run(15.0, {"id": "em", "flute_length_mm": 12.7})
    # Tool without flute_length_mm and operation without a tool record pass.
    run(15.0, {"id": "em"})
    run(15.0, None)
    run(15.0, None, drop_tool_key=True)


@pytest.mark.parametrize("bad", [0, -5.0, "12", True, 10**400])
def test_invalid_tool_flute_length_refuses_in_milling(bad):
    setup = copy.deepcopy(SETUP)
    with pytest.raises(
        CheckError, match="tool 'em'.flute_length_mm: expected a positive number in mm"
    ):
        _check(setup, tools=[{"id": "em", "flute_length_mm": bad}])


def test_milling_cut_optional_depth_mm_checks_total_reach():
    def milling_setup(cut_updates, *, beam=None):
        setup = copy.deepcopy(SETUP)
        if beam is not None:
            setup["beam"] = beam
        setup["operations"][0]["milling_cuts"][0].update(
            stations_mm=200.0, **cut_updates
        )
        return setup

    em = {"id": "em", "flute_length_mm": 12.7}
    # Multi-level cut: shallow axial_doc_mm within flutes, total depth_mm within or at boundary.
    _check(milling_setup({"axial_doc_mm": 2.0, "depth_mm": 10.0}), tools=[em])
    _check(milling_setup({"axial_doc_mm": 2.0, "depth_mm": 12.7}), tools=[em])
    _check(
        milling_setup({"axial_doc_mm": 2.0, "depth_mm": 0.1 * 25.4 + 0.2 * 25.4}),
        tools=[{"id": "em", "flute_length_mm": 7.62}],
    )
    # Multi-level cut: axial_doc_mm fits, but total depth_mm exceeds flute_length_mm.
    with pytest.raises(
        CheckError,
        match="tool 'em' flutes 12.7 mm are shorter than the 15 mm cut",
    ):
        _check(milling_setup({"axial_doc_mm": 2.0, "depth_mm": 15.0}), tools=[em])
    # Contradictory total depth_mm smaller than single-pass axial_doc_mm refuses.
    with pytest.raises(
        CheckError, match=r"depth_mm: 3 mm is less than axial_doc_mm 5 mm"
    ):
        _check(milling_setup({"axial_doc_mm": 5.0, "depth_mm": 3.0}), tools=[em])
    # Explicit depth_mm refuses if the tool lacks flute_length_mm or no tool record exists.
    with pytest.raises(
        CheckError, match="depth_mm: tool 'em' flute_length_mm is not declared"
    ):
        _check(
            milling_setup({"axial_doc_mm": 2.0, "depth_mm": 10.0}), tools=[{"id": "em"}]
        )
    with pytest.raises(
        CheckError, match="depth_mm: requires a tool declaring flute_length_mm"
    ):
        _check(milling_setup({"axial_doc_mm": 2.0, "depth_mm": 10.0}))
    # Invalid depth_mm values refuse cleanly.
    for bad in (0, -2.0, "10", True, 10**400):
        with pytest.raises(
            CheckError, match="depth_mm: expected a positive number in mm"
        ):
            _check(milling_setup({"axial_doc_mm": 2.0, "depth_mm": bad}), tools=[em])


@pytest.mark.parametrize("kind", ["plunge", "drill"])
def test_thrust_cuts_check_optional_depth_mm_even_on_upright_and_bonded_beams(kind):
    def thrust_cut(depth_mm=None):
        cut = {
            "name": "entry",
            "kind": kind,
            "phase": "finish",
            "material": "aluminum_6061",
            "cutter_dia_mm": 9.525,
            "flutes": 2,
            "feed_per_tooth_mm": 0.05,
            "stations_mm": 50.0,
        }
        if depth_mm is not None:
            cut["depth_mm"] = depth_mm
        return cut

    em = {"id": "em", "flute_length_mm": 12.7}
    # Upright beam (axes == [], early return before _forces) and bonded non-hanging
    # plate (not hangs, early return before deflection) plus solid seat.
    beams = [
        {
            "axis": "z",
            "hold": "cantilever",
            "extent_mm": [0, 50.0],
            "clamp_mm": [0, 20.0],
            "section_mm": {"x": 25.4, "y": 25.4},
        },
        BONDED,
        {
            "axis": "x",
            "hold": "solid",
            "extent_mm": [0, 100.0],
            "seat": "parallels",
            "seat_mm": [0, 100.0],
        },
    ]
    for beam in beams:
        setup = {
            "title": "Thrust reach",
            "machine_kind": "other",
            "beam": beam,
            "operations": [
                {"tool": "em", "speed_kind": "spindle", "milling_cuts": [thrust_cut()]}
            ],
        }
        # Without depth_mm, thrust cuts do not refuse even when flutes are declared.
        _check(setup, tools=[{"id": "em", "flute_length_mm": 2.0}])
        # Valid and exact boundary depth_mm pass.
        setup["operations"][0]["milling_cuts"] = [thrust_cut(10.0)]
        _check(setup, tools=[em])
        setup["operations"][0]["milling_cuts"] = [thrust_cut(12.7)]
        _check(setup, tools=[em])
        # Exceeded depth_mm refuses.
        setup["operations"][0]["milling_cuts"] = [thrust_cut(15.0)]
        with pytest.raises(
            CheckError,
            match="tool 'em' flutes 12.7 mm are shorter than the 15 mm cut",
        ):
            _check(setup, tools=[em])


def test_cli_milling_flute_length_from_shop_and_local_tool(tmp_path, capsys):
    (tmp_path / "shop.toml").write_text(
        "[tools.em-short]\n"
        'description = "1/2 in 2-flute stub end mill"\n'
        "diameter_mm = 12.7\n"
        "flute_length_mm = 12.7\n",
        encoding="utf-8",
    )
    template = (
        'title = "Mill reach"\npart = "DEMO"\nrevision = "v1"\n'
        'material = "6061-T6511"\nstock = "Blank"\n{shop_line}'
        "[[tools]]\n{tool_body}\n"
        '[[setups]]\nmachine_kind = "other"\ntitle = "Square end"\nmachine = "PM-30MV"\n'
        "beam = {beam}\n"
        '[[setups.operations]]\nspeed_kind = "spindle"\ntool = "em"\n'
        'instruction = "Mill."\n'
        "milling_cuts = [\n"
        '  {{ name = "end", kind = "side", phase = "finish", material = "aluminum_6061", '
        "cutter_dia_mm = 12.7, flutes = 2, axial_doc_mm = {doc}, radial_woc_mm = 0.508, "
        "{depth_part}rpm = 1250, feed_mm_min = 152.4, stations_mm = 200 }},\n"
        "]\n"
    )
    plan = tmp_path / "plan.toml"
    out = tmp_path / "out.html"
    command = ["traveler", str(plan), "--out", str(out), *ONLY_MILLING]

    # Shop tool record with flute_length_mm passes at exact boundary.
    plan.write_text(
        template.format(
            shop_line='shop = "shop.toml"\n',
            tool_body='id = "em"\nref = "em-short"\n',
            beam=VISE,
            doc=12.7,
            depth_part="",
        ),
        encoding="utf-8",
    )
    assert main(command) == 0
    assert out.exists()

    # Shop tool record refuses when axial_doc_mm exceeds flute_length_mm.
    out.unlink()
    plan.write_text(
        template.format(
            shop_line='shop = "shop.toml"\n',
            tool_body='id = "em"\nref = "em-short"\n',
            beam=VISE,
            doc=15.0,
            depth_part="",
        ),
        encoding="utf-8",
    )
    assert main(command) == 2
    error = capsys.readouterr().err
    assert "milling_deflection: setup 1 (Square end), Op 10, cut 'end'" in error
    assert "tool 'em' flutes 12.7 mm are shorter than the 15 mm axial cut" in error
    assert not out.exists()

    # Shop tool record refuses when optional depth_mm exceeds flute_length_mm.
    plan.write_text(
        template.format(
            shop_line='shop = "shop.toml"\n',
            tool_body='id = "em"\nref = "em-short"\n',
            beam=VISE,
            doc=2.0,
            depth_part="depth_mm = 15.0, ",
        ),
        encoding="utf-8",
    )
    assert main(command) == 2
    error = capsys.readouterr().err
    assert "tool 'em' flutes 12.7 mm are shorter than the 15 mm cut" in error
    assert not out.exists()

    # Local tool without a shop tool record (no flute_length_mm) passes.
    plan.write_text(
        template.format(
            shop_line="",
            tool_body='id = "em"\ndescription = "1/2 in 2-flute end mill"\n',
            beam=VISE,
            doc=15.0,
            depth_part="",
        ),
        encoding="utf-8",
    )
    assert main(command) == 0
    assert out.exists()


def _check_with_shop(setup: dict, shop_data: dict, **plan) -> None:
    milling.check(
        SimpleNamespace(data={"setups": [setup], **plan}, shop_data=shop_data),
        load_config(None),
    )


def test_a_bonded_plate_can_reference_a_shop_bond_record():
    through = SLOT | {"traverse_mm": [6.35, 298.45]}
    shop_data = {
        **SHOP,
        "bonds": {
            "blue-tape-ca": {
                "name": "Blue tape + CA",
                "shear_mpa": 0.6,
                "tensile_mpa": 0.6,
                "accepted_by": "the shop",
                "thickness_mm": 0.28,
            },
            "vhb-5906": {
                "shear_mpa": 0.69,
                "tensile_mpa": 0.69,
                "derating": 0.25,
                "thickness_mm": 0.15,
            },
            "weak-accepted": {
                "shear_mpa": 0.6,
                "tensile_mpa": 0.4,
                "accepted_by": "the shop",
            },
            "broken": {"shear_mpa": 0.6, "tensile_mpa": 0.6},
        },
    }
    pieces = copy.deepcopy(BONDED["bond"]["pieces"])
    base = {key: value for key, value in BONDED.items() if key != "bond"}
    tool = [{"id": "em", "helix_deg": 30}]

    def run(beam: dict, cut: dict, **setup) -> None:
        operation = {"tool": "em", "speed_kind": "spindle", "milling_cuts": [cut]}
        _check_with_shop(
            {
                "title": "Strap",
                "machine_kind": "other",
                "beam": beam,
                "operations": [operation],
                **setup,
            },
            shop_data,
            tools=tool,
        )

    # Accepted shop bond passes .5 mm (0.41 MPa < 0.6 MPa) and refuses on weaker tensile.
    run(base | {"bond": {"ref": "blue-tape-ca", "pieces": pieces}}, through)
    with pytest.raises(CheckError) as caught:
        run(base | {"bond": {"ref": "weak-accepted", "pieces": pieces}}, through)
    text = str(caught.value)
    assert "over the bond's accepted 0.4 MPa in tension" in text
    assert "the accepted strength, not a data-sheet or measured one" in text

    # Derated shop bond matches inline derated behavior (0.69 * 0.25 = 0.1725 MPa).
    vhb_beam = base | {"bond": {"ref": "vhb-5906", "pieces": pieces}}
    run(vhb_beam, through | {"axial_doc_mm": 0.17})
    with pytest.raises(CheckError, match="derated 0.172 MPa in tension"):
        run(vhb_beam, through)

    # Operation-level beam override referencing a shop bond works too.
    op_setup = {
        "title": "Strap",
        "machine_kind": "other",
        "beam": base | {"bond": {"ref": "blue-tape-ca", "pieces": pieces}},
        "operations": [
            {
                "tool": "em",
                "speed_kind": "spindle",
                "beam": vhb_beam,
                "milling_cuts": [through],
            }
        ],
    }
    with pytest.raises(CheckError, match="Op 10, cut 'outline'.*derated 0.172 MPa"):
        _check_with_shop(op_setup, shop_data, tools=tool)

    # Hanging plate carrying a shop-bonded part still checks plate overhang bending.
    hanging_ref = base | {
        "vise_left": "start",
        "plate_material": "aluminum_6061",
        "bond": {"ref": "blue-tape-ca", "pieces": pieces},
    }
    with pytest.raises(
        CheckError, match="bonded to the faced sub-plate, plus the plate"
    ):
        run(hanging_ref | {"supports": "none"}, SKIM, vise_hold=dict(PLATE_HOLD))
    run(hanging_ref | {"supports": JACKS}, SKIM, vise_hold=dict(PLATE_HOLD))

    # Inline strength/basis overrides alongside ref are refused.
    for override, name in (
        ({"shear_mpa": 1.0}, "shear_mpa"),
        ({"tensile_mpa": 1.0}, "tensile_mpa"),
        ({"derating": 0.5}, "derating"),
        ({"accepted_by": "someone"}, "accepted_by"),
    ):
        with pytest.raises(
            CheckError, match=re.escape(f"cannot combine ref with {name}")
        ):
            run(
                base | {"bond": {"ref": "blue-tape-ca", "pieces": pieces} | override},
                through,
            )

    # Missing pieces, unknown fields, missing bond ref, or invalid shop bond refuse.
    for bond, message in (
        ({"ref": "blue-tape-ca"}, "missing pieces"),
        (
            {"ref": "blue-tape-ca", "pieces": pieces, "extra": 1},
            "unknown field(s): extra",
        ),
        (
            {"ref": "no-such-bond", "pieces": pieces},
            "beam.bond.ref: unknown shop bonds reference 'no-such-bond'",
        ),
        (
            {"ref": 42, "pieces": pieces},
            "beam.bond.ref: unknown shop bonds reference 42",
        ),
        (
            {"ref": "broken", "pieces": pieces},
            "shop.bonds.broken: declare derating",
        ),
    ):
        with pytest.raises(CheckError, match=re.escape(message)):
            run(base | {"bond": bond}, through)

    # Inline bond without ref remains unchanged.
    _strap(BONDED, through | {"axial_doc_mm": 0.17})


def test_cli_beam_bond_ref_uses_shop_record_without_printing_provenance(
    tmp_path, capsys
):
    (tmp_path / "shop.toml").write_text(
        "[bonds.blue-tape-ca]\n"
        'name = "Blue painter\'s tape + CA"\n'
        "shear_mpa = 0.6\n"
        "tensile_mpa = 0.6\n"
        'accepted_by = "the shop"\n'
        "thickness_mm = 0.28\n",
        encoding="utf-8",
    )
    plan_template = """\
title = "Bonded plate"
part = "DEMO"
revision = "v1"
material = "1018 steel"
stock = "Flat blank"
shop = "shop.toml"

[[tools]]
id = "em"
description = "1/8 in 3-flute 30 deg carbide end mill"
helix_deg = 30

[[setups]]
machine_kind = "other"
title = "Outline on bonded plate"
machine = "PM-30MV"
beam = {{ axis = "x", hold = "plate", extent_mm = [0, 304.8], seat = "sub-plate", seat_mm = [-12.7, 317.5], bond = {{ ref = "{ref}", pieces = [{{ name = "strap", kind = "part", area_mm2 = 4424.0, width_mm = 16.0 }}] }} }}

[[setups.operations]]
speed_kind = "spindle"
tool = "em"
instruction = "Cut outline."
milling_cuts = [
  {{ name = "outline", kind = "slot", phase = "rough", material = "steel_1018", cutter_dia_mm = 3.175, flutes = 3, feed_per_tooth_mm = 0.0254, axial_doc_mm = {doc}, radial_woc_mm = 3.175, traverse_mm = [6.35, 298.45] }},
]
"""
    plan = tmp_path / "plan.toml"
    out = tmp_path / "out.html"
    command = ["traveler", str(plan), "--out", str(out), *ONLY_MILLING]

    plan.write_text(plan_template.format(ref="blue-tape-ca", doc=0.5), encoding="utf-8")
    assert main(command) == 0
    html = out.read_text(encoding="utf-8")
    assert "accepted_by" not in html and "the shop" not in html

    out.unlink()
    plan.write_text(plan_template.format(ref="blue-tape-ca", doc=1.0), encoding="utf-8")
    assert main(command) == 2
    assert "over the bond's accepted 0.6 MPa in tension" in capsys.readouterr().err
    assert not out.exists()

    plan.write_text(plan_template.format(ref="missing-bond", doc=0.5), encoding="utf-8")
    assert main(command) == 2
    assert "unknown shop bonds reference 'missing-bond'" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.parametrize("kind", ["side", "end", "face", "slot"])
def test_milling_reduced_shank_reach_for_stepped_cuts(kind):
    def milling_setup(doc, depth):
        setup = copy.deepcopy(SETUP)
        setup["operations"][0]["milling_cuts"][0].update(
            kind=kind,
            axial_doc_mm=doc,
            radial_woc_mm=12.7 if kind == "slot" else 0.508,
            depth_mm=depth,
            stations_mm=200.0,
        )
        return setup

    necked_em = {
        "id": "em",
        "diameter_mm": 12.7,
        "flute_length_mm": 12.7,
        "shank_diameter_mm": 9.525,
        "reach_mm": 50.8,
    }
    # Multi-step cut deeper than flutes passes when axial_doc_mm <= flutes and depth <= reach.
    _check(milling_setup(6.35, 38.1), tools=[necked_em])
    _check(milling_setup(12.7, 50.8), tools=[necked_em])
    # Exact ULP slack on depth_mm <= reach_mm.
    _check(
        milling_setup(2.0, 0.1 * 25.4 + 0.2 * 25.4),
        tools=[
            {
                "id": "em",
                "diameter_mm": 12.7,
                "flute_length_mm": 6.35,
                "shank_diameter_mm": 9.525,
                "reach_mm": 7.62,
            }
        ],
    )
    # Reduced-shank tool without flute_length_mm still enforces depth_mm <= reach_mm.
    no_flutes = {k: v for k, v in necked_em.items() if k != "flute_length_mm"}
    _check(milling_setup(6.35, 38.1), tools=[no_flutes])

    # Single-pass axial_doc_mm STILL refuses when it exceeds flute_length_mm.
    with pytest.raises(
        CheckError,
        match="tool 'em' flutes 12.7 mm are shorter than the 15 mm axial cut",
    ):
        _check(milling_setup(15.0, 38.1), tools=[necked_em])

    # Total depth_mm exceeding reach_mm refuses.
    with pytest.raises(
        CheckError,
        match="tool 'em' reach 50.8 mm is shorter than the 60 mm cut",
    ):
        _check(milling_setup(6.35, 60.0), tools=[necked_em])

    # Contradictory depth_mm < axial_doc_mm still refuses.
    with pytest.raises(
        CheckError, match=r"depth_mm: 5 mm is less than axial_doc_mm 6\.35 mm"
    ):
        _check(milling_setup(6.35, 5.0), tools=[necked_em])

    # shank_diameter_mm without reach_mm still checks depth_mm against flute_length_mm.
    shank_only = {k: v for k, v in necked_em.items() if k != "reach_mm"}
    with pytest.raises(
        CheckError,
        match="tool 'em' flutes 12.7 mm are shorter than the 38.1 mm cut",
    ):
        _check(milling_setup(6.35, 38.1), tools=[shank_only])


def test_thrust_cuts_plunge_uses_reach_but_drill_always_uses_flutes():
    def thrust_setup(kind, depth_mm):
        return {
            "title": "Thrust reach",
            "machine_kind": "other",
            "beam": {
                "axis": "x",
                "hold": "solid",
                "extent_mm": [0, 100.0],
                "seat": "parallels",
                "seat_mm": [0, 100.0],
            },
            "operations": [
                {
                    "tool": "tool1",
                    "speed_kind": "spindle",
                    "milling_cuts": [
                        {
                            "name": "entry",
                            "kind": kind,
                            "phase": "finish",
                            "material": "aluminum_6061",
                            "cutter_dia_mm": 12.7,
                            "flutes": 2,
                            "feed_per_tooth_mm": 0.05,
                            "stations_mm": 50.0,
                            "depth_mm": depth_mm,
                        }
                    ],
                }
            ],
        }

    reduced = {
        "id": "tool1",
        "diameter_mm": 12.7,
        "flute_length_mm": 25.4,
        "shank_diameter_mm": 9.525,
        "reach_mm": 63.5,
    }
    # Plunge (non-drill) may use validated reduced-shank reach_mm.
    _check(thrust_setup("plunge", 50.0), tools=[reduced])
    with pytest.raises(
        CheckError,
        match="tool 'tool1' reach 63.5 mm is shorter than the 70 mm cut",
    ):
        _check(thrust_setup("plunge", 70.0), tools=[reduced])

    # Drill ALWAYS checks flute_length_mm, never reach_mm.
    _check(thrust_setup("drill", 25.4), tools=[reduced])
    with pytest.raises(
        CheckError,
        match="tool 'tool1' flutes 25.4 mm are shorter than the 40 mm cut",
    ):
        _check(thrust_setup("drill", 40.0), tools=[reduced])

    # Drill with reach_mm and no flute_length_mm still refuses missing flute_length_mm.
    no_flutes = {k: v for k, v in reduced.items() if k != "flute_length_mm"}
    with pytest.raises(
        CheckError, match="depth_mm: tool 'tool1' flute_length_mm is not declared"
    ):
        _check(thrust_setup("drill", 20.0), tools=[no_flutes])


@pytest.mark.parametrize(
    ("tool", "message"),
    [
        (
            {"id": "em", "diameter_mm": 12.7, "reach_mm": 50.8},
            r"tool 'em'\.reach_mm: requires shank_diameter_mm smaller than diameter_mm",
        ),
        (
            {"id": "em", "shank_diameter_mm": 9.525, "reach_mm": 50.8},
            r"tool 'em'\.reach_mm: requires diameter_mm to verify shank_diameter_mm",
        ),
        (
            {
                "id": "em",
                "diameter_mm": 12.7,
                "shank_diameter_mm": 12.7,
                "reach_mm": 50.8,
            },
            (
                r"tool 'em'\.reach_mm: shank_diameter_mm 12\.7 mm must be smaller "
                r"than diameter_mm 12\.7 mm"
            ),
        ),
        (
            {
                "id": "em",
                "diameter_mm": 12.7,
                "shank_diameter_mm": 15.875,
                "reach_mm": 50.8,
            },
            (
                r"tool 'em'\.reach_mm: shank_diameter_mm 15\.875 mm must be smaller "
                r"than diameter_mm 12\.7 mm"
            ),
        ),
        (
            {
                "id": "em",
                "diameter_mm": 12.7,
                "flute_length_mm": 25.4,
                "shank_diameter_mm": 9.525,
                "reach_mm": 20.0,
            },
            r"tool 'em'\.reach_mm: 20 mm is shorter than flute_length_mm 25\.4 mm",
        ),
        (
            {"id": "em", "shank_diameter_mm": -1.0},
            r"tool 'em'\.shank_diameter_mm: expected a positive number in mm",
        ),
        (
            {
                "id": "em",
                "diameter_mm": 12.7,
                "shank_diameter_mm": 9.525,
                "reach_mm": float("nan"),
            },
            r"tool 'em'\.reach_mm: expected a positive number in mm",
        ),
        (
            {
                "id": "em",
                "diameter_mm": True,
                "shank_diameter_mm": 9.525,
                "reach_mm": 50.8,
            },
            r"tool 'em'\.diameter_mm: expected a positive number in mm",
        ),
    ],
)
def test_invalid_reduced_shank_tool_refuses_in_milling(tool, message):
    setup = copy.deepcopy(SETUP)
    with pytest.raises(CheckError, match=message):
        _check(setup, tools=[tool])


def test_cli_milling_reduced_shank_reach_from_shop_and_override(tmp_path, capsys):
    (tmp_path / "shop.toml").write_text(
        "[tools.em-necked]\n"
        'description = "1/2 in 2-flute reduced-shank end mill"\n'
        "diameter_mm = 12.7\n"
        "flute_length_mm = 12.7\n"
        "shank_diameter_mm = 9.525\n"
        "reach_mm = 50.8\n",
        encoding="utf-8",
    )
    template = (
        'title = "Stepped pocket"\npart = "DEMO"\nrevision = "v1"\n'
        'material = "6061-T6511"\nstock = "Blank"\nshop = "shop.toml"\n'
        "{params}"
        "[[tools]]\n{tool_body}\n"
        '[[setups]]\nmachine_kind = "other"\ntitle = "Deep pocket"\nmachine = "PM-30MV"\n'
        "beam = {beam}\n"
        '[[setups.operations]]\nspeed_kind = "spindle"\ntool = "em"\n'
        'instruction = "Mill stepped pocket."\n'
        "milling_cuts = [\n"
        '  {{ name = "pocket", kind = "{kind}", phase = "finish", material = "aluminum_6061", '
        "cutter_dia_mm = 12.7, flutes = 2, {doc_woc}"
        "depth_mm = {depth}, rpm = 1250, feed_mm_min = 152.4, stations_mm = 200 }},\n"
        "]\n"
    )
    plan = tmp_path / "plan.toml"
    out = tmp_path / "out.html"
    command = ["traveler", str(plan), "--out", str(out), *ONLY_MILLING]

    # Shop-inherited reduced-shank end mill passes stepped pocket deeper than flutes.
    plan.write_text(
        template.format(
            params="",
            tool_body='id = "em"\nref = "em-necked"\n',
            beam=VISE,
            kind="side",
            doc_woc="axial_doc_mm = 6.35, radial_woc_mm = 0.508, ",
            depth=38.1,
        ),
        encoding="utf-8",
    )
    assert main(command) == 0
    assert out.exists()

    # Single-pass axial_doc_mm > flute_length_mm still refuses.
    out.unlink()
    plan.write_text(
        template.format(
            params="",
            tool_body='id = "em"\nref = "em-necked"\n',
            beam=VISE,
            kind="side",
            doc_woc="axial_doc_mm = 15.0, radial_woc_mm = 0.508, ",
            depth=38.1,
        ),
        encoding="utf-8",
    )
    assert main(command) == 2
    assert (
        "tool 'em' flutes 12.7 mm are shorter than the 15 mm axial cut"
        in capsys.readouterr().err
    )
    assert not out.exists()

    # Plan-level reach_mm override via {{process.*}} binding refuses when exceeded.
    plan.write_text(
        template.format(
            params="[parameters]\nchoked_reach_mm = 30.0\n",
            tool_body=(
                'id = "em"\nref = "em-necked"\n'
                'reach_mm = "{{process.choked_reach_mm}}"\n'
            ),
            beam=VISE,
            kind="side",
            doc_woc="axial_doc_mm = 6.35, radial_woc_mm = 0.508, ",
            depth=38.1,
        ),
        encoding="utf-8",
    )
    assert main(command) == 2
    assert (
        "tool 'em' reach 30 mm is shorter than the 38.1 mm cut"
        in capsys.readouterr().err
    )
    assert not out.exists()

    # Drill cut still refuses depth_mm > flute_length_mm even with reduced-shank reach_mm.
    plan.write_text(
        template.format(
            params="",
            tool_body='id = "em"\nref = "em-necked"\n',
            beam=VISE,
            kind="drill",
            doc_woc="",
            depth=38.1,
        ),
        encoding="utf-8",
    )
    assert main(command) == 2
    assert (
        "tool 'em' flutes 12.7 mm are shorter than the 38.1 mm cut"
        in capsys.readouterr().err
    )
    assert not out.exists()
