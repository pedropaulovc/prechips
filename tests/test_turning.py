"""Small analytic oracles for the declared longitudinal-turning screen."""

import math
import re
from pathlib import Path

import pytest

from prechips.traveler import LoadedPlan
from prechips.turning import (
    TurningError,
    _bending_factor,
    _follower_factor,
    _stepped_bending,
    check_turning_deflection,
    load_config,
    table_factor,
)


def _cut(**changes):
    cut = {
        "name": "body finish",
        "phase": "finish",
        "start_z_mm": 10.0,
        "end_z_mm": 1.0,
        "start_diameter_mm": 10.508,
        "end_diameter_mm": 10.0,
        "max_radial_doc_mm": 0.254,
        "feed_mm_rev": 0.254,
        "minimum_diameter_mm": 10.0,
    }
    cut.update(changes)
    cut.setdefault("kept_start_z_mm", cut["start_z_mm"])
    cut.setdefault("kept_end_z_mm", cut["end_z_mm"])
    return cut


def _whole(support, start, end):
    return _bending_factor(support, start, end, (start, end))


def _plan(cut=None, support=None):
    return LoadedPlan(
        data={
            "turning_material": "steel_1018",
            "setups": [
                {
                    "title": "RH end",
                    "machine_kind": "lathe",
                    "turning_support": support
                    or {"kind": "chuck_only", "chuck_z_mm": 0},
                    "operations": [
                        {
                            "cut_kind": "longitudinal_turning",
                            "turning_cuts": [cut or _cut()],
                        }
                    ],
                }
            ],
        },
        path=Path("synthetic.toml"),
        cad=None,
        parameters={},
        shop=None,
        shop_data={},
    )


def _oracle_config(tmp_path):
    path = tmp_path / "force.toml"
    path.write_text(
        "[limits]\nfinish_mm=1.0\n"
        "[force]\nradial_ratio=1.0\nfinish_wear=1.0\nrough_wear=1.0\n"
        "feed_factors=[[0.001,1.0],[0.060,1.0]]\n"
        "[materials.steel_1018]\nunit_power_hp_min_per_in3=1.0\n"
        "elastic_modulus_gpa=200.0\n",
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize("sign", [1, -1])
def test_known_load_cantilever_and_midspan(sign):
    # Independent closed forms: 100 N, E=200000 N/mm2, I=1000 mm4.
    force, ei = 100, 200000 * 1000
    factor, z, _ = _whole(
        {"kind": "chuck_only", "chuck_z_mm": 7},
        7 + sign * 100,
        7 + sign * 20,
    )
    assert force * factor / ei == pytest.approx(1 / 6)
    assert z == 7 + sign * 100
    factor, z, _ = _whole(
        {"kind": "tailstock", "chuck_z_mm": 7, "centre_z_mm": 7 + sign * 100},
        7 + sign * 80,
        7 + sign * 20,
    )
    assert force * factor / ei == pytest.approx(1 / 96)
    assert z == 7 + sign * 50


def test_tailstock_uses_actual_cut_position_not_midspan_always():
    support = {"kind": "tailstock", "chuck_z_mm": 0, "centre_z_mm": 100}
    factor, z, _ = _whole(support, 10, 20)
    assert z == 20
    assert factor == pytest.approx(20**2 * 80**2 / 300)
    with pytest.raises(TurningError, match="within.*span"):
        _whole(support, 10, 101)


def _follower(**changes):
    support = {
        "kind": "follower",
        "chuck_z_mm": 0,
        "centre_z_mm": 100,
        "engage_z_mm": 40,
        "offset_mm": 8,
        "pad_width_mm": 4,
    }
    support.update(changes)
    return support


def test_pre_engagement_interior_maximum_is_not_skipped():
    factor, z, state = _whole(_follower(), 90, 10)
    assert z == 50
    assert factor == pytest.approx(100**3 / 48)
    assert state == "before follower engagement"


def test_pre_engagement_boundary_is_checked_on_tailstock():
    factor, z, state = _whole(_follower(engage_z_mm=70), 90, 10)
    assert z == 70
    assert factor == pytest.approx(70**2 * 30**2 / 300)
    assert state == "before follower engagement"


def test_follower_span_is_chuck_to_pad_not_cantilever_gap():
    factor = _follower_factor(90, 8)
    assert factor == pytest.approx(90**2 * 8**2 / (3 * 98))
    assert factor != pytest.approx(8**3 / 3)
    assert _follower_factor(10, 8) < factor


@pytest.mark.parametrize(
    ("support", "start", "end", "message"),
    [
        (_follower(offset_mm=1), 90, 10, "pad band"),
        (_follower(engage_z_mm=85), 90, 10, "pad band"),
        (_follower(), 10, 90, "toward-chuck"),
        (_follower(engage_z_mm=5), 90, 10, "engagement within cut"),
    ],
)
def test_follower_rejects_unearned_support(support, start, end, message):
    with pytest.raises(TurningError, match=message):
        _whole(support, start, end)


def _leading_follower(**changes):
    support = {
        "kind": "follower",
        "side": "leading",
        "chuck_z_mm": 0,
        "centre_z_mm": 100,
        "disengage_z_mm": 20,
        "offset_mm": 8,
        "pad_width_mm": 4,
    }
    support.update(changes)
    return support


def test_trailing_follower_explicit_side_matches_default():
    default = _follower()
    explicit = _follower(side="trailing")
    assert _whole(explicit, 90, 10) == _whole(default, 90, 10)
    assert _bending_factor(explicit, 90, 10, (30, 10)) == _bending_factor(
        default, 90, 10, (30, 10)
    )


@pytest.mark.parametrize("sign", [1, -1])
def test_leading_follower_full_cut_exact_analytic_and_both_z_signs(sign, tmp_path):
    chuck = 7.0
    centre = chuck + sign * 100.0
    start = chuck + sign * 90.0
    end = chuck + sign * 20.0
    support = _leading_follower(
        chuck_z_mm=chuck,
        centre_z_mm=centre,
        disengage_z_mm=end,
        offset_mm=8.0,
        pad_width_mm=4.0,
    )
    # Engaged over the full cut [20, 90]: worst point at x = 20 (r = 80 to centre),
    # never evaluating bare tailstock (20^2*80^2/300 = 8533.33 or midspan 20833.33).
    expected_factor = 80.0**2 * 8.0**2 / (3 * (80.0 + 8.0))
    assert expected_factor < 20.0**2 * 80.0**2 / 300.0
    factor, z, state = _whole(support, start, end)
    assert factor == pytest.approx(expected_factor)
    assert z == pytest.approx(end)
    assert state == "follower engaged"

    # Degenerate point kept range right at d == b still uses engaged support.
    point_factor, point_z, point_state = _bending_factor(
        support, start, end, (end, end)
    )
    assert point_factor == pytest.approx(expected_factor)
    assert point_z == pytest.approx(end)
    assert point_state == "follower engaged"

    # Narrowed kept range [50, 90] peaks at x = 50 (r = 50).
    mid_z = chuck + sign * 50.0
    kept_factor, kept_z, kept_state = _bending_factor(
        support, start, end, (start, mid_z)
    )
    assert kept_factor == pytest.approx(50.0**2 * 8.0**2 / (3 * (50.0 + 8.0)))
    assert kept_z == pytest.approx(mid_z)
    assert kept_state == "follower engaged"

    # End-to-end analytic deflection oracle against _oracle_config.
    cfg = load_config(_oracle_config(tmp_path))
    force = 39.6 * 4.4482216152605
    expected_deflection = (
        force * expected_factor / (200000.0 * math.pi * 10.0**4 / 64.0)
    )
    cut = _cut(
        start_z_mm=start,
        end_z_mm=end,
        max_deflection_mm=expected_deflection * 1.000001,
    )
    check_turning_deflection(_plan(cut, support), cfg)
    cut["max_deflection_mm"] = expected_deflection * 0.999999
    with pytest.raises(TurningError) as caught:
        check_turning_deflection(_plan(cut, support), cfg)
    assert f"at Z {end:.6g} mm (follower engaged)" in str(caught.value)


@pytest.mark.parametrize("sign", [1, -1])
def test_leading_follower_partial_cut_kept_ranges_and_governing_states(sign):
    chuck = 5.0
    centre = chuck + sign * 100.0
    start = chuck + sign * 90.0
    end = chuck + sign * 15.0

    # Disengaged stretch [15, 60] contains midspan x = 50: interior max governs.
    mid_support = _leading_follower(
        chuck_z_mm=chuck,
        centre_z_mm=centre,
        disengage_z_mm=chuck + sign * 60.0,
    )
    factor, z, state = _whole(mid_support, start, end)
    assert factor == pytest.approx(100.0**3 / 48.0)
    assert z == pytest.approx(chuck + sign * 50.0)
    assert state == "after follower disengagement"

    # Disengaged at d = 40 (b = 15 < d = 40 < a = 90): test every kept-range regime.
    d_z = chuck + sign * 40.0
    support = _leading_follower(
        chuck_z_mm=chuck,
        centre_z_mm=centre,
        disengage_z_mm=d_z,
    )
    disengaged_at_d = 40.0**2 * 60.0**2 / 300.0
    engaged_at_d = 60.0**2 * 8.0**2 / (3 * 68.0)

    # Straddling d: disengaged boundary governs over engaged boundary.
    f, z, state = _bending_factor(
        support, start, end, (chuck + sign * 70.0, chuck + sign * 20.0)
    )
    assert f == pytest.approx(disengaged_at_d)
    assert z == pytest.approx(d_z)
    assert state == "after follower disengagement"

    # Strictly disengaged kept range [15, 30].
    f, z, state = _bending_factor(support, start, end, (chuck + sign * 30.0, end))
    assert f == pytest.approx(30.0**2 * 70.0**2 / 300.0)
    assert z == pytest.approx(chuck + sign * 30.0)
    assert state == "after follower disengagement"

    # Kept range ending at d from the disengaged side [15, 40].
    f, z, state = _bending_factor(support, start, end, (d_z, end))
    assert f == pytest.approx(disengaged_at_d)
    assert z == pytest.approx(d_z)
    assert state == "after follower disengagement"

    # Degenerate single-point kept range right at disengagement d > b.
    f, z, state = _bending_factor(support, start, end, (d_z, d_z))
    assert f == pytest.approx(disengaged_at_d)
    assert z == pytest.approx(d_z)
    assert state == "after follower disengagement"

    # Strictly engaged kept range [50, 90]: engaged stretch governs.
    f, z, state = _bending_factor(support, start, end, (start, chuck + sign * 50.0))
    assert f == pytest.approx(50.0**2 * 8.0**2 / (3 * 58.0))
    assert z == pytest.approx(chuck + sign * 50.0)
    assert state == "follower engaged"

    # Kept range ending right at disengagement [40, 90] (disengaged runout unkept):
    # engaged stretch governs on the kept range.
    f, z, state = _bending_factor(support, start, end, (start, d_z))
    assert f == pytest.approx(engaged_at_d)
    assert z == pytest.approx(d_z)
    assert state == "follower engaged"


def test_leading_follower_partial_cut_kept_engaged_vs_whole_traverse_report(tmp_path):
    cfg = load_config(_oracle_config(tmp_path))
    support = _leading_follower(disengage_z_mm=40.0)
    force = 39.6 * 4.4482216152605
    rigidity = 200000.0 * math.pi * 10.0**4 / 64.0
    engaged_deflection = force * (60.0**2 * 8.0**2 / (3 * 68.0)) / rigidity
    disengaged_deflection = force * (40.0**2 * 60.0**2 / 300.0) / rigidity
    assert engaged_deflection < disengaged_deflection
    # Kept [40, 90] passes a limit between engaged and disengaged maxima.
    cut = _cut(
        start_z_mm=90.0,
        end_z_mm=15.0,
        kept_start_z_mm=90.0,
        kept_end_z_mm=40.0,
        max_deflection_mm=(engaged_deflection + disengaged_deflection) / 2,
    )
    check_turning_deflection(_plan(cut, support), cfg)
    # Tightening below engaged deflection reports both engaged kept and disengaged traverse.
    cut["max_deflection_mm"] = engaged_deflection * 0.5
    with pytest.raises(TurningError) as caught:
        check_turning_deflection(_plan(cut, support), cfg)
    message = str(caught.value)
    assert "at Z 40 mm (follower engaged) over kept Z 90..40 mm" in message
    assert "whole traverse" in message
    assert "at Z 40 mm (after follower disengagement)" in message


@pytest.mark.parametrize("sign", [1, -1])
def test_leading_follower_exact_pad_and_chuck_boundaries_pass(sign):
    # Exact offset == width / 2 and exact d - offset - width / 2 == 0.
    exact = _leading_follower(
        chuck_z_mm=0.0,
        centre_z_mm=sign * 100.0,
        disengage_z_mm=sign * 4.0,
        offset_mm=2.0,
        pad_width_mm=4.0,
    )
    factor, z, state = _whole(exact, sign * 90.0, sign * 4.0)
    assert factor == pytest.approx(96.0**2 * 2.0**2 / (3 * 98.0))
    assert z == pytest.approx(sign * 4.0)
    assert state == "follower engaged"


@pytest.mark.parametrize(
    ("support", "start", "end", "message"),
    [
        (
            _leading_follower(side="front"),
            90,
            20,
            r"side: expected trailing or leading",
        ),
        (_leading_follower(side=None), 90, 20, r"side: expected trailing or leading"),
        (_leading_follower(side=1), 90, 20, r"side: expected trailing or leading"),
        (
            {"kind": "chuck_only", "chuck_z_mm": 0, "side": "leading"},
            90,
            20,
            r"unknown field\(s\): side",
        ),
        (
            {
                "kind": "tailstock",
                "chuck_z_mm": 0,
                "centre_z_mm": 100,
                "side": "trailing",
            },
            90,
            20,
            r"unknown field\(s\): side",
        ),
        (
            _leading_follower(engage_z_mm=40),
            90,
            20,
            r"unknown field\(s\): engage_z_mm",
        ),
        (
            {
                "kind": "follower",
                "side": "leading",
                "chuck_z_mm": 0,
                "centre_z_mm": 100,
                "engage_z_mm": 40,
                "offset_mm": 8,
                "pad_width_mm": 4,
            },
            90,
            20,
            r"unknown field\(s\): engage_z_mm",
        ),
        (
            _follower(disengage_z_mm=20),
            90,
            10,
            r"unknown field\(s\): disengage_z_mm",
        ),
        (
            _follower(side="trailing", disengage_z_mm=20),
            90,
            10,
            r"unknown field\(s\): disengage_z_mm",
        ),
        (
            {
                "kind": "follower",
                "side": "leading",
                "chuck_z_mm": 0,
                "centre_z_mm": 100,
                "offset_mm": 8,
                "pad_width_mm": 4,
            },
            90,
            20,
            r"disengage_z_mm: expected a finite number",
        ),
        (_leading_follower(disengage_z_mm=90), 90, 20, "disengagement within cut"),
        (_leading_follower(disengage_z_mm=15), 90, 20, "disengagement within cut"),
        (_leading_follower(disengage_z_mm=95), 90, 20, "disengagement within cut"),
        (_leading_follower(disengage_z_mm=40), 20, 90, "toward-chuck"),
        (
            _leading_follower(centre_z_mm=-100, disengage_z_mm=-40),
            -20,
            -90,
            "toward-chuck",
        ),
        (_leading_follower(offset_mm=1.9, pad_width_mm=4), 90, 20, "pad band"),
        (_leading_follower(disengage_z_mm=9.9), 90, 5, "clear of the chuck"),
        (
            _leading_follower(chuck_z_mm=100, centre_z_mm=0, disengage_z_mm=91),
            10,
            95,
            "clear of the chuck",
        ),
    ],
)
def test_leading_follower_validation_rejections(support, start, end, message):
    with pytest.raises(TurningError, match=message):
        _whole(support, start, end)


def test_operation_level_leading_follower_mixed_with_tailstock_and_other_cut_kinds():
    cfg = load_config(None)
    tailstock = {"kind": "tailstock", "chuck_z_mm": 0.0, "centre_z_mm": 180.0}
    leading = _leading_follower(
        chuck_z_mm=0.0,
        centre_z_mm=180.0,
        disengage_z_mm=15.0,
        offset_mm=8.0,
        pad_width_mm=4.0,
    )
    slender_rough = _cut(
        name="slender rough",
        phase="rough",
        start_z_mm=170.0,
        end_z_mm=15.0,
        start_diameter_mm=8.5,
        end_diameter_mm=7.0,
        max_radial_doc_mm=0.75,
        feed_mm_rev=0.10,
        minimum_diameter_mm=7.0,
    )
    light_finish = _cut(
        name="short journal finish",
        phase="finish",
        start_z_mm=176.0,
        end_z_mm=168.0,
        start_diameter_mm=7.0,
        end_diameter_mm=6.9,
        max_radial_doc_mm=0.05,
        feed_mm_rev=0.05,
        minimum_diameter_mm=6.9,
    )
    # Without leading follower, slender_rough fails bare tailstock bending.
    with pytest.raises(TurningError, match="chuck and tailstock"):
        check_turning_deflection(_plan(slender_rough, tailstock), cfg)
    # Mixing leading follower on roughing op with setup tailstock on finish op
    # and chuck_only on parting op in the same setup passes cleanly.
    mixed = LoadedPlan(
        data={
            "turning_material": "steel_1018",
            "setups": [
                {
                    "title": "Slender shaft",
                    "machine_kind": "lathe",
                    "turning_support": tailstock,
                    "operations": [
                        {
                            "cut_kind": "longitudinal_turning",
                            "turning_support": leading,
                            "turning_cuts": [slender_rough],
                        },
                        {
                            "cut_kind": "longitudinal_turning",
                            "turning_cuts": [light_finish],
                        },
                        {
                            "cut_kind": "parting",
                            "turning_support": {
                                "kind": "chuck_only",
                                "chuck_z_mm": 0.0,
                            },
                            "turning_cuts": [_parting_cut()],
                        },
                    ],
                }
            ],
        },
        path=Path("synthetic.toml"),
        cad=None,
        parameters={},
        shop=None,
        shop_data={},
    )
    check_turning_deflection(mixed, cfg)

    # Non-traversing cut kinds without follower support and turning_step refuse leading follower.
    with pytest.raises(TurningError, match="parting requires chuck_only support"):
        check_turning_deflection(
            _mode_plan("parting", _parting_cut(), support=leading), cfg
        )
    with pytest.raises(TurningError, match="grooving supports chuck_only or tailstock"):
        check_turning_deflection(
            _mode_plan("grooving", _grooving_cut(cut_z_mm=30.0), support=leading), cfg
        )
    with pytest.raises(TurningError, match="boring requires chuck_only support"):
        check_turning_deflection(
            _mode_plan("boring", _boring_cut(), support=leading), cfg
        )
    # Shoulder facing allows leading follower; facing to centre still refuses.
    check_turning_deflection(
        _mode_plan(
            "facing",
            _facing_cut(
                cut_z_mm=30.0,
                start_diameter_mm=16.0,
                end_diameter_mm=8.0,
                max_axial_doc_mm=0.25,
            ),
            support=leading,
        ),
        cfg,
    )
    with pytest.raises(TurningError, match="facing to centre.*contradicts follower"):
        check_turning_deflection(
            _mode_plan("facing", _facing_cut(cut_z_mm=30.0), support=leading), cfg
        )
    with pytest.raises(TurningError, match="needs chuck_only support"):
        check_turning_deflection(_step_plan(_spigot("rough"), support=leading), cfg)
    # Non-follower supports reject side on non-longitudinal cut kinds too.
    bad_chuck = {"kind": "chuck_only", "chuck_z_mm": 0.0, "side": "leading"}
    bad_tail = {
        "kind": "tailstock",
        "chuck_z_mm": 0.0,
        "centre_z_mm": 80.0,
        "side": "leading",
    }
    for kind, cut, sup in (
        ("parting", _parting_cut(), bad_chuck),
        ("boring", _boring_cut(), bad_chuck),
        ("grooving", _grooving_cut(cut_z_mm=30.0), bad_tail),
        (
            "facing",
            _facing_cut(cut_z_mm=30.0, start_diameter_mm=16.0, end_diameter_mm=8.0),
            bad_tail,
        ),
    ):
        with pytest.raises(TurningError, match=r"unknown field\(s\): side"):
            check_turning_deflection(_mode_plan(kind, cut, support=sup), cfg)


def test_threading_with_leading_follower(tmp_path):
    cfg = load_config(None)
    # Slender shaft threaded full-length with leading follower passes where bare
    # tailstock fails at midspan.
    tailstock = {"kind": "tailstock", "chuck_z_mm": 0.0, "centre_z_mm": 160.0}
    leading = _leading_follower(
        chuck_z_mm=0.0,
        centre_z_mm=160.0,
        disengage_z_mm=20.0,
        offset_mm=8.0,
        pad_width_mm=4.0,
    )
    thread_cut = _threading_cut(
        name="slender thread",
        phase="finish",
        start_z_mm=150.0,
        end_z_mm=20.0,
        major_diameter_mm=8.0,
        pitch_mm=1.25,
        max_pass_depth_mm=0.04,
    )
    with pytest.raises(TurningError, match="chuck and tailstock"):
        check_turning_deflection(
            _mode_plan("threading", thread_cut, support=tailstock), cfg
        )
    check_turning_deflection(_mode_plan("threading", thread_cut, support=leading), cfg)

    # Exact analytic oracle for full-cut leading follower on threading.
    config_path = _oracle_config(tmp_path)
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        + "[threading]\nrough_mm=1.0\nfinish_mm=1.0\nradial_ratio=0.6\n"
        "depth_factor=0.61343\nrough_pass_depth_fraction=0.35\n"
        "finish_pass_depth_fraction=0.15\n",
        encoding="utf-8",
    )
    ocfg = load_config(config_path)
    pitch = 1.25
    h = 0.61343 * pitch
    dd = 0.04
    root_dia = 8.0 - 2 * h
    area_in2 = (dd * (2 * h - dd) / math.sqrt(3)) / (25.4**2)
    fr = 396000.0 * area_in2 * 4.4482216152605 * 0.6
    factor = 140.0**2 * 8.0**2 / (3 * (140.0 + 8.0))
    expected = fr * factor / (200000.0 * math.pi * root_dia**4 / 64.0)
    oracle_cut = dict(thread_cut, max_deflection_mm=expected * 1.000001)
    check_turning_deflection(_mode_plan("threading", oracle_cut, support=leading), ocfg)
    oracle_cut["max_deflection_mm"] = expected * 0.999999
    with pytest.raises(
        TurningError, match=r"at Z 20 mm \(follower engaged\) over Z 150\.\.20 mm"
    ):
        check_turning_deflection(
            _mode_plan("threading", oracle_cut, support=leading), ocfg
        )

    # Partial-cut leading follower on threading reports disengaged vs engaged state.
    partial = _leading_follower(
        chuck_z_mm=0.0,
        centre_z_mm=160.0,
        disengage_z_mm=80.0,
        offset_mm=8.0,
        pad_width_mm=4.0,
    )
    with pytest.raises(
        TurningError, match=r"at Z 80 mm \(after follower disengagement\)"
    ):
        check_turning_deflection(
            _mode_plan("threading", thread_cut, support=partial), cfg
        )
    kept_engaged = dict(thread_cut, kept_start_z_mm=150.0, kept_end_z_mm=80.0)
    check_turning_deflection(
        _mode_plan("threading", kept_engaged, support=partial), cfg
    )
    with pytest.raises(
        TurningError,
        match=r"at Z 80 mm \(follower engaged\) over kept Z 150\.\.80 mm; "
        r"whole traverse .* at Z 80 mm \(after follower disengagement\)",
    ):
        check_turning_deflection(
            _mode_plan(
                "threading",
                dict(kept_engaged, max_deflection_mm=1e-9),
                support=partial,
            ),
            cfg,
        )


def test_uneven_pass_order_cannot_escape_final_diameter_bound(tmp_path):
    config = _oracle_config(tmp_path)
    cut = _cut(
        start_diameter_mm=10,
        end_diameter_mm=7.5,
        max_radial_doc_mm=1,
        minimum_diameter_mm=10,
    )
    # Valid radial schedule .25 then 1 reaches D7.5 with a full-depth last pass.
    # MAX DOC does not mandate the weaker greedy schedule 1 then .25.
    # Feed .254mm = .01in; modulus200000; L10 cantilever; no radial force.
    force_per_mm = 396000 * 0.01 / 25.4 * 4.4482216152605
    expected = force_per_mm * 10**3 / (3 * 200000 * math.pi * 7.5**4 / 64)
    cut["max_deflection_mm"] = expected * 1.000001
    check_turning_deflection(_plan(cut), load_config(config))
    cut["max_deflection_mm"] = expected * 0.999999
    with pytest.raises(TurningError, match="estimated radial bending"):
        check_turning_deflection(_plan(cut), load_config(config))


def test_force_units_radial_ratio_and_existing_minimum_section(tmp_path):
    config = _oracle_config(tmp_path)
    # 0.01in radial DOC and feed: Ft=39.6lbf=176.149575964N; Fr=Ft at ratio 1.
    # Existing D5 relief, not new D10 cut, controls uniform minimum-section I.
    force = 39.6 * 4.4482216152605
    expected = force * 10**3 / (3 * 200000 * math.pi * 5**4 / 64)
    cut = _cut(minimum_diameter_mm=5, max_deflection_mm=expected * 1.000001)
    check_turning_deflection(_plan(cut), load_config(config))
    # Only the radial component bends toward the tool: doubling the ratio fails.
    text = config.read_text(encoding="utf-8")
    config.write_text(
        text.replace("radial_ratio=1.0", "radial_ratio=2.0"), encoding="utf-8"
    )
    with pytest.raises(TurningError, match="radial force"):
        check_turning_deflection(_plan(cut), load_config(config))
    config.write_text(
        text.replace("elastic_modulus_gpa=200.0", "elastic_modulus_gpa=400.0"),
        encoding="utf-8",
    )
    cut["max_deflection_mm"] = expected * 0.500001
    check_turning_deflection(_plan(cut), load_config(config))


def test_full_feed_table_interpolates_and_refuses_extrapolation():
    pairs = load_config(None)["force"]["feed_factors"]

    def factor(feed):
        return table_factor(feed, pairs, "feed", "in/rev", "feed-factor")

    # Values missing from the initial sparse source summary matter to results.
    assert factor(0.003) == pytest.approx(1.30)
    assert factor(0.017) == pytest.approx(0.93)
    assert factor(0.060) == pytest.approx(0.72)
    for feed in (0.0009, 0.0601):
        with pytest.raises(TurningError, match="no extrapolation"):
            factor(feed)


def test_partial_config_and_new_material(tmp_path):
    path = tmp_path / "custom.toml"
    path.write_text(
        "[limits]\nfinish_mm=0.02\n[materials.steel_1018]\n"
        "elastic_modulus_gpa=210\n[materials.custom]\n"
        "elastic_modulus_gpa=100\nunit_power_hp_min_per_in3=0.4\n",
        encoding="utf-8",
    )
    config = load_config(path)
    assert config["limits"]["finish_mm"] == 0.02
    assert config["limits"]["rough_mm"] == 0.1
    assert config["materials"]["steel_1018"] == {
        "elastic_modulus_gpa": 210,
        "unit_power_hp_min_per_in3": 0.78,
        "drill_kd": 24000.0,
    }
    plan = _plan()
    plan.data["turning_material"] = "custom"
    check_turning_deflection(plan, load_config(path))


def test_gray_iron_bends_by_its_unit_power_over_its_modulus():
    # Same cut, same support: bending scales with Kp / E, gray iron
    # (.91, 100 GPa) against 1018 (.78, 207 GPa).
    bending = {}
    for name in ("gray_iron", "steel_1018"):
        plan = _plan(_cut(max_deflection_mm=1e-9))
        plan.data["turning_material"] = name
        with pytest.raises(TurningError) as caught:
            check_turning_deflection(plan, load_config(None))
        found = re.search(r"estimated radial bending ([\d.e+-]+) mm", str(caught.value))
        bending[name] = float(found.group(1))
    assert bending["gray_iron"] / bending["steel_1018"] == pytest.approx(
        (0.91 / 100.0) / (0.78 / 207.0), rel=1e-5
    )


@pytest.mark.parametrize(
    "text",
    [
        "[limits]\nfinish_mm=nan",
        "[force]\nrough_wear=true",
        "[force]\nradial_ratio=-1",
        "[force]\nradial_ratio=0",
        "[limits]\nfinish_mmm=0.1",
        "[materials.custom]\nelastic_modulus_gpa=200",
        "[force]\nfeed_factors=[[0.01,1],[0.01,2]]",
        "[force]\nfeed_factors=[[0.02,1],[0.01,2]]",
        "[force]\nfeed_factors=[[0.01,0],[0.02,1]]",
    ],
)
def test_invalid_config_refuses_instead_of_falling_back(tmp_path, text):
    path = tmp_path / "invalid.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(TurningError):
        check_turning_deflection(_plan(), load_config(path))


@pytest.mark.parametrize(
    "field", ["turning_material", "machine_kind", "cut_kind", "turning_cuts"]
)
def test_missing_coverage_is_not_success(field):
    plan = _plan()
    setup = plan.data["setups"][0]
    target = (
        plan.data
        if field == "turning_material"
        else setup
        if field == "machine_kind"
        else setup["operations"][0]
    )
    del target[field]
    with pytest.raises(TurningError, match=field):
        check_turning_deflection(plan, load_config(None))


def test_explicit_other_needs_no_physics_data_and_pass_is_silent(capsys):
    plan = _plan()
    plan.data.pop("turning_material")
    setup = plan.data["setups"][0]
    setup.pop("turning_support")
    setup["operations"] = [{"cut_kind": "other"}]
    check_turning_deflection(plan, load_config(None))
    setup["machine_kind"] = "other"
    setup["operations"] = [{}]
    check_turning_deflection(plan, load_config(None))
    assert capsys.readouterr() == ("", "")


def test_failure_names_cut_and_pre_engagement_state():
    cut = _cut(start_z_mm=90, end_z_mm=10, max_deflection_mm=1e-9)
    with pytest.raises(TurningError) as caught:
        check_turning_deflection(_plan(cut, _follower()), load_config(None))
    message = str(caught.value)
    for fragment in (
        "RH end",
        "Op 10",
        "body finish",
        "before follower engagement",
        "at Z 50",
        "radial force",
        "limit",
        "not measured diameter error",
        "--disable-check turning_deflection",
    ):
        assert fragment in message


def test_numbering_counts_other_setups_and_other_operations():
    plan = _plan(_cut(max_deflection_mm=1e-12))
    plan.data["setups"].insert(
        0,
        {
            "title": "Bench",
            "machine_kind": "other",
            "operations": [{}, {}],
        },
    )
    plan.data["setups"][1]["operations"].insert(0, {"cut_kind": "other"})
    with pytest.raises(TurningError, match=r"setup 2 \(RH end\), Op 40"):
        check_turning_deflection(plan, load_config(None))


def test_current_shaft_finish_independent_hand_oracle():
    # Parent's independent handbook calculation: Ft=Fr=16.4721 N, D6.35,
    # chuck Z=-1.5, centre166, kept body to Z156.25, at Z152 BEFORE follower
    # engagement. The kept range still reaches past engagement, so the
    # refusal stands with identical kept and whole-traverse maxima.
    cut = _cut(
        start_z_mm=166,
        end_z_mm=0,
        kept_start_z_mm=156.25,
        start_diameter_mm=6.55,
        end_diameter_mm=6.35,
        max_radial_doc_mm=0.1,
        feed_mm_rev=0.05,
        minimum_diameter_mm=10,
    )
    support = _follower(
        chuck_z_mm=-1.5,
        centre_z_mm=166,
        engage_z_mm=152,
        offset_mm=8,
        pad_width_mm=10,
    )
    with pytest.raises(TurningError) as caught:
        check_turning_deflection(_plan(cut, support), load_config(None))
    for fragment in (
        "0.00916328 mm (about 0.0183266 mm on diameter)",
        "limit 0.005 mm at Z 152 mm (before follower engagement)",
        "over kept Z 156.25..0 mm; whole traverse 0.00916328 mm at Z 152 mm",
        "radial force 16.4721 N, tangential 16.4721 N",
    ):
        assert fragment in str(caught.value)


def test_kept_range_bounds_the_maximum_not_the_support_checks():
    chuck = {"kind": "chuck_only", "chuck_z_mm": 0}
    # Sacrificial stub beyond Z5 is traversed but not held to the limit.
    factor, z, _ = _bending_factor(chuck, 10, 1, (5, 1))
    assert (factor, z) == (5**3 / 3, 5)
    assert _bending_factor(chuck, 10, 1, (5, 1)) == _bending_factor(
        chuck, 10, 1, (1, 5)
    )
    with pytest.raises(TurningError, match="kept range must lie within"):
        _bending_factor(chuck, 10, 1, (11, 1))
    # A narrowed range never relaxes traverse validity: the cut still crosses.
    with pytest.raises(TurningError, match="crosses chuck"):
        _bending_factor(chuck, 10, -1, (5, 1))
    # Tailstock: the maximum moves to the kept end nearest midspan.
    support = {"kind": "tailstock", "chuck_z_mm": 0, "centre_z_mm": 100}
    factor, z, _ = _bending_factor(support, 90, 10, (90, 70))
    assert z == 70
    assert factor == pytest.approx(70**2 * 30**2 / 300)


def test_kept_range_entirely_after_follower_engagement_uses_pad_support():
    support = _follower()
    factor, z, state = _bending_factor(support, 90, 10, (30, 10))
    assert (z, state) == (30, "follower engaged")
    assert factor == pytest.approx(30**2 * 8**2 / (3 * 38))
    # Straddling engagement keeps the pre-engagement interior maximum.
    factor, z, state = _bending_factor(support, 90, 10, (60, 10))
    assert (z, state) == (50, "before follower engagement")
    assert factor == pytest.approx(100**3 / 48)


def test_refusal_reports_kept_and_whole_traverse_maxima(tmp_path):
    config = _oracle_config(tmp_path)
    cut = _cut(start_z_mm=10, end_z_mm=1, kept_start_z_mm=5, max_deflection_mm=1e-9)
    with pytest.raises(TurningError) as caught:
        check_turning_deflection(_plan(cut), load_config(config))
    message = str(caught.value)
    assert "at Z 5 mm (chuck only) over kept Z 5..1 mm; whole traverse" in message
    assert "at Z 10 mm (chuck only)" in message
    # Narrowing to the kept stub-free region passes under the same limit that
    # the whole traverse exceeds.
    limit = 176.149575964 * 5**3 / (3 * 200000 * math.pi * 10**4 / 64) * 1.000001
    check_turning_deflection(
        _plan(
            _cut(start_z_mm=10, end_z_mm=1, kept_start_z_mm=5, max_deflection_mm=limit)
        ),
        load_config(config),
    )
    with pytest.raises(TurningError, match="at Z 10 mm"):
        check_turning_deflection(
            _plan(_cut(start_z_mm=10, end_z_mm=1, max_deflection_mm=limit)),
            load_config(config),
        )


@pytest.mark.parametrize("field", ["kept_start_z_mm", "kept_end_z_mm"])
def test_kept_range_is_mandatory_not_defaulted(field):
    # The author must state the retained extent; nothing is assumed from the
    # traverse, even where the whole traverse would pass.
    cut = _cut(max_deflection_mm=1.0)
    del cut[field]
    with pytest.raises(TurningError, match=f"{field}: expected a finite number"):
        check_turning_deflection(_plan(cut), load_config(None))


def test_pad_band_can_exactly_fit_and_axis_can_be_reversed():
    support = _follower(engage_z_mm=80, offset_mm=8, pad_width_mm=4)
    expected, expected_z, state = _whole(support, 90, 10)
    reversed_support = _follower(
        centre_z_mm=-100,
        engage_z_mm=-80,
        offset_mm=8,
        pad_width_mm=4,
    )
    factor, z, reverse_state = _whole(reversed_support, -90, -10)
    assert factor == pytest.approx(expected)
    assert z == -expected_z
    assert reverse_state == state


def test_invalid_toml_reports_override_path(tmp_path):
    path = tmp_path / "broken-assumptions.toml"
    path.write_text("[force\n", encoding="utf-8")
    with pytest.raises(TurningError) as caught:
        check_turning_deflection(_plan(), load_config(path))
    assert str(path) in str(caught.value)


def test_per_cut_limit_only_tightens_but_config_can_raise_limit(tmp_path):
    plan = _plan(_cut(start_z_mm=50, max_deflection_mm=1.0))
    with pytest.raises(TurningError, match="limit 0.005 mm"):
        check_turning_deflection(plan, load_config(None))
    config = tmp_path / "explicit-limit.toml"
    config.write_text("[limits]\nfinish_mm=1.0\n", encoding="utf-8")
    check_turning_deflection(plan, load_config(config))


@pytest.mark.parametrize(
    ("machine", "support", "operation"),
    [
        ("other", True, {}),
        ("other", False, {"cut_kind": "longitudinal_turning"}),
        ("other", False, {"turning_cuts": [_cut()]}),
        ("lathe", True, {"cut_kind": "other", "turning_cuts": [_cut()]}),
    ],
)
def test_other_classification_rejects_contradictory_physics(
    machine, support, operation
):
    plan = _plan()
    setup = plan.data["setups"][0]
    setup["machine_kind"] = machine
    setup["operations"] = [operation]
    if not support:
        setup.pop("turning_support")
    with pytest.raises(TurningError, match="contradicts"):
        check_turning_deflection(plan, load_config(None))


def _step_plan(*cuts, step=None, support=None):
    """Issue #515: Ø1/4 in brass bar, a Ø.058 in spigot step-turned 0.70 in
    back from the free end, 30.7 mm out of the jaws (chuck Z0), no tailstock."""
    plan = _plan(support=support)
    plan.data["turning_material"] = "brass"
    operation = plan.data["setups"][0]["operations"][0]
    operation["turning_cuts"] = list(cuts)
    operation["turning_step"] = step or {"length_mm": 2.032, "load_diameter_mm": 6.35}
    return plan


def _spigot(phase, **changes):
    rough = phase == "rough"
    cut = {
        "name": f"spigot {phase}",
        "phase": phase,
        "start_z_mm": 30.7,
        "end_z_mm": 30.7 - 0.70 * 25.4,
        "start_diameter_mm": 6.35 if rough else 1.6002,
        "end_diameter_mm": 1.6002 if rough else 1.4732,
        "max_radial_doc_mm": 0.024 * 25.4 if rough else 0.0025 * 25.4,
        "feed_mm_rev": 0.002 * 25.4 if rough else 0.001 * 25.4,
    }
    cut.update(changes)
    cut.setdefault("kept_start_z_mm", cut["start_z_mm"])
    cut.setdefault("kept_end_z_mm", cut["end_z_mm"])
    return cut


def test_step_bending_reduces_to_closed_form_cantilevers():
    # 100 N per mm DOC at 1 mm DOC, E=200000, x=50: no step ahead is the
    # load-section cantilever; a step as long as the cantilever is the thin
    # cantilever at end + 2 DOC; between them the two segments add.
    per_doc, x, modulus = 100.0, 50.0, 200000.0

    def cantilever(length, diameter):
        return 100 * length**3 / (3 * modulus * math.pi * diameter**4 / 64)

    bend, depth = _stepped_bending(per_doc, x, 0.0, 10.0, 2.0, 1.0, modulus)
    assert (bend, depth) == (pytest.approx(cantilever(50, 10)), 1.0)
    bend, _ = _stepped_bending(per_doc, x, x, 10.0, 6.0, 1.0, modulus)
    assert bend == pytest.approx(cantilever(50, 8))
    bend, _ = _stepped_bending(per_doc, x, 5.0, 10.0, 6.0, 1.0, modulus)
    expected = cantilever(50, 10) - cantilever(5, 10) + cantilever(5, 8)
    assert bend == pytest.approx(expected)


def test_step_bending_finds_a_shallower_worse_pass():
    # A long thin step ahead: a pass shallower than the max DOC meets a
    # thinner step and bends more; no sampled pass depth bends more.
    per_doc, x, ahead, load, end, doc, modulus = 100, 40, 30, 12, 2, 3, 200000

    def bend_at(t):
        load_side = (x**3 - ahead**3) / (3 * modulus * math.pi * load**4 / 64)
        step_side = ahead**3 / (3 * modulus * math.pi * (end + 2 * t) ** 4 / 64)
        return per_doc * t * (load_side + step_side)

    bend, depth = _stepped_bending(per_doc, x, ahead, load, end, doc, modulus)
    assert end / 6 < depth < end / 3
    assert bend > 5 * bend_at(doc)
    samples = [bend_at(doc * i / 20000) for i in range(1, 20001)]
    assert max(samples) <= bend * (1 + 1e-12)
    assert max(samples) == pytest.approx(bend, rel=1e-6)


def test_issue_515_step_turning_passes_where_the_finished_section_refuses():
    config = load_config(None)
    check_turning_deflection(_step_plan(_spigot("rough"), _spigot("finish")), config)
    for index, (phase, expected) in enumerate((("rough", 0.0909), ("finish", 0.00487))):
        assert expected < config["limits"][f"{phase}_mm"]
        cuts = [_spigot("rough"), _spigot("finish")]
        # Just under and over the estimate: the estimate itself, per phase.
        cuts[index]["max_deflection_mm"] = expected * 0.99
        with pytest.raises(TurningError, match=f"spigot {phase}.*steps of 2.032 mm"):
            check_turning_deflection(_step_plan(*cuts), config)
        cuts[index]["max_deflection_mm"] = expected * 1.01
        check_turning_deflection(_step_plan(*cuts), config)
        # Without turning_step the same cut bends at the finished Ø over the
        # whole 30.7 mm: refused by an order of magnitude.
        plain = _plan(dict(_spigot(phase), minimum_diameter_mm=1.4732))
        plain.data["turning_material"] = "brass"
        with pytest.raises(TurningError, match="model diameter 1.4732"):
            check_turning_deflection(plain, config)


def _pair(**changes):
    """The step operation's rough and finish cuts, each with ``changes``."""
    return [_spigot("rough", **changes), _spigot("finish", **changes)]


@pytest.mark.parametrize(
    ("cuts", "step", "message"),
    [
        # One full-depth .096 in pass in a step: about 0.18 mm against 0.005.
        (
            [_spigot("finish", start_diameter_mm=6.35, max_radial_doc_mm=2.4384)],
            None,
            r"spigot finish': estimated radial bending 0\.17",
        ),
        # The issue's .10 in steps: the finish pass sees .10 in of Ø1.60 ahead.
        (
            _pair(),
            {"length_mm": 2.54, "load_diameter_mm": 6.35},
            r"spigot finish': estimated radial bending 0\.00518",
        ),
        # A thinner load section (the head turned first) refuses the rough.
        (
            _pair(),
            {"length_mm": 2.032, "load_diameter_mm": 5.5},
            r"spigot rough': estimated .* load section Ø5\.5 mm",
        ),
        # A return pass, away from the chuck, cuts the finished length again.
        (
            _pair(start_z_mm=12.92, end_z_mm=30.7),
            None,
            "turning_step: the traverse must run toward the chuck",
        ),
        (
            _pair(),
            {"length_mm": 18.0, "load_diameter_mm": 6.35},
            r"turning_step\.length_mm 18 mm exceeds the 17\.78 mm traverse",
        ),
        (
            [_spigot("rough"), _spigot("finish", minimum_diameter_mm=6.35)],
            None,
            "a step-turned cut takes no minimum_diameter_mm",
        ),
        # Not one stepped sequence: a load over the first cut's start, a skim
        # over the finished spigot behind a head cut from the bar (its own
        # traverse), and a cut that does not start where the one before ended.
        (
            _pair(),
            {"length_mm": 2.0, "load_diameter_mm": 7.0},
            r"Ø7 mm is over the Ø6\.35 mm the first cut \('spigot rough'\)",
        ),
        (
            [
                _spigot("rough", start_z_mm=12.92, end_z_mm=5, end_diameter_mm=6.1),
                _spigot("finish", start_diameter_mm=6.1, end_diameter_mm=1.45),
            ],
            None,
            r"cut 'spigot finish' runs Z 30\.7\.\.12\.92 mm, not the operation's",
        ),
        (
            [_spigot("rough"), _spigot("finish", start_diameter_mm=1.4732)],
            None,
            r"starts from Ø1\.4732 mm, not the Ø1\.6002 mm the cut before it leaves",
        ),
        (_pair(), {"length_mm": 2.0}, r"turning_step\.load_diameter_mm: expected"),
        (
            _pair(),
            {"length_mm": 2.0, "load_diameter_mm": 6.35, "x": 1},
            r"turning_step: unknown field\(s\): x",
        ),
    ],
)
def test_declared_step_turning_still_refuses_failing_numbers(cuts, step, message):
    with pytest.raises(TurningError, match=message):
        check_turning_deflection(_step_plan(*cuts, step=step), load_config(None))


@pytest.mark.parametrize("kind", ["tailstock", "follower"])
def test_step_turning_needs_chuck_only_support(kind):
    support = {"kind": kind, "chuck_z_mm": 0, "centre_z_mm": 40}
    with pytest.raises(TurningError, match="needs chuck_only support"):
        check_turning_deflection(
            _step_plan(_spigot("rough"), support=support), load_config(None)
        )


@pytest.mark.parametrize("machine", ["lathe", "other"])
def test_turning_step_outside_longitudinal_turning_contradicts(machine):
    plan = _plan()
    setup = plan.data["setups"][0]
    setup["machine_kind"] = machine
    setup.pop("turning_support")
    setup["operations"] = [
        {"cut_kind": "other", "turning_step": {"length_mm": 1, "load_diameter_mm": 6}}
    ]
    with pytest.raises(TurningError, match="contradicts"):
        check_turning_deflection(plan, load_config(None))


def _mode_plan(
    cut_kind,
    cut,
    *,
    support=None,
    op_support=None,
    material="steel_1018",
    include_support=True,
):
    operation = {"cut_kind": cut_kind, "turning_cuts": [cut]}
    if op_support is not None:
        operation["turning_support"] = op_support
    setup = {
        "title": "Lathe op",
        "machine_kind": "lathe",
        "operations": [operation],
    }
    if include_support:
        setup["turning_support"] = support or {"kind": "chuck_only", "chuck_z_mm": 0.0}
    return LoadedPlan(
        data={"turning_material": material, "setups": [setup]},
        path=Path("synthetic.toml"),
        cad=None,
        parameters={},
        shop=None,
        shop_data={},
    )


def _parting_cut(**changes):
    cut = {
        "name": "part off",
        "phase": "rough",
        "cut_z_mm": 10.0,
        "start_diameter_mm": 12.7,
        "feed_mm_rev": 0.0254,
        "blade_width_mm": 1.5875,
        "blade_stickout_mm": 10.0,
    }
    cut.update(changes)
    return cut


def _grooving_cut(**changes):
    cut = {
        "name": "relief groove",
        "phase": "rough",
        "cut_z_mm": 10.0,
        "start_diameter_mm": 12.7,
        "end_diameter_mm": 9.0,
        "feed_mm_rev": 0.0254,
        "blade_width_mm": 1.5875,
        "blade_stickout_mm": 5.0,
    }
    cut.update(changes)
    return cut


def _boring_cut(**changes):
    cut = {
        "name": "bore finish",
        "phase": "finish",
        "start_diameter_mm": 16.0,
        "end_diameter_mm": 18.0,
        "bore_depth_mm": 25.0,
        "bar_diameter_mm": 12.7,
        "bar_stickout_mm": 38.0,
        "bar_material": "steel",
        "max_radial_doc_mm": 0.10,
        "feed_mm_rev": 0.0508,
    }
    cut.update(changes)
    return cut


def _facing_cut(**changes):
    cut = {
        "name": "face end",
        "phase": "rough",
        "cut_z_mm": 12.7,
        "start_diameter_mm": 12.7,
        "max_axial_doc_mm": 0.508,
        "feed_mm_rev": 0.1016,
    }
    cut.update(changes)
    return cut


def _threading_cut(**changes):
    cut = {
        "name": "M10x1.5 rough",
        "phase": "rough",
        "start_z_mm": 20.0,
        "end_z_mm": 5.0,
        "major_diameter_mm": 10.0,
        "pitch_mm": 1.5,
        "max_pass_depth_mm": 0.15,
    }
    cut.update(changes)
    return cut


# --- Parting and grooving ---


def test_parting_solid_and_annular_analytic_oracles(tmp_path):
    config_path = _oracle_config(tmp_path)
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        + "[parting]\nradial_ratio=0.5\nwear=1.0\noverhang_ld_max=2.0\n"
        "blade_stickout_width_max=12.0\nblade_clearance_mm=0.5\n"
        "steel_modulus_gpa=200.0\ncarbide_modulus_gpa=600.0\n"
        "buckling_safety_factor=3.0\n",
        encoding="utf-8",
    )
    cfg = load_config(config_path)
    # 0.1 in wide blade x 0.01 in/rev feed => Ft = 396000 * 0.001 lbf = 396 lbf
    ft = 396.0 * 4.4482216152605
    transverse = ft * math.hypot(1.0, 0.5)
    # Solid D20 bar at L15 cantilever, E=200000 N/mm2.
    inertia_solid = math.pi * 20.0**4 / 64
    expected_solid = transverse * 15.0**3 / (3 * 200000 * inertia_solid)
    cut = _parting_cut(
        cut_z_mm=15.0,
        start_diameter_mm=20.0,
        feed_mm_rev=0.254,
        blade_width_mm=2.54,
        blade_stickout_mm=12.0,
        max_deflection_mm=expected_solid * 1.000001,
    )
    check_turning_deflection(_mode_plan("parting", cut), cfg)
    cut["max_deflection_mm"] = expected_solid * 0.999999
    with pytest.raises(TurningError, match="estimated parting deflection"):
        check_turning_deflection(_mode_plan("parting", cut), cfg)

    # Hollow (bored) OD20 / ID16 tube: annular I drops by 1 - (16/20)^4 = 0.5904,
    # while required radial cut depth shrinks to (20 - 16)/2 = 2 mm.
    inertia_hollow = math.pi * (20.0**4 - 16.0**4) / 64
    expected_hollow = transverse * 15.0**3 / (3 * 200000 * inertia_hollow)
    hollow = _parting_cut(
        cut_z_mm=15.0,
        start_diameter_mm=20.0,
        end_diameter_mm=16.0,
        feed_mm_rev=0.254,
        blade_width_mm=2.54,
        blade_stickout_mm=3.0,
        max_deflection_mm=expected_hollow * 1.000001,
    )
    check_turning_deflection(_mode_plan("parting", hollow), cfg)
    hollow["max_deflection_mm"] = expected_hollow * 0.999999
    with pytest.raises(TurningError, match="annulus OD Ø20 / bore Ø16 mm"):
        check_turning_deflection(_mode_plan("parting", hollow), cfg)


def test_parting_blade_bending_and_buckling_screens(tmp_path):
    cfg = load_config(None)
    # Standard P1 HSS blade (1/16 x 1/2 in) on Ø1/2 in 1018 passes cleanly.
    cut = _parting_cut(blade_height_mm=12.7)
    check_turning_deflection(_mode_plan("parting", cut), cfg)

    # Blade bending adds in series with workpiece bending; carbide is ~2.8x stiffer.
    short_bar = _parting_cut(
        cut_z_mm=1.0,
        start_diameter_mm=25.4,
        blade_width_mm=1.5875,
        blade_stickout_mm=15.0,
        blade_height_mm=6.0,
        blade_material="steel",
        max_deflection_mm=0.02,
    )
    with pytest.raises(TurningError, match="steel blade"):
        check_turning_deflection(_mode_plan("parting", short_bar), cfg)
    short_bar["blade_material"] = "carbide"
    check_turning_deflection(_mode_plan("parting", short_bar), cfg)

    # Weak-axis Euler buckling under plunge thrust refuses an overly thin blade
    # when blade_stickout_width_max is relaxed in a custom config.
    relaxed = tmp_path / "relaxed.toml"
    relaxed.write_text("[parting]\nblade_stickout_width_max=50.0\n", encoding="utf-8")
    relaxed_cfg = load_config(relaxed)
    thin = _parting_cut(
        cut_z_mm=5.0,
        start_diameter_mm=20.0,
        feed_mm_rev=0.1016,
        blade_width_mm=0.4,
        blade_stickout_mm=14.0,
        blade_height_mm=4.0,
        blade_material="steel",
    )
    with pytest.raises(TurningError, match="Euler buckling limit"):
        check_turning_deflection(_mode_plan("parting", thin), relaxed_cfg)

    # Wide, shallow grooving blade (width > height): weak axis is vertical
    # (i_vert < i_lat), so buckling checks min(blade_rigidity, lat_rigidity).
    wide_shallow = _grooving_cut(
        cut_z_mm=5.0,
        start_diameter_mm=25.0,
        end_diameter_mm=20.0,
        feed_mm_rev=0.1016,
        blade_width_mm=8.0,
        blade_height_mm=0.8,
        blade_stickout_mm=16.0,
        blade_material="steel",
    )
    with pytest.raises(TurningError, match="Euler buckling limit"):
        check_turning_deflection(_mode_plan("grooving", wide_shallow), relaxed_cfg)

    # Overflowing cutting force reports numerical range before buckling.
    huge = tmp_path / "huge.toml"
    huge.write_text(
        "[materials.steel_1018]\nunit_power_hp_min_per_in3=1e305\n"
        "elastic_modulus_gpa=207.0\n",
        encoding="utf-8",
    )
    with pytest.raises(
        TurningError, match="numerical range exceeded in bending estimate"
    ):
        check_turning_deflection(
            _mode_plan("parting", _parting_cut(blade_height_mm=12.7)),
            load_config(huge),
        )


def test_parting_light_feed_bounds_conservatively_at_first_table_row():
    cfg = load_config(None)
    # 0.02 mm/rev (< 0.001 in/rev) is bounded at row 1 rather than refused for extrapolation.
    cut = _parting_cut(feed_mm_rev=0.02)
    check_turning_deflection(_mode_plan("parting", cut), cfg)
    cut["max_deflection_mm"] = 1e-9
    with pytest.raises(TurningError, match=r"bounded at the 0\.001 in/rev table row"):
        check_turning_deflection(_mode_plan("parting", cut), cfg)
    # Feeds above the top of Table 4 still refuse with no extrapolation.
    with pytest.raises(TurningError, match="no extrapolation"):
        check_turning_deflection(
            _mode_plan("parting", _parting_cut(feed_mm_rev=2.0)), cfg
        )


def test_parting_operation_support_overrides_tailstock_setup():
    cfg = load_config(None)
    tailstock = {"kind": "tailstock", "chuck_z_mm": 0.0, "centre_z_mm": 60.0}
    with pytest.raises(TurningError, match="parting requires chuck_only support"):
        check_turning_deflection(
            _mode_plan("parting", _parting_cut(), support=tailstock), cfg
        )
    # Withdrawing the tailstock for part-off via operation-level turning_support passes.
    check_turning_deflection(
        _mode_plan(
            "parting",
            _parting_cut(),
            support=tailstock,
            op_support={"kind": "chuck_only", "chuck_z_mm": 0.0},
        ),
        cfg,
    )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"cut_z_mm": 26.0},
            r"parting overhang 26 mm.*exceeds parting\.overhang_ld_max 2",
        ),
        ({"blade_stickout_mm": 6.5}, "less than radial cut depth"),
        (
            {"blade_stickout_mm": 20.0},
            r"blade stickout/width.*exceeds parting\.blade_stickout_width_max",
        ),
        ({"end_diameter_mm": 12.7}, "start_diameter_mm must exceed end_diameter_mm"),
        (
            {"end_diameter_mm": 8.0, "minimum_diameter_mm": 7.5},
            "must be smaller than workpiece section",
        ),
        ({"blade_material": "carbide"}, "blade_material requires blade_height_mm"),
        ({"cut_z_mm": 0.0}, "cut_z_mm must differ from chuck_z_mm"),
    ],
)
def test_parting_refusals(changes, message):
    with pytest.raises(TurningError, match=message):
        check_turning_deflection(
            _mode_plan("parting", _parting_cut(**changes)), load_config(None)
        )


def test_grooving_chuck_only_and_tailstock_support_and_refusals():
    cfg = load_config(None)
    # Chuck-only and tailstock grooving pass.
    check_turning_deflection(_mode_plan("grooving", _grooving_cut()), cfg)
    tailstock = {"kind": "tailstock", "chuck_z_mm": 0.0, "centre_z_mm": 60.0}
    check_turning_deflection(
        _mode_plan("grooving", _grooving_cut(cut_z_mm=30.0), support=tailstock), cfg
    )
    # Follower rest is refused for single-station grooving.
    with pytest.raises(TurningError, match="grooving supports chuck_only or tailstock"):
        check_turning_deflection(
            _mode_plan("grooving", _grooving_cut(cut_z_mm=30.0), support=_follower()),
            cfg,
        )
    # end_diameter_mm is mandatory and positive on grooving.
    missing_end = _grooving_cut()
    del missing_end["end_diameter_mm"]
    with pytest.raises(TurningError, match="end_diameter_mm: expected a finite"):
        check_turning_deflection(_mode_plan("grooving", missing_end), cfg)
    with pytest.raises(TurningError, match="end_diameter_mm: expected a positive"):
        check_turning_deflection(
            _mode_plan("grooving", _grooving_cut(end_diameter_mm=0.0)), cfg
        )
    # Station at or outside chuck-to-centre span refuses.
    with pytest.raises(TurningError, match="strictly within the chuck-to-centre span"):
        check_turning_deflection(
            _mode_plan("grooving", _grooving_cut(cut_z_mm=60.0), support=tailstock), cfg
        )
    # Slender unsupported cantilever bends excessively at groove root.
    with pytest.raises(TurningError, match="estimated grooving deflection"):
        check_turning_deflection(
            _mode_plan(
                "grooving",
                _grooving_cut(
                    cut_z_mm=45.0,
                    start_diameter_mm=6.35,
                    end_diameter_mm=4.0,
                    blade_stickout_mm=3.0,
                ),
            ),
            cfg,
        )


# --- Internal boring ---


def test_boring_steel_vs_carbide_ld_and_stiffness_oracle():
    cfg = load_config(None)
    # Steel bar at L/D = 38 / 12.7 = 2.99 passes finish limit 0.005 mm.
    check_turning_deflection(
        _mode_plan("boring", _boring_cut(), include_support=False), cfg
    )
    # Steel bar at L/D = 52 / 12.7 = 4.09 refuses steel_max_ld = 4.0.
    long_bar = _boring_cut(bar_stickout_mm=52.0, bore_depth_mm=45.0)
    with pytest.raises(
        TurningError,
        match=r"steel boring bar L/D 4\.09.*exceeds boring\.steel_max_ld 4",
    ):
        check_turning_deflection(
            _mode_plan("boring", long_bar, include_support=False), cfg
        )
    # Same overhang with carbide bar (L/D 4.09 <= 6.0) passes!
    carbide = dict(long_bar, bar_material="carbide")
    check_turning_deflection(_mode_plan("boring", carbide, include_support=False), cfg)
    # Carbide bar above L/D 6.0 refuses.
    too_long = dict(carbide, bar_stickout_mm=78.0)
    with pytest.raises(
        TurningError, match=r"carbide boring bar L/D.*exceeds boring\.carbide_max_ld 6"
    ):
        check_turning_deflection(
            _mode_plan("boring", too_long, include_support=False), cfg
        )

    # Deflection scales strictly with 1/E_bar (207 vs 580 GPa).
    deflections = {}
    for mat in ("steel", "carbide"):
        cut = _boring_cut(bar_material=mat, max_deflection_mm=1e-9)
        with pytest.raises(TurningError) as caught:
            check_turning_deflection(
                _mode_plan("boring", cut, include_support=False), cfg
            )
        found = re.search(
            r"estimated radial boring deflection ([\d.e+-]+) mm", str(caught.value)
        )
        deflections[mat] = float(found.group(1))
    assert deflections["carbide"] / deflections["steel"] == pytest.approx(
        207.0 / 580.0, rel=1e-5
    )


def test_boring_clearance_reach_and_series_workpiece_deflection():
    cfg = load_config(None)
    # Exact 1.20 ratio passes (5/8 bar in 3/4 pilot: 19.05 / 15.875 == 1.20).
    exact_fit = _boring_cut(
        bar_diameter_mm=15.875,
        start_diameter_mm=19.05,
        end_diameter_mm=22.0,
        bar_stickout_mm=40.0,
    )
    check_turning_deflection(
        _mode_plan("boring", exact_fit, include_support=False), cfg
    )
    # Below 1.20 ratio refuses.
    tight = _boring_cut(bar_diameter_mm=12.7, start_diameter_mm=15.0)
    with pytest.raises(TurningError, match=r"below boring\.min_bore_ratio 1\.2"):
        check_turning_deflection(
            _mode_plan("boring", tight, include_support=False), cfg
        )
    # Insufficient bar stickout for bore depth refuses.
    short_reach = _boring_cut(bore_depth_mm=38.0, bar_stickout_mm=38.2)
    with pytest.raises(TurningError, match="less than bore_depth_mm"):
        check_turning_deflection(
            _mode_plan("boring", short_reach, include_support=False), cfg
        )
    # end_diameter_mm <= start_diameter_mm refuses.
    with pytest.raises(
        TurningError, match="end_diameter_mm must exceed start_diameter_mm"
    ):
        check_turning_deflection(
            _mode_plan(
                "boring", _boring_cut(end_diameter_mm=16.0), include_support=False
            ),
            cfg,
        )
    # Tailstock support refuses unless overridden to chuck_only on the operation.
    tailstock = {"kind": "tailstock", "chuck_z_mm": 0.0, "centre_z_mm": 80.0}
    with pytest.raises(TurningError, match="boring requires chuck_only support"):
        check_turning_deflection(
            _mode_plan("boring", _boring_cut(), support=tailstock), cfg
        )
    check_turning_deflection(
        _mode_plan(
            "boring",
            _boring_cut(),
            support=tailstock,
            op_support={"kind": "chuck_only", "chuck_z_mm": 0.0},
        ),
        cfg,
    )
    # Thin-walled overhanging tube adds workpiece deflection in series and fails
    # finish limit even though the carbide bar alone easily passes.
    tube = _boring_cut(
        bar_material="carbide",
        workpiece_od_mm=19.0,
        cut_z_mm=80.0,
    )
    with pytest.raises(
        TurningError,
        match=r"carbide bar .* \+ workpiece .* \(annulus OD Ø19 / bore Ø18 mm\)",
    ):
        check_turning_deflection(_mode_plan("boring", tube), cfg)
    # Thick rigid wall at short overhang passes with workpiece deflection included.
    rigid_tube = _boring_cut(
        bar_material="carbide",
        workpiece_od_mm=35.0,
        cut_z_mm=30.0,
    )
    check_turning_deflection(_mode_plan("boring", rigid_tube), cfg)
    # Bore through OD refuses.
    with pytest.raises(
        TurningError, match="workpiece_od_mm Ø18 mm must exceed end_diameter_mm"
    ):
        check_turning_deflection(
            _mode_plan("boring", _boring_cut(workpiece_od_mm=18.0, cut_z_mm=20.0)), cfg
        )
    # Incomplete workpiece pair or missing turning_support refuses.
    with pytest.raises(TurningError, match="must be declared together"):
        check_turning_deflection(
            _mode_plan("boring", _boring_cut(workpiece_od_mm=30.0)), cfg
        )
    with pytest.raises(TurningError, match="require turning_support"):
        check_turning_deflection(
            _mode_plan(
                "boring",
                _boring_cut(workpiece_od_mm=30.0, cut_z_mm=20.0),
                include_support=False,
            ),
            cfg,
        )


# --- Facing ---


def test_facing_short_stickout_passes_and_analytic_oracle(tmp_path):
    cfg = load_config(None)
    # Standard short-stickout rough and finish facing pass without false positives
    # (including a slender Ø3/16 in O1 rod 0.5 in out of a collet).
    check_turning_deflection(_mode_plan("facing", _facing_cut()), cfg)
    slender_o1 = _facing_cut(
        phase="finish",
        cut_z_mm=12.7,
        start_diameter_mm=4.7625,
        max_axial_doc_mm=0.127,
        feed_mm_rev=0.1016,
    )
    check_turning_deflection(_mode_plan("facing", slender_o1, material="steel_o1"), cfg)

    # Analytic oracle on chuck_only cantilever.
    config_path = _oracle_config(tmp_path)
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        + "[facing]\nrough_mm=1.0\nfinish_mm=1.0\nradial_ratio=0.5\noverhang_ld_max=3.0\n",
        encoding="utf-8",
    )
    ocfg = load_config(config_path)
    ft = 396.0 * 4.4482216152605  # 0.1 in axial DOC x 0.01 in/rev feed
    transverse = ft * math.hypot(1.0, 0.5)
    expected = transverse * 20.0**3 / (3 * 200000 * math.pi * 10.0**4 / 64)
    cut = _facing_cut(
        phase="finish",
        cut_z_mm=20.0,
        start_diameter_mm=10.0,
        max_axial_doc_mm=2.54,
        feed_mm_rev=0.254,
        max_deflection_mm=expected * 1.000001,
    )
    check_turning_deflection(_mode_plan("facing", cut), ocfg)
    cut["max_deflection_mm"] = expected * 0.999999
    with pytest.raises(TurningError, match="estimated transverse facing bending"):
        check_turning_deflection(_mode_plan("facing", cut), ocfg)


def test_facing_overhang_shoulder_and_tailstock_rules():
    cfg = load_config(None)
    # Excessive unsupported overhang refuses facing.overhang_ld_max = 3.0.
    with pytest.raises(
        TurningError, match=r"facing overhang 40 mm.*exceeds facing\.overhang_ld_max 3"
    ):
        check_turning_deflection(
            _mode_plan("facing", _facing_cut(cut_z_mm=40.0, start_diameter_mm=12.7)),
            cfg,
        )
    # Shoulder facing on tailstock with positive end_diameter_mm passes.
    tailstock = {"kind": "tailstock", "chuck_z_mm": 0.0, "centre_z_mm": 80.0}
    shoulder = _facing_cut(
        cut_z_mm=30.0,
        start_diameter_mm=16.0,
        end_diameter_mm=8.0,
        max_axial_doc_mm=0.25,
    )
    check_turning_deflection(_mode_plan("facing", shoulder, support=tailstock), cfg)
    # Facing to centre (end_diameter_mm omitted / 0) refuses on tailstock and follower.
    with pytest.raises(TurningError, match="facing to centre.*contradicts tailstock"):
        check_turning_deflection(
            _mode_plan("facing", _facing_cut(cut_z_mm=30.0), support=tailstock), cfg
        )
    for support in (_follower(), _leading_follower()):
        check_turning_deflection(_mode_plan("facing", shoulder, support=support), cfg)
        with pytest.raises(
            TurningError, match="facing to centre.*contradicts follower"
        ):
            check_turning_deflection(
                _mode_plan("facing", _facing_cut(cut_z_mm=30.0), support=support), cfg
            )


@pytest.mark.parametrize("sign", [1, -1])
def test_facing_follower_trailing_and_leading_analytic_oracles(sign, tmp_path):
    config_path = _oracle_config(tmp_path)
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        + "[facing]\nrough_mm=1.0\nfinish_mm=1.0\nradial_ratio=0.5\noverhang_ld_max=3.0\n",
        encoding="utf-8",
    )
    ocfg = load_config(config_path)
    # 0.1 in axial DOC x 0.01 in/rev feed => Ft = 396 lbf; Fr/Ft = 0.5.
    ft = 396.0 * 4.4482216152605
    transverse = ft * math.hypot(1.0, 0.5)
    chuck = 7.0
    span = 100.0
    centre = chuck + sign * span
    offset = 8.0
    width = 4.0

    def rigidity(dia: float) -> float:
        return 200000.0 * math.pi * dia**4 / 64.0

    def assert_oracle(
        support: dict, cut_z: float, expected_factor: float, state: str, **extra
    ):
        dia = min(
            extra.get("end_diameter_mm", 8.0), extra.get("minimum_diameter_mm", 8.0)
        )
        expected = transverse * expected_factor / rigidity(dia)
        base = {
            "phase": "finish",
            "cut_z_mm": cut_z,
            "start_diameter_mm": 16.0,
            "end_diameter_mm": 8.0,
            "max_axial_doc_mm": 2.54,
            "feed_mm_rev": 0.254,
            **extra,
        }
        check_turning_deflection(
            _mode_plan(
                "facing",
                _facing_cut(**base, max_deflection_mm=expected * 1.000001),
                support=support,
            ),
            ocfg,
        )
        with pytest.raises(TurningError) as caught:
            check_turning_deflection(
                _mode_plan(
                    "facing",
                    _facing_cut(**base, max_deflection_mm=expected * 0.999999),
                    support=support,
                ),
                ocfg,
            )
        assert f"at Z {cut_z:.6g} mm ({state})" in str(caught.value)
        assert f"model diameter {dia:.6g} mm" in str(caught.value)

    # Trailing follower (both omitted default side and explicit side="trailing"):
    # engaged on (0, e], bare tailstock on (e, span).
    for trailing in (
        _follower(
            chuck_z_mm=chuck,
            centre_z_mm=centre,
            engage_z_mm=chuck + sign * 40.0,
            offset_mm=offset,
            pad_width_mm=width,
        ),
        _follower(
            side="trailing",
            chuck_z_mm=chuck,
            centre_z_mm=centre,
            engage_z_mm=chuck + sign * 40.0,
            offset_mm=offset,
            pad_width_mm=width,
        ),
    ):
        # Strictly engaged (x = 30 < e = 40) and exact boundary (x = 40 == e).
        assert_oracle(
            trailing,
            chuck + sign * 30.0,
            _follower_factor(30.0, offset),
            "follower engaged",
        )
        assert_oracle(
            trailing,
            chuck + sign * 40.0,
            _follower_factor(40.0, offset),
            "follower engaged",
        )
        # Disengaged (x = 60 > e = 40): bare chuck-and-tailstock pinned span.
        assert_oracle(
            trailing,
            chuck + sign * 60.0,
            60.0**2 * 40.0**2 / (3.0 * span),
            "before follower engagement",
        )
        # minimum_diameter_mm tighter than end_diameter_mm governs; larger does not inflate.
        assert_oracle(
            trailing,
            chuck + sign * 30.0,
            _follower_factor(30.0, offset),
            "follower engaged",
            minimum_diameter_mm=6.0,
        )
        assert_oracle(
            trailing,
            chuck + sign * 30.0,
            _follower_factor(30.0, offset),
            "follower engaged",
            minimum_diameter_mm=12.0,
        )

    # Leading follower: engaged on [d, span), bare tailstock on (0, d).
    leading = _leading_follower(
        chuck_z_mm=chuck,
        centre_z_mm=centre,
        disengage_z_mm=chuck + sign * 30.0,
        offset_mm=offset,
        pad_width_mm=width,
    )
    # Strictly engaged (x = 60 > d = 30, r = 40) and exact boundary (x = 30 == d, r = 70).
    assert_oracle(
        leading, chuck + sign * 60.0, _follower_factor(40.0, offset), "follower engaged"
    )
    assert_oracle(
        leading, chuck + sign * 30.0, _follower_factor(70.0, offset), "follower engaged"
    )
    # Disengaged (x = 20 < d = 30): bare chuck-and-tailstock pinned span.
    assert_oracle(
        leading,
        chuck + sign * 20.0,
        20.0**2 * 80.0**2 / (3.0 * span),
        "after follower disengagement",
    )

    # Exact pad/span and pad/chuck clearance boundaries pass.
    exact_trailing = _follower(
        chuck_z_mm=chuck,
        centre_z_mm=centre,
        engage_z_mm=chuck + sign * 96.0,
        offset_mm=2.0,
        pad_width_mm=4.0,
    )
    assert_oracle(
        exact_trailing,
        chuck + sign * 96.0,
        _follower_factor(96.0, 2.0),
        "follower engaged",
    )
    exact_leading = _leading_follower(
        chuck_z_mm=chuck,
        centre_z_mm=centre,
        disengage_z_mm=chuck + sign * 4.0,
        offset_mm=2.0,
        pad_width_mm=4.0,
    )
    assert_oracle(
        exact_leading,
        chuck + sign * 4.0,
        _follower_factor(96.0, 2.0),
        "follower engaged",
    )


def test_facing_slender_shaft_shoulder_passes_with_engaged_follower_where_tailstock_fails():
    cfg = load_config(None)
    # Slender shaft between centres (245 mm span, Ø7.9375 mm minor section),
    # mid-span relief shoulder finish facing against the 0.025 mm limit.
    tailstock = {"kind": "tailstock", "chuck_z_mm": 0.0, "centre_z_mm": 245.0}
    trailing_engaged = _follower(
        chuck_z_mm=0.0,
        centre_z_mm=245.0,
        engage_z_mm=180.0,
        offset_mm=8.0,
        pad_width_mm=4.0,
    )
    trailing_disengaged = _follower(
        chuck_z_mm=0.0,
        centre_z_mm=245.0,
        engage_z_mm=80.0,
        offset_mm=8.0,
        pad_width_mm=4.0,
    )
    leading_engaged = _leading_follower(
        chuck_z_mm=0.0,
        centre_z_mm=245.0,
        disengage_z_mm=106.68,
        offset_mm=8.0,
        pad_width_mm=4.0,
    )
    leading_disengaged = _leading_follower(
        chuck_z_mm=0.0,
        centre_z_mm=245.0,
        disengage_z_mm=150.0,
        offset_mm=8.0,
        pad_width_mm=4.0,
    )
    shoulder = _facing_cut(
        name="mid-span relief shoulder",
        phase="finish",
        cut_z_mm=106.68,
        start_diameter_mm=12.7,
        end_diameter_mm=7.9375,
        max_axial_doc_mm=0.127,
        feed_mm_rev=0.0508,
    )
    # Bare tailstock and disengaged follower both fail the 0.025 mm finish limit.
    with pytest.raises(
        TurningError,
        match=r"estimated transverse facing bending .* exceeds limit 0\.025 mm "
        r"at Z 106\.68 mm \(chuck and tailstock\)",
    ):
        check_turning_deflection(_mode_plan("facing", shoulder, support=tailstock), cfg)
    with pytest.raises(
        TurningError,
        match=r"at Z 106\.68 mm \(before follower engagement\)",
    ):
        check_turning_deflection(
            _mode_plan("facing", shoulder, support=trailing_disengaged), cfg
        )
    with pytest.raises(
        TurningError,
        match=r"at Z 106\.68 mm \(after follower disengagement\)",
    ):
        check_turning_deflection(
            _mode_plan("facing", shoulder, support=leading_disengaged), cfg
        )
    # Engaged trailing and leading follow rests pass at setup or operation level.
    check_turning_deflection(
        _mode_plan("facing", shoulder, support=trailing_engaged), cfg
    )
    check_turning_deflection(
        _mode_plan("facing", shoulder, support=leading_engaged), cfg
    )
    check_turning_deflection(
        _mode_plan(
            "facing",
            shoulder,
            support=tailstock,
            op_support=leading_engaged,
        ),
        cfg,
    )
    # Setup-level follower overridden to chuck_only on an end-facing op passes.
    check_turning_deflection(
        _mode_plan(
            "facing",
            _facing_cut(cut_z_mm=12.7, start_diameter_mm=12.7),
            support=leading_engaged,
            op_support={"kind": "chuck_only", "chuck_z_mm": 0.0},
        ),
        cfg,
    )


@pytest.mark.parametrize(
    ("support", "cut_changes", "message"),
    [
        # Facing to centre (end_diameter_mm = 0 or omitted) refuses on follower.
        (
            _follower(),
            {"cut_z_mm": 30.0, "end_diameter_mm": 0.0},
            r"facing to centre \(end_diameter_mm = 0\) contradicts follower support",
        ),
        (
            _leading_follower(),
            {"cut_z_mm": 30.0, "end_diameter_mm": 0.0},
            r"facing to centre \(end_diameter_mm = 0\) contradicts follower support",
        ),
        # cut_z_mm outside or on chuck/centre endpoints (both Z signs).
        (
            _follower(),
            {"cut_z_mm": 0.0, "end_diameter_mm": 8.0},
            "strictly within the chuck-to-centre span",
        ),
        (
            _follower(),
            {"cut_z_mm": 100.0, "end_diameter_mm": 8.0},
            "strictly within the chuck-to-centre span",
        ),
        (
            _follower(),
            {"cut_z_mm": -5.0, "end_diameter_mm": 8.0},
            "strictly within the chuck-to-centre span",
        ),
        (
            _leading_follower(),
            {"cut_z_mm": 105.0, "end_diameter_mm": 8.0},
            "strictly within the chuck-to-centre span",
        ),
        (
            _leading_follower(chuck_z_mm=100.0, centre_z_mm=0.0, disengage_z_mm=70.0),
            {"cut_z_mm": 100.0, "end_diameter_mm": 8.0},
            "strictly within the chuck-to-centre span",
        ),
        (
            _leading_follower(chuck_z_mm=100.0, centre_z_mm=0.0, disengage_z_mm=70.0),
            {"cut_z_mm": -1.0, "end_diameter_mm": 8.0},
            "strictly within the chuck-to-centre span",
        ),
        # Trailing pad band exceeding span, e < 0, or offset < width / 2.
        (
            _follower(engage_z_mm=91.0, offset_mm=8.0, pad_width_mm=4.0),
            {"cut_z_mm": 30.0, "end_diameter_mm": 8.0},
            "pad band must fit within the chuck-to-centre span",
        ),
        (
            _follower(engage_z_mm=-1.0),
            {"cut_z_mm": 30.0, "end_diameter_mm": 8.0},
            "pad band must fit within the chuck-to-centre span",
        ),
        (
            _follower(offset_mm=1.9, pad_width_mm=4.0),
            {"cut_z_mm": 30.0, "end_diameter_mm": 8.0},
            "pad band",
        ),
        # Leading pad band crossing chuck (both Z signs), d >= span, or offset < width / 2.
        (
            _leading_follower(disengage_z_mm=9.9, offset_mm=8.0, pad_width_mm=4.0),
            {"cut_z_mm": 30.0, "end_diameter_mm": 8.0},
            "clear of the chuck",
        ),
        (
            _leading_follower(chuck_z_mm=100.0, centre_z_mm=0.0, disengage_z_mm=91.0),
            {"cut_z_mm": 50.0, "end_diameter_mm": 8.0},
            "clear of the chuck",
        ),
        (
            _leading_follower(disengage_z_mm=100.0),
            {"cut_z_mm": 30.0, "end_diameter_mm": 8.0},
            "before centre_z_mm",
        ),
        (
            _leading_follower(offset_mm=1.9, pad_width_mm=4.0),
            {"cut_z_mm": 30.0, "end_diameter_mm": 8.0},
            "pad band",
        ),
        # Unknown side, mixed engage_z_mm / disengage_z_mm, zero span.
        (
            _leading_follower(side="front"),
            {"cut_z_mm": 30.0, "end_diameter_mm": 8.0},
            r"side: expected trailing or leading",
        ),
        (
            _leading_follower(engage_z_mm=40.0),
            {"cut_z_mm": 30.0, "end_diameter_mm": 8.0},
            r"unknown field\(s\): engage_z_mm",
        ),
        (
            _follower(disengage_z_mm=20.0),
            {"cut_z_mm": 30.0, "end_diameter_mm": 8.0},
            r"unknown field\(s\): disengage_z_mm",
        ),
        (
            _follower(side="trailing", disengage_z_mm=20.0),
            {"cut_z_mm": 30.0, "end_diameter_mm": 8.0},
            r"unknown field\(s\): disengage_z_mm",
        ),
        (
            _follower(centre_z_mm=0.0),
            {"cut_z_mm": 30.0, "end_diameter_mm": 8.0},
            "centre_z_mm must differ from chuck_z_mm",
        ),
    ],
)
def test_facing_follower_validation_rejections(support, cut_changes, message):
    cut = _facing_cut(
        start_diameter_mm=16.0,
        max_axial_doc_mm=0.25,
        **cut_changes,
    )
    with pytest.raises(TurningError, match=message):
        check_turning_deflection(
            _mode_plan("facing", cut, support=support), load_config(None)
        )


# --- Single-point threading ---


def test_threading_passes_and_analytic_oracle(tmp_path):
    cfg = load_config(None)
    # M10x1.5 rough & finish on short chuck_only overhang pass cleanly.
    check_turning_deflection(_mode_plan("threading", _threading_cut()), cfg)
    check_turning_deflection(
        _mode_plan(
            "threading",
            _threading_cut(
                name="M10x1.5 finish", phase="finish", max_pass_depth_mm=0.02
            ),
        ),
        cfg,
    )
    # Tailstock and follower rest both work on threading.
    tailstock = {"kind": "tailstock", "chuck_z_mm": 0.0, "centre_z_mm": 50.0}
    check_turning_deflection(
        _mode_plan(
            "threading",
            _threading_cut(
                start_z_mm=35.0,
                end_z_mm=20.0,
                major_diameter_mm=6.35,
                pitch_mm=1.27,
                max_pass_depth_mm=0.05,
            ),
            support=tailstock,
        ),
        cfg,
    )
    # Analytic oracle verifying 60-deg V-groove area, root diameter, and cantilever bending.
    config_path = _oracle_config(tmp_path)
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        + "[threading]\nrough_mm=1.0\nfinish_mm=1.0\nradial_ratio=0.6\n"
        "depth_factor=0.61343\nrough_pass_depth_fraction=0.35\n"
        "finish_pass_depth_fraction=0.15\n",
        encoding="utf-8",
    )
    ocfg = load_config(config_path)
    pitch = 1.5
    h = 0.61343 * pitch
    dd = 0.15
    root_dia = 10.0 - 2 * h
    area_in2 = (dd * (2 * h - dd) / math.sqrt(3)) / (25.4**2)
    ft = 396000.0 * area_in2 * 4.4482216152605
    fr = ft * 0.6
    expected = fr * 20.0**3 / (3 * 200000 * math.pi * root_dia**4 / 64)
    cut = _threading_cut(max_deflection_mm=expected * 1.000001)
    check_turning_deflection(_mode_plan("threading", cut), ocfg)
    cut["max_deflection_mm"] = expected * 0.999999
    with pytest.raises(TurningError) as caught:
        check_turning_deflection(_mode_plan("threading", cut), ocfg)
    assert "estimated radial threading bending" in str(caught.value)
    assert "over Z 20..5 mm" in str(caught.value)
    assert "whole traverse" not in str(caught.value)

    # Overriding flank_half_angle_deg scales V-groove area by tan(angle)/tan(30 deg).
    whitworth = tmp_path / "whitworth.toml"
    whitworth.write_text(
        config_path.read_text(encoding="utf-8") + "flank_half_angle_deg=27.5\n",
        encoding="utf-8",
    )
    scale = math.tan(math.radians(27.5)) / math.tan(math.radians(30.0))
    wcut = _threading_cut(max_deflection_mm=expected * scale * 1.000001)
    check_turning_deflection(_mode_plan("threading", wcut), load_config(whitworth))
    wcut["max_deflection_mm"] = expected * scale * 0.999999
    with pytest.raises(TurningError, match="estimated radial threading bending"):
        check_turning_deflection(_mode_plan("threading", wcut), load_config(whitworth))


def test_threading_pass_depth_kept_range_and_bending_refusals():
    cfg = load_config(None)
    # Rough pass > 35% of thread depth refuses.
    with pytest.raises(
        TurningError, match=r"exceeds threading\.rough_pass_depth_fraction"
    ):
        check_turning_deflection(
            _mode_plan("threading", _threading_cut(max_pass_depth_mm=0.35)), cfg
        )
    # Finish pass > 15% of thread depth refuses.
    with pytest.raises(
        TurningError, match=r"exceeds threading\.finish_pass_depth_fraction"
    ):
        check_turning_deflection(
            _mode_plan(
                "threading", _threading_cut(phase="finish", max_pass_depth_mm=0.15)
            ),
            cfg,
        )
    # Pitch larger than major diameter refuses nonpositive root.
    with pytest.raises(TurningError, match="nonpositive root diameter"):
        check_turning_deflection(
            _mode_plan(
                "threading",
                _threading_cut(
                    major_diameter_mm=2.0, pitch_mm=2.0, max_pass_depth_mm=0.1
                ),
            ),
            cfg,
        )
    # Slender unsupported shaft bends beyond limit.
    with pytest.raises(TurningError, match="estimated radial threading bending"):
        check_turning_deflection(
            _mode_plan(
                "threading",
                _threading_cut(
                    start_z_mm=45.0,
                    end_z_mm=30.0,
                    major_diameter_mm=6.35,
                    pitch_mm=1.27,
                    max_pass_depth_mm=0.05,
                ),
            ),
            cfg,
        )
    # Optional kept range narrows the checked extent (e.g. run-in stub at Z45).
    kept_cut = _threading_cut(
        start_z_mm=45.0,
        end_z_mm=5.0,
        kept_start_z_mm=15.0,
        kept_end_z_mm=5.0,
        major_diameter_mm=6.35,
        pitch_mm=1.27,
        max_pass_depth_mm=0.05,
    )
    check_turning_deflection(_mode_plan("threading", kept_cut), cfg)
    with pytest.raises(
        TurningError,
        match=r"over kept Z 15\.\.5 mm; whole traverse .* at Z 45 mm",
    ):
        check_turning_deflection(
            _mode_plan("threading", dict(kept_cut, max_deflection_mm=1e-9)), cfg
        )
    # Only one of kept_start_z_mm / kept_end_z_mm refuses.
    with pytest.raises(TurningError, match="must be declared together"):
        check_turning_deflection(
            _mode_plan("threading", _threading_cut(kept_start_z_mm=15.0)), cfg
        )
    # Light finish spring pass below 0.001 in bounds conservatively at row 1.
    with pytest.raises(TurningError, match=r"bounded at the 0\.001 in table row"):
        check_turning_deflection(
            _mode_plan(
                "threading",
                _threading_cut(
                    phase="finish", max_pass_depth_mm=0.0127, max_deflection_mm=1e-9
                ),
            ),
            cfg,
        )
    # Threading refusal distinguishes root diameter vs thinner minimum_diameter_mm.
    with pytest.raises(TurningError, match=r"model diameter 4 mm"):
        check_turning_deflection(
            _mode_plan(
                "threading",
                _threading_cut(minimum_diameter_mm=4.0, max_deflection_mm=1e-9),
            ),
            cfg,
        )
    with pytest.raises(TurningError, match=r"model root diameter 8\.15971 mm"):
        check_turning_deflection(
            _mode_plan("threading", _threading_cut(max_deflection_mm=1e-9)), cfg
        )


def test_setup_turning_support_is_validated_even_when_ops_override_or_other():
    cfg = load_config(None)
    # Incomplete setup turning_support (missing chuck_z_mm/centre_z_mm) refuses
    # even when the active op overrides it with a valid chuck_only table.
    plan = _mode_plan(
        "parting",
        _parting_cut(),
        support={"kind": "tailstock"},
        op_support={"kind": "chuck_only", "chuck_z_mm": 0.0},
    )
    with pytest.raises(TurningError, match=r"turning_support\.chuck_z_mm"):
        check_turning_deflection(plan, cfg)
    # Also refuses when all operations in the lathe setup are cut_kind = "other".
    other_plan = _plan(support={"kind": "tailstock", "chuck_z_mm": 0.0})
    other_plan.data["setups"][0]["operations"] = [{"cut_kind": "other"}]
    with pytest.raises(TurningError, match=r"turning_support\.centre_z_mm"):
        check_turning_deflection(other_plan, cfg)
    # Programmatic turning_support: None on a boring op refuses as non-table
    # instead of silently dropping setup support.
    boring_none = _mode_plan(
        "boring",
        _boring_cut(),
        support={"kind": "tailstock", "chuck_z_mm": 0.0, "centre_z_mm": 80.0},
    )
    boring_none.data["setups"][0]["operations"][0]["turning_support"] = None
    with pytest.raises(TurningError, match=r"Op 10\.turning_support: expected a table"):
        check_turning_deflection(boring_none, cfg)

    # Valid unused setup-level leading follower passes when ops override or are other.
    valid_unused = _mode_plan(
        "parting",
        _parting_cut(),
        support=_leading_follower(),
        op_support={"kind": "chuck_only", "chuck_z_mm": 0.0},
    )
    check_turning_deflection(valid_unused, cfg)
    valid_other = _plan(support=_leading_follower())
    valid_other.data["setups"][0]["operations"] = [{"cut_kind": "other"}]
    check_turning_deflection(valid_other, cfg)

    # Invalid unused setup-level leading follower (and invalid side) still refuses.
    for bad_support, pattern in (
        (_leading_follower(side="front"), r"side: expected trailing or leading"),
        (_leading_follower(engage_z_mm=40), r"unknown field\(s\): engage_z_mm"),
        (
            {
                "kind": "follower",
                "side": "leading",
                "chuck_z_mm": 0.0,
                "centre_z_mm": 100.0,
                "offset_mm": 8.0,
                "pad_width_mm": 4.0,
            },
            r"turning_support\.disengage_z_mm",
        ),
        (_leading_follower(offset_mm=1.0, pad_width_mm=4.0), "pad band"),
        (_leading_follower(disengage_z_mm=9.0), "clear of the chuck"),
        (_leading_follower(disengage_z_mm=100.0), "before centre_z_mm"),
        (
            {
                "kind": "tailstock",
                "chuck_z_mm": 0.0,
                "centre_z_mm": 100.0,
                "side": "leading",
            },
            r"unknown field\(s\): side",
        ),
        (_follower(disengage_z_mm=20.0), r"unknown field\(s\): disengage_z_mm"),
    ):
        overridden = _mode_plan(
            "parting",
            _parting_cut(),
            support=bad_support,
            op_support={"kind": "chuck_only", "chuck_z_mm": 0.0},
        )
        with pytest.raises(TurningError, match=pattern):
            check_turning_deflection(overridden, cfg)
        all_other = _plan(support=bad_support)
        all_other.data["setups"][0]["operations"] = [{"cut_kind": "other"}]
        with pytest.raises(TurningError, match=pattern):
            check_turning_deflection(all_other, cfg)


@pytest.mark.parametrize(
    "cut_kind", ["parting", "grooving", "boring", "facing", "threading"]
)
def test_turning_step_and_machine_other_contradictions_for_new_cut_kinds(cut_kind):
    cfg = load_config(None)
    # turning_step is strictly for longitudinal_turning.
    cut_by_kind = {
        "parting": _parting_cut(),
        "grooving": _grooving_cut(),
        "boring": _boring_cut(),
        "facing": _facing_cut(),
        "threading": _threading_cut(),
    }
    plan = _mode_plan(cut_kind, cut_by_kind[cut_kind])
    plan.data["setups"][0]["operations"][0]["turning_step"] = {
        "length_mm": 2.0,
        "load_diameter_mm": 10.0,
    }
    with pytest.raises(
        TurningError, match=f"cut_kind {cut_kind} contradicts turning_step"
    ):
        check_turning_deflection(plan, cfg)
    # Non-lathe machine_kind contradicts any active cut_kind.
    other_plan = _mode_plan(cut_kind, cut_by_kind[cut_kind], include_support=False)
    other_plan.data["setups"][0]["machine_kind"] = "other"
    other_plan.data["setups"][0]["operations"][0].pop("turning_cuts")
    with pytest.raises(
        TurningError, match="machine_kind other contradicts turning data"
    ):
        check_turning_deflection(other_plan, cfg)


def test_cut_kind_other_rejects_operation_turning_support():
    plan = _plan()
    setup = plan.data["setups"][0]
    setup["operations"] = [
        {
            "cut_kind": "other",
            "turning_support": {"kind": "chuck_only", "chuck_z_mm": 0},
        }
    ]
    with pytest.raises(
        TurningError, match="cut_kind other contradicts turning_support"
    ):
        check_turning_deflection(plan, load_config(None))


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ("[parting]\nblade_clearance_mm=-0.1\n", "must be >= 0"),
        ("[parting]\nbuckling_safety_factor=0.5\n", "must be >= 1"),
        ("[boring]\nmin_bore_ratio=1.0\n", "must be > 1"),
        ("[boring]\nholder_clearance_mm=-1\n", "must be >= 0"),
        ("[threading]\nrough_pass_depth_fraction=1.2\n", "must be <= 1"),
        ("[threading]\nflank_half_angle_deg=90.0\n", "must be < 90"),
        (
            "[threading]\nflank_half_angle_deg=60.0\n",
            "groove crest width cannot exceed pitch",
        ),
        ("[threading]\nflank_half_angle_deg=0.0\n", "expected a positive number"),
        (
            "[threading]\nrough_pass_depth_fraction=0.2\nfinish_pass_depth_fraction=0.3\n",
            "must not exceed rough_pass_depth_fraction",
        ),
    ],
)
def test_new_config_sections_validate_bounds(tmp_path, override, message):
    path = tmp_path / "bad.toml"
    path.write_text(override, encoding="utf-8")
    with pytest.raises(TurningError, match=message):
        load_config(path)
