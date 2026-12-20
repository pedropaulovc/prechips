from pathlib import Path

import pytest

from prechips import gauges
from prechips.cad import CadData
from prechips.checks import CheckError
from prechips.cli import main
from prechips.traveler import LoadedPlan, load_plan

PLAN = """\
shop = "shop.toml"
title = "Test part"
part = "T1"
revision = "A"
material = "Steel"
stock = "Authored blank"

[[tools]]
id = "bit"
description = "HSS bit"

[[setups]]
title = "Turn"
machine = "Manual lathe"
{setup}

[[setups.operations]]
instruction = "Rough."

[[setups.operations]]
instruction = "Finish."
{operation}
"""

SHOP = """\
[gauges.micrometers]
range_mm = [0.0, 25.0]
resolution_mm = 0.002
"""

INSPECTED = (
    'inspection = "Ø6.33–6.35."\n'
    'gauge_checks = [{ gauge = "micrometers", band_mm = [6.33, 6.35] }]'
)


def prepare(tmp_path, *, setup="", operation=INSPECTED, shop=SHOP):
    plan = tmp_path / "plan.toml"
    plan.write_text(PLAN.format(setup=setup, operation=operation), encoding="utf-8")
    (tmp_path / "shop.toml").write_text(shop, encoding="utf-8")
    profile = tmp_path / "gauges.toml"
    profile.write_text(
        'name = "Gauges"\nfeatures = []\nenforce = ["gauge_capability"]\n'
    )
    return plan, profile


def run(tmp_path, **kwargs):
    plan, profile = prepare(tmp_path, **kwargs)
    out = tmp_path / "out.html"
    args = ["traveler", str(plan), "--out", str(out), "--profile", str(profile)]
    return main(args), out


def refusal(tmp_path, **kwargs) -> str:
    plan, _ = prepare(tmp_path, **kwargs)
    with pytest.raises(CheckError) as error:
        gauges.check(load_plan(plan))
    return str(error.value)


def test_cli_passes_silently_and_refuses_before_output(tmp_path, capsys):
    status, out = run(tmp_path)
    assert status == 0
    assert "gauge" not in out.read_text(encoding="utf-8").lower()
    out.unlink()
    status, out = run(tmp_path, shop=SHOP.replace("25.0", "6.34"))
    assert status == 2
    assert not out.exists()
    assert "gauge_capability: setup 1 (Turn), Op 20" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("band", "message"),
    [
        ("[0.0, 25.0]", None),
        ("[-0.001, 6.35]", "outside shop.gauges.micrometers range 0–25 mm"),
        ("[6.33, 25.001]", "outside shop.gauges.micrometers range 0–25 mm"),
        ("[6.33, 6.332]", None),
        ("[0.3, 0.302]", None),
        ("[6.33, 6.3319]", "resolution 0.002 mm exceeds band 6.33–6.3319 mm"),
        ("[6.33, 6.33]", "resolution 0.002 mm exceeds"),
    ],
)
def test_range_edges_and_resolution_rule(tmp_path, band, message):
    operation = (
        'inspection = "Size."\n'
        f'gauge_checks = [{{ gauge = "micrometers", band_mm = {band} }}]'
    )
    plan, _ = prepare(tmp_path, operation=operation)
    if message is None:
        gauges.check(load_plan(plan))
        return
    with pytest.raises(CheckError, match=message):
        gauges.check(load_plan(plan))


@pytest.mark.parametrize(
    ("setup", "operation", "message"),
    [
        ("", 'inspection = "Size."', "setup 1 (Turn), Op 20: inspection has no"),
        ("", 'gauge_checks = "other"', "Op 20: gauge_checks without inspection"),
        ('inspection = ["Runout."]', "", "setup 1 (Turn): inspection has no"),
        ('gauge_checks = "other"', "", "setup 1 (Turn): gauge_checks without"),
        ("", 'inspection = "Size."\ngauge_checks = []', 'expected "other"'),
        (
            "",
            'inspection = "Size."\ngauge_checks = [{ gauge = "calipers", band_mm = [1, 2] }]',
            "unknown shop gauges reference 'calipers'",
        ),
    ],
)
def test_strict_coverage(tmp_path, setup, operation, message):
    assert message in refusal(tmp_path, setup=setup, operation=operation)


def test_other_and_setup_declarations_pass(tmp_path):
    plan, _ = prepare(
        tmp_path,
        setup='inspection = ["Finish visual."]\ngauge_checks = "other"',
        operation='inspection = "Ra ≤1.6 µm."\ngauge_checks = "other"',
    )
    gauges.check(load_plan(plan))
    setup_plan, _ = prepare(
        tmp_path,
        setup=(
            'inspection = ["Runout <= 0.0127 mm."]\n'
            'gauge_checks = [{ gauge = "dti", max_mm = 0.0127 }]'
        ),
        operation='inspection = "Angle."\ngauge_checks = [{ gauge = "protractor", band_deg = [44.0, 46.0] }]',
        shop=RICH_SHOP,
    )
    gauges.check(load_plan(setup_plan))


RICH_SHOP = """\
[gauges.micrometers]
range_mm = [0.0, 76.2]
resolution_mm = 0.00254

[gauges.mic-1-2]
range_mm = [25.4, 50.8]
resolution_mm = 0.00254

[gauges.calipers]
range_mm = [0.0, 152.4]
resolution_mm = 0.0127

[gauges.dti]
range_mm = [0.0, 0.14]
resolution_mm = 0.001

[gauges.dial-coarse]
range_mm = [0.0, 25.4]
resolution_mm = 0.0254

[gauges.dial-no-range]
resolution_mm = 0.0254

[gauges.feeler-gauges]
range_mm = [0.0381, 0.889]
resolution_mm = 0.0254

[gauges.steel-rule]
range_mm = [0.0, 1219.2]
resolution_mm = 0.396875

[gauges.pin-gauges]
range_mm = [0.2794, 12.7]
resolution_mm = 0.0254

[gauges.zz-pair]
kind = "go_nogo"
sizes_mm = [7.9629, 7.9756]

[gauges.single-nogo]
kind = "go_nogo"
sizes_mm = [10.16]

[gauges.dup-sizes]
sizes_mm = [1.524, 1.524]

[gauges.tight-sizes]
sizes_mm = [1.5239991, 1.5240009]

[gauges.radius-pair]
kind = "radius"
sizes_mm = [1.524, 2.032]

[gauges.radius-frac]
kind = "radius"
sizes_mm = [0.79375, 1.190625, 1.5875, 1.984375, 2.38125]

[gauges.radius-range]
kind = "radius"
range_mm = [0.79375, 6.35]
resolution_mm = 0.396875

[gauges.protractor]
range_deg = [0.0, 180.0]
resolution_deg = 1.0

[gauges.angle-gauge]
kind = "angular"
range_deg = [0.0, 90.0]
resolution_deg = 0.1

[gauges.angle-blocks]
kind = "angular"
sizes_deg = [15.0, 30.0, 45.0]

[gauges.thread-plug]
kind = "go_nogo"
"""


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        # Relative band width (with and without nominal_mm)
        ('{ gauge = "dti", band_width_mm = 0.0254 }', None),
        ('{ gauge = "dti", band_width_mm = 0.001 }', None),
        ('{ gauge = "dti", band_width_mm = 0.14 }', None),
        (
            '{ gauge = "dti", band_width_mm = 0.254 }',
            "band width 0.254 mm exceeds shop.gauges.dti span 0.14 mm",
        ),
        (
            '{ gauge = "calipers", band_width_mm = 0.01 }',
            "resolution 0.0127 mm exceeds band width 0.01 mm",
        ),
        ('{ gauge = "mic-1-2", band_width_mm = 0.05, nominal_mm = 30.0 }', None),
        (
            '{ gauge = "mic-1-2", band_width_mm = 0.05, nominal_mm = 19.05 }',
            "nominal 19.05 mm is outside shop.gauges.mic-1-2 range 25.4–50.8 mm",
        ),
        (
            '{ gauge = "mic-1-2", band_width_mm = 0.05, nominal_mm = 60.0 }',
            "nominal 60 mm is outside shop.gauges.mic-1-2 range 25.4–50.8 mm",
        ),
        # Relative mate-offset band (positive clearance, negative offset, symmetric)
        (
            '{ gauge = "micrometers", offset_band_mm = [0.0254, 0.05842], nominal_mm = 19.05 }',
            None,
        ),
        (
            '{ gauge = "micrometers", offset_band_mm = [-0.05842, -0.0254], nominal_mm = 19.05 }',
            None,
        ),
        ('{ gauge = "dti", offset_band_mm = [-0.0254, 0.0254] }', None),
        ('{ gauge = "micrometers", offset_band_mm = [0.0254, 0.02794] }', None),
        (
            '{ gauge = "calipers", offset_band_mm = [0.0254, 0.03556], nominal_mm = 12.7 }',
            "resolution 0.0127 mm exceeds offset band",
        ),
        (
            '{ gauge = "micrometers", offset_band_mm = [0.0254, 0.0254] }',
            "resolution 0.00254 mm exceeds offset band 0.0254–0.0254 mm width 0 mm",
        ),
        (
            '{ gauge = "dti", offset_band_mm = [-0.1, 0.1] }',
            "exceeds shop.gauges.dti span 0.14 mm",
        ),
        (
            '{ gauge = "micrometers", offset_band_mm = [0.05, 0.02] }',
            "expected low <= high",
        ),
        (
            '{ gauge = "micrometers", offset_band_mm = [0.0254, 0.05842], nominal_mm = 80.0 }',
            "nominal 80 mm is outside shop.gauges.micrometers range 0–76.2 mm",
        ),
        # Target band nominal + offset must fit range; bare offset must fit span
        (
            '{ gauge = "mic-1-2", offset_band_mm = [-0.05842, -0.0254], nominal_mm = 25.4 }',
            "target band .* is outside shop.gauges.mic-1-2 range 25.4–50.8 mm",
        ),
        (
            '{ gauge = "micrometers", offset_band_mm = [-10.0, -5.0], nominal_mm = 2.0 }',
            "target band -8–-3 mm .* is outside shop.gauges.micrometers range 0–76.2 mm",
        ),
        (
            '{ gauge = "micrometers", offset_band_mm = [0.0254, 0.05842], nominal_mm = 76.2 }',
            "target band .* is outside shop.gauges.micrometers range 0–76.2 mm",
        ),
        (
            '{ gauge = "mic-1-2", offset_band_mm = [-0.1, -0.05], nominal_mm = 25.5 }',
            None,
        ),
        (
            '{ gauge = "dti", offset_band_mm = [1.0, 1.05] }',
            "offset 1.05 mm exceeds shop.gauges.dti span 0.14 mm",
        ),
        (
            '{ gauge = "dti", offset_band_mm = [-0.2, -0.15] }',
            "offset 0.2 mm exceeds shop.gauges.dti span 0.14 mm",
        ),
        (
            '{ gauge = "dti", offset_band_mm = [0.04, 0.14] }',
            None,
        ),
        (
            '{ gauge = "radius-pair", band_width_mm = 0.5 }',
            "discrete sizes_mm and cannot check a relative band",
        ),
        (
            '{ gauge = "dial-no-range", band_width_mm = 0.05 }',
            "shop.gauges.dial-no-range.range_mm: required",
        ),
    ],
)
def test_relative_and_mate_offset_bands(tmp_path, entry, message):
    operation = f'inspection = "Relative."\ngauge_checks = [{entry}]'
    plan, _ = prepare(tmp_path, operation=operation, shop=RICH_SHOP)
    if message is None:
        gauges.check(load_plan(plan))
        return
    with pytest.raises(CheckError, match=message):
        gauges.check(load_plan(plan))


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        # One-sided upper bounds (TIR, feeler gap, discrete radius leaves)
        ('{ gauge = "dti", max_mm = 0.0127 }', None),
        ('{ gauge = "dti", max_mm = 0.001 }', None),
        ('{ gauge = "feeler-gauges", max_mm = 0.0508 }', None),
        (
            '{ gauge = "dti", max_mm = 0.2 }',
            "max limit 0.2 mm is outside shop.gauges.dti range 0–0.14 mm",
        ),
        (
            '{ gauge = "dti", max_mm = 0.0005 }',
            "resolution 0.001 mm exceeds max limit 0.0005 mm",
        ),
        (
            '{ gauge = "dial-coarse", max_mm = 0.0127 }',
            "resolution 0.0254 mm exceeds max limit 0.0127 mm",
        ),
        (
            '{ gauge = "feeler-gauges", max_mm = 0.0254 }',
            "max limit 0.0254 mm is outside shop.gauges.feeler-gauges range",
        ),
        ('{ gauge = "radius-pair", max_mm = 2.032 }', None),
        (
            '{ gauge = "radius-pair", max_mm = 1.9 }',
            "max limit 1.9 mm is not a shop.gauges.radius-pair size",
        ),
        (
            '{ gauge = "radius-pair", max_mm = 1.0 }',
            "max limit 1 mm is not a shop.gauges.radius-pair size",
        ),
        (
            '{ gauge = "radius-pair", max_mm = 5.0 }',
            "max limit 5 mm is not a shop.gauges.radius-pair size",
        ),
        ('{ gauge = "single-nogo", max_mm = 10.16 }', None),
        (
            '{ gauge = "single-nogo", max_mm = 10.0 }',
            "max limit 10 mm is not a shop.gauges.single-nogo size",
        ),
        # One-sided lower bounds (thickness, length, discrete leaves)
        ('{ gauge = "calipers", min_mm = 2.8448 }', None),
        ('{ gauge = "steel-rule", min_mm = 182.88 }', None),
        (
            '{ gauge = "calipers", min_mm = 182.88 }',
            "min limit 182.88 mm is outside shop.gauges.calipers range 0–152.4 mm",
        ),
        (
            '{ gauge = "steel-rule", min_mm = 0.254 }',
            "resolution 0.396875 mm exceeds min limit 0.254 mm",
        ),
        (
            '{ gauge = "mic-1-2", min_mm = 10.0 }',
            "min limit 10 mm is outside shop.gauges.mic-1-2 range 25.4–50.8 mm",
        ),
        ('{ gauge = "radius-pair", min_mm = 1.524 }', None),
        (
            '{ gauge = "radius-pair", min_mm = 1.8 }',
            "min limit 1.8 mm is not a shop.gauges.radius-pair size",
        ),
        (
            '{ gauge = "radius-pair", min_mm = 2.5 }',
            "min limit 2.5 mm is not a shop.gauges.radius-pair size",
        ),
        ('{ gauge = "dti", max_mm = 0 }', "expected a positive number in mm"),
        ('{ gauge = "calipers", min_mm = -1.0 }', "expected a positive number in mm"),
    ],
)
def test_one_sided_bounds(tmp_path, entry, message):
    operation = f'inspection = "Limit."\ngauge_checks = [{entry}]'
    plan, _ = prepare(tmp_path, operation=operation, shop=RICH_SHOP)
    if message is None:
        gauges.check(load_plan(plan))
        return
    with pytest.raises(CheckError, match=message):
        gauges.check(load_plan(plan))


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        # Angular graduated gauges (protractor, digital angle gauge)
        ('{ gauge = "protractor", band_deg = [44.0, 46.0] }', None),
        ('{ gauge = "protractor", band_deg = [89.0, 91.0] }', None),
        (
            '{ gauge = "protractor", band_deg = [44.5, 45.0] }',
            "resolution 1 deg exceeds band 44.5–45 deg width 0.5 deg",
        ),
        ('{ gauge = "angle-gauge", band_deg = [44.5, 45.0] }', None),
        (
            '{ gauge = "angle-gauge", band_deg = [88.0, 92.0] }',
            "band 88–92 deg is outside shop.gauges.angle-gauge range 0–90 deg",
        ),
        ('{ gauge = "angle-gauge", max_deg = 14.0 }', None),
        (
            '{ gauge = "angle-gauge", max_deg = 0.05 }',
            "resolution 0.1 deg exceeds max limit 0.05 deg",
        ),
        (
            '{ gauge = "angle-gauge", max_deg = 95.0 }',
            "max limit 95 deg is outside shop.gauges.angle-gauge range 0–90 deg",
        ),
        ('{ gauge = "angle-gauge", min_deg = 5.0 }', None),
        ('{ gauge = "angle-gauge", band_width_deg = 0.5 }', None),
        (
            '{ gauge = "angle-gauge", offset_band_deg = [-0.5, 0.5], nominal_deg = 45.0 }',
            None,
        ),
        (
            '{ gauge = "angle-gauge", offset_band_deg = [-0.5, 0.5], nominal_deg = 100.0 }',
            "nominal 100 deg is outside shop.gauges.angle-gauge range 0–90 deg",
        ),
        (
            '{ gauge = "angle-gauge", offset_band_deg = [-2.0, 2.0], nominal_deg = 90.0 }',
            "target band 88–92 deg .* is outside shop.gauges.angle-gauge range 0–90 deg",
        ),
        (
            '{ gauge = "angle-gauge", band_width_deg = 0.05 }',
            "resolution 0.1 deg exceeds band width 0.05 deg",
        ),
        # Discrete angular blocks
        ('{ gauge = "angle-blocks", band_deg = [15.0, 45.0] }', None),
        ('{ gauge = "angle-blocks", max_deg = 30.0 }', None),
        (
            '{ gauge = "angle-blocks", max_deg = 22.5 }',
            "max limit 22.5 deg is not a shop.gauges.angle-blocks size",
        ),
        (
            '{ gauge = "angle-blocks", band_deg = [20.0, 40.0] }',
            "needs at least two distinct sizes inside band 20–40 deg",
        ),
        (
            '{ gauge = "angle-blocks", band_deg = [0.0, 400.0] }',
            "band 0–400 deg is outside 0–360 deg",
        ),
        ('{ gauge = "angle-blocks", go_deg = 45.0 }', None),
        (
            '{ gauge = "angle-blocks", go_deg = 22.5 }',
            "go_deg 22.5 deg is not a shop.gauges.angle-blocks size",
        ),
        # Cross-unit mismatches
        (
            '{ gauge = "angle-gauge", band_mm = [1.0, 2.0] }',
            "shop.gauges.angle-gauge is an angular gauge",
        ),
        (
            '{ gauge = "protractor", max_mm = 1.0 }',
            "shop.gauges.protractor is an angular gauge",
        ),
        (
            '{ gauge = "micrometers", band_deg = [44.0, 46.0] }',
            "shop.gauges.micrometers is a linear gauge",
        ),
        (
            '{ gauge = "radius-pair", band_deg = [44.0, 46.0] }',
            "shop.gauges.radius-pair is a radius gauge",
        ),
    ],
)
def test_angular_gauges_and_unit_mismatches(tmp_path, entry, message):
    operation = f'inspection = "Angle."\ngauge_checks = [{entry}]'
    plan, _ = prepare(tmp_path, operation=operation, shop=RICH_SHOP)
    if message is None:
        gauges.check(load_plan(plan))
        return
    with pytest.raises(CheckError, match=message):
        gauges.check(load_plan(plan))


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        # Discrete radius leaves and graduated radius set
        ('{ gauge = "radius-pair", band_mm = [1.524, 2.032] }', None),
        (
            '{ gauge = "radius-pair", band_mm = [1.6, 2.032] }',
            "needs at least two distinct sizes inside band 1.6–2.032 mm",
        ),
        (
            '{ gauge = "dup-sizes", band_mm = [1.5, 1.6] }',
            "needs at least two distinct sizes inside band 1.5–1.6 mm",
        ),
        (
            '{ gauge = "tight-sizes", band_mm = [1.524, 1.524] }',
            "band 1.524–1.524 mm has zero width",
        ),
        (
            '{ gauge = "radius-pair", band_mm = [-1.0, 3.0] }',
            "band -1–3 mm is outside non-negative mm",
        ),
        ('{ gauge = "radius-frac", band_mm = [1.524, 2.032] }', None),
        (
            '{ gauge = "radius-frac", band_mm = [1.778, 2.286] }',
            "needs at least two distinct sizes inside band 1.778–2.286 mm",
        ),
        ('{ gauge = "radius-range", band_mm = [2.794, 3.302] }', None),
        (
            '{ gauge = "radius-range", band_mm = [1.524, 1.778] }',
            "resolution 0.396875 mm exceeds band",
        ),
        # Sized GO / NO-GO on graduated pin/feeler sets (internal & external)
        ('{ gauge = "pin-gauges", go_mm = 4.9784, nogo_mm = 5.08 }', None),
        ('{ gauge = "pin-gauges", go_mm = 6.35, nogo_mm = 6.2992 }', None),
        ('{ gauge = "pin-gauges", nogo_mm = 3.2258 }', None),
        ('{ gauge = "pin-gauges", go_mm = 1.5875 }', None),
        ('{ gauge = "feeler-gauges", nogo_mm = 0.0508 }', None),
        (
            '{ gauge = "pin-gauges", go_mm = 7.9629, nogo_mm = 7.9756 }',
            "resolution 0.0254 mm exceeds go/nogo span 7.9629–7.9756 mm width 0.0127 mm",
        ),
        (
            '{ gauge = "pin-gauges", go_mm = 5.0, nogo_mm = 5.0 }',
            "go_mm and nogo_mm must differ",
        ),
        (
            '{ gauge = "pin-gauges", nogo_mm = 15.0 }',
            "nogo_mm 15 mm is outside shop.gauges.pin-gauges range",
        ),
        (
            '{ gauge = "feeler-gauges", nogo_mm = 0.0254 }',
            "nogo_mm 0.0254 mm is outside shop.gauges.feeler-gauges range",
        ),
        (
            '{ gauge = "steel-rule", go_mm = 0.254 }',
            "resolution 0.396875 mm exceeds go_mm 0.254 mm",
        ),
        # Sized GO / NO-GO on discrete pin/radius gauges
        ('{ gauge = "zz-pair", go_mm = 7.9629, nogo_mm = 7.9756 }', None),
        ('{ gauge = "zz-pair", go_mm = 7.9756, nogo_mm = 7.9629 }', None),
        ('{ gauge = "zz-pair", band_mm = [7.9629, 7.9756] }', None),
        ('{ gauge = "single-nogo", nogo_mm = 10.16 }', None),
        (
            '{ gauge = "single-nogo", go_mm = 10.1599991, nogo_mm = 10.1600009 }',
            "go_mm and nogo_mm match the same shop.gauges.single-nogo size",
        ),
        ('{ gauge = "radius-pair", go_mm = 1.524, nogo_mm = 2.032 }', None),
        ('{ gauge = "radius-pair", go_mm = 1.5240005, nogo_mm = 2.032 }', None),
        (
            '{ gauge = "radius-pair", go_mm = 1.5875 }',
            "go_mm 1.5875 mm is not a shop.gauges.radius-pair size",
        ),
        # Fixed attribute GO / NO-GO
        ('{ gauge = "thread-plug", kind = "go_nogo" }', None),
        (
            '{ gauge = "micrometers", kind = "go_nogo" }',
            'shop.gauges.micrometers is not kind = "go_nogo"',
        ),
        (
            '{ gauge = "zz-pair", kind = "go_nogo" }',
            "shop.gauges.zz-pair declares sizes_mm",
        ),
        (
            '{ gauge = "thread-plug", band_mm = [1.0, 2.0] }',
            "shop.gauges.thread-plug is a fixed go_nogo gauge with no sizes_mm",
        ),
        (
            '{ gauge = "thread-plug", kind = "visual" }',
            'expected "go_nogo"',
        ),
    ],
)
def test_radius_and_go_nogo_checks(tmp_path, entry, message):
    operation = f'inspection = "Feature."\ngauge_checks = [{entry}]'
    plan, _ = prepare(tmp_path, operation=operation, shop=RICH_SHOP)
    if message is None:
        gauges.check(load_plan(plan))
        return
    with pytest.raises(CheckError, match=message):
        gauges.check(load_plan(plan))


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ("1", "expected a table with gauge and a check mode"),
        ("{ band_mm = [1.0, 2.0] }", "expected a table with gauge and a check mode"),
        ('{ gauge = "micrometers" }', "missing check mode"),
        (
            '{ gauge = "micrometers", band = [1.0, 2.0] }',
            "unknown field\\(s\\): band",
        ),
        (
            '{ gauge = "micrometers", min_mm = 1.0, max_mm = 2.0 }',
            "declare band_mm instead of both min_mm and max_mm",
        ),
        (
            '{ gauge = "angle-gauge", min_deg = 10.0, max_deg = 20.0 }',
            "declare band_deg instead of both min_deg and max_deg",
        ),
        (
            '{ gauge = "micrometers", nominal_mm = 10.0 }',
            "nominal_mm requires band_width_mm or offset_band_mm",
        ),
        (
            '{ gauge = "micrometers", band_mm = [1.0, 2.0], max_mm = 2.0 }',
            "conflicting check fields",
        ),
        (
            '{ gauge = "micrometers", band_width_mm = 0.05, offset_band_mm = [0.01, 0.06] }',
            "conflicting check fields",
        ),
        (
            '{ gauge = "micrometers", band_mm = [1.0, 2.0], nominal_mm = 1.5 }',
            "conflicting check fields",
        ),
        (
            '{ gauge = "micrometers", band_mm = [1.0, 2.0], band_deg = [10.0, 20.0] }',
            "conflicting check fields",
        ),
        (
            '{ gauge = "micrometers", band_width_mm = 0.05, nominal_deg = 45.0 }',
            "conflicting check fields",
        ),
        (
            '{ gauge = "pin-gauges", go_mm = 5.0, nogo_deg = 45.0 }',
            "conflicting check fields",
        ),
        (
            '{ gauge = "thread-plug", kind = "go_nogo", go_mm = 5.0 }',
            "conflicting check fields",
        ),
        (
            '{ gauge = "micrometers", band_mm = [true, 2.0] }',
            "expected \\[low, high\\] as two finite numbers in mm",
        ),
        (
            '{ gauge = "dti", max_mm = true }',
            "expected a positive number in mm",
        ),
        (
            '{ gauge = "dti", band_width_mm = 0.05, nominal_mm = true }',
            "expected a finite number in mm",
        ),
    ],
)
def test_entry_validation_and_conflicting_fields(tmp_path, entry, message):
    operation = f'inspection = "Bad."\ngauge_checks = [{entry}]'
    plan, _ = prepare(tmp_path, operation=operation, shop=RICH_SHOP)
    with pytest.raises(CheckError, match=message):
        gauges.check(load_plan(plan))


def test_bindings_and_availability_work_with_new_gauge_modes(tmp_path):
    inventory = tmp_path / "inventory.toml"
    inventory.write_text(
        '[tools.bit]\nstatus = "on_hand"\n'
        '[gauges.micrometers]\nstatus = "on_hand"\n'
        '[gauges.dti]\nstatus = "on_hand"\n'
        '[gauges.angle-gauge]\nstatus = "on_hand"\n'
        '[gauges.thread-plug]\nstatus = "on_hand"\n',
        encoding="utf-8",
    )
    shop_text = (
        '[sheet]\ninventory = "inventory.toml"\n'
        '[tools.bit]\ndescription = "HSS bit"\n' + RICH_SHOP
    )
    plan_text = """\
shop = "shop.toml"
title = "Test part"
part = "T1"
revision = "A"
material = "Steel"
stock = "Authored blank"

[parameters]
clear_min_mm = 0.0254
clear_max_mm = 0.05842
mate_nom_mm = 19.05
tir_max_mm = 0.0127
bend_min_deg = 88.0
bend_max_deg = 90.0
springback_max_deg = 14.0

[[tools]]
id = "bit"
ref = "bit"

[[setups]]
title = "Inspect"
machine = "Bench"

[[setups.operations]]
tool = "bit"
instruction = "Inspect all features."
inspection = "Mate fit, runout, bend and thread."
gauge_checks = [
  { gauge = "micrometers", offset_band_mm = ["{{process.clear_min_mm}}", "{{process.clear_max_mm}}"], nominal_mm = "{{process.mate_nom_mm}}" },
  { gauge = "dti", max_mm = "{{process.tir_max_mm}}" },
  { gauge = "angle-gauge", band_deg = ["{{process.bend_min_deg}}", "{{process.bend_max_deg}}"] },
  { gauge = "angle-gauge", max_deg = "{{process.springback_max_deg}}" },
  { gauge = "thread-plug", kind = "go_nogo" },
]
"""
    plan = tmp_path / "plan.toml"
    plan.write_text(plan_text, encoding="utf-8")
    (tmp_path / "shop.toml").write_text(shop_text, encoding="utf-8")
    profile = tmp_path / "profile.toml"
    profile.write_text(
        'name = "Check"\nfeatures = []\nenforce = ["gauge_capability", "availability"]\n',
        encoding="utf-8",
    )
    out = tmp_path / "out.html"
    assert (
        main(["traveler", str(plan), "--out", str(out), "--profile", str(profile)]) == 0
    )
    loaded = load_plan(plan)
    gauge_keys = {
        entry.key
        for entry in loaded.data["availability"]["items"]
        if entry.kind == "gauge"
    }
    assert gauge_keys == {"micrometers", "dti", "angle-gauge", "thread-plug"}


def _mate_plan(checks, values=None, parts=None):
    operation = {
        "instruction": "Ream.",
        "inspection": "The pin.",
        "gauge_checks": checks,
    }
    if parts:
        operation["part"] = "b"
    data = {"setups": [{"title": "Ream", "operations": [operation]}]}
    cad = None if values is None else CadData(values, None, Path("part.toml"))
    loaded = {
        part: (CadData(names, None, Path(f"{part}.toml")), {})
        for part, names in (parts or {}).items()
    }
    return LoadedPlan(data, Path("plan.toml"), cad, {}, None, {}, parts=loaded)


def test_a_mate_is_the_acceptance_of_a_hole_or_fit_with_no_band():
    # No gauge and no band: the hole printed at its reamer's size is tried on
    # the pin the drawing names, by feel.
    gauges.check(_mate_plan([{"mate": "DEMO-PIN"}]))
    names = {"bore_tried_on": "DEMO-PIN", "outer_tried_on": "DEMO-10, DEMO-24"}
    gauges.check(_mate_plan([{"mate": "DEMO-PIN"}, {"mate": "DEMO-24"}], names))
    gauges.check(_mate_plan([{"mate": "DEMO-10, DEMO-24"}], names))
    # A number bound under a like-named key is no mate.
    gauges.check(_mate_plan([{"mate": "DEMO-PIN"}], names | {"x_tried_on": 2.0}))


@pytest.mark.parametrize(
    ("entry", "values", "message"),
    [
        (
            {"mate": "DEMO-PIN", "gauge": "micrometers"},
            None,
            "a mate acceptance takes no gauge or band (gauge)",
        ),
        ({"mate": " "}, None, "gauge_checks[1].mate: expected the mate's name"),
        (
            {"mate": "DEMO-OTHER"},
            {"bore_tried_on": "DEMO-PIN"},
            "'DEMO-OTHER' accepts no feature the drawing prints with no band",
        ),
        # A mate of a banded or measured fit is gauged, never tried instead.
        (
            {"mate": "DEMO-TUBE"},
            {"step_mate": "DEMO-TUBE", "outer_mates": "DEMO-TUBE"},
            "'DEMO-TUBE' accepts no feature the drawing prints with no band",
        ),
    ],
)
def test_a_mate_acceptance_names_a_mate_the_drawing_gives(entry, values, message):
    with pytest.raises(CheckError) as error:
        gauges.check(_mate_plan([entry], values))
    assert message in str(error.value)


def test_a_family_plan_tries_only_the_mates_of_the_parts_in_scope():
    parts = {"a": {"bore_tried_on": "DEMO-PIN-A"}, "b": {"bore_tried_on": "DEMO-PIN-B"}}
    gauges.check(_mate_plan([{"mate": "DEMO-PIN-B"}], parts=parts))
    with pytest.raises(CheckError, match="'DEMO-PIN-A' accepts no feature"):
        gauges.check(_mate_plan([{"mate": "DEMO-PIN-A"}], parts=parts))
