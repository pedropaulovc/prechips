"""Template bindings for read-only ``{{shop.*}}`` paths across prose, checks and SVGs."""

import base64
import re
from pathlib import Path

import pytest

from prechips import shop as shop_records
from prechips.cad import CadData, CadError, bind_data, bind_text
from prechips.checks import CHECKS
from prechips.cli import main
from prechips.profiles import HOBBY
from prechips.traveler import PlanError, _parameters, load_plan, render_traveler

SHOP_DATA = {
    "machines": {
        "mill-1": {
            "kind": "mill",
            "rpm_ranges": [[100, 2800]],
            "travel_mm": {"x": 584.2, "y": 222.25, "z": 355.6},
            "spindle_to_table_mm": [60.96, 431.8],
        },
        "lathe-1": {
            "kind": "lathe",
            "rpm_ranges": [[70, 2000]],
            "swing_over_bed_mm": 279.4,
            "swing_over_cross_slide_mm": 169.926,
            "between_centres_mm": 699.77,
            "spindle_bore_mm": 38.1,
        },
    },
    "workholding": {
        "vise-6": {
            "kind": "vise",
            "jaw_width_mm": 158.6738,
            "jaw_height_mm": 44.9453,
            "opening_mm": 155.829,
            "bed_height_mm": 73.3044,
        },
        "chuck-3jaw": {
            "kind": "chuck",
            "jaws": "three_scroll",
            "grip_range_mm": [3.0, 140.0],
            "body_diameter_mm": 158.0,
            "body_length_mm": 72.0,
            "through_bore_mm": 38.1,
        },
    },
    "gauges": {
        "calipers": {"range_mm": [0.0, 152.4], "resolution_mm": 0.0127},
        "micrometers": {"range_mm": [0.0, 76.2], "resolution_mm": 0.00254},
    },
    "bonds": {
        "blue-tape-ca": {
            "name": "Blue tape + CA",
            "description": "Painter's tape & CA <stack>",
            "shear_mpa": 0.6,
            "tensile_mpa": 0.6,
            "accepted_by": "the shop",
            "thickness_mm": 0.28,
            "thickness_min_mm": 0.23,
            "thickness_max_mm": 0.33,
        }
    },
    "limits": {
        "stickout_ld_max": 4.0,
        "tool_change_clearance_mm": 25.0,
        "vise_grip_min_mm": 6.0,
        "vise_grip_fraction_min": 0.3333,
        "vise_centre_fraction_max": 0.3333,
    },
    "tools": {
        "em-half": {
            "description": "1/2 in 2-flute end mill",
            "diameter_mm": 12.7,
            "flute_length_mm": 25.4,
            "maker_chip_load_mm_per_tooth": {"steel_1018": 0.0254},
            "maker_chip_load_source": "vendor table",
        },
        "literal-braces": {"description": "{{cad.not_a_feature}}"},
    },
}

SHOP_TOML = """\
[machines.mill-1]
kind = "mill"
rpm_ranges = [[100, 2800]]
travel_mm = { x = 584.2, y = 222.25, z = 355.6 }
spindle_to_table_mm = [60.96, 431.8]

[machines.lathe-1]
kind = "lathe"
rpm_ranges = [[70, 2000]]
swing_over_bed_mm = 279.4
swing_over_cross_slide_mm = 169.926
between_centres_mm = 699.77
spindle_bore_mm = 38.1

[workholding.vise-6]
kind = "vise"
jaw_width_mm = 158.6738
jaw_height_mm = 44.9453
opening_mm = 155.829
bed_height_mm = 73.3044

[workholding.chuck-3jaw]
kind = "chuck"
jaws = "three_scroll"
grip_range_mm = [3.0, 140.0]
body_diameter_mm = 158.0
body_length_mm = 72.0
through_bore_mm = 38.1

[gauges.calipers]
range_mm = [0.0, 152.4]
resolution_mm = 0.0127

[gauges.micrometers]
range_mm = [0.0, 76.2]
resolution_mm = 0.00254

[bonds.blue-tape-ca]
name = "Blue tape + CA"
description = "Painter's tape & CA"
shear_mpa = 0.6
tensile_mpa = 0.6
accepted_by = "the shop"
thickness_mm = 0.28
thickness_min_mm = 0.23
thickness_max_mm = 0.33

[limits]
stickout_ld_max = 4.0
tool_change_clearance_mm = 25.0
vise_grip_min_mm = 6.0
vise_grip_fraction_min = 0.3333
vise_centre_fraction_max = 0.3333

[tools.em-eighth]
description = "1/8 in 3-flute 30 deg carbide end mill"
diameter_mm = 3.175
flute_length_mm = 12.7
helix_deg = 30

[tools.turn-rh]
description = "3/8 in HSS turning bit"
hand = "right"
"""


def _empty_cad() -> CadData:
    return CadData({}, stock_requirement=None, source=Path("plan.toml"))


def test_shop_bindings_format_scalars_nested_fields_and_native_values():
    cad = _empty_cad()
    assert (
        bind_text(
            "{{shop.workholding.vise-6.bed_height_mm:in.3f}}", cad, {}, shop=SHOP_DATA
        )
        == "2.886"
    )
    assert (
        bind_text(
            "{{shop.workholding.vise-6.bed_height_mm:in.2dot}}", cad, {}, shop=SHOP_DATA
        )
        == "2.89"
    )
    assert (
        bind_text(
            "{{shop.workholding.vise-6.bed_height_mm:.3f}}", cad, {}, shop=SHOP_DATA
        )
        == "73.304"
    )
    assert (
        bind_text(
            "{{shop.bonds.blue-tape-ca.thickness_mm:in.3dot}} "
            "({{shop.bonds.blue-tape-ca.thickness_min_mm:in.3dot}}–"
            "{{shop.bonds.blue-tape-ca.thickness_max_mm:in.3dot}})",
            cad,
            {},
            shop=SHOP_DATA,
        )
        == ".011 (.009–.013)"
    )
    assert (
        bind_text(
            "{{shop.machines.mill-1.travel_mm.x}} mm "
            "({{shop.machines.mill-1.travel_mm.x:ind}} in)",
            cad,
            {},
            shop=SHOP_DATA,
        )
        == "584.2 mm (23 in)"
    )
    assert (
        bind_text(
            "{{shop.tools.em-half.diameter_mm:infraction}} in, "
            "load {{shop.tools.em-half.maker_chip_load_mm_per_tooth.steel_1018:.4f}} mm",
            cad,
            {},
            shop=SHOP_DATA,
        )
        == "1/2 in, load 0.0254 mm"
    )
    assert (
        bind_text("{{shop.limits.vise_grip_min_mm:in.3dot}}", cad, {}, shop=SHOP_DATA)
        == ".236"
    )
    assert (
        bind_text("{{shop.bonds.blue-tape-ca.name}}", cad, {}, shop=SHOP_DATA)
        == "Blue tape + CA"
    )
    assert (
        bind_text(
            "{{shop.bonds.blue-tape-ca.description}}", cad, {}, xml=True, shop=SHOP_DATA
        )
        == "Painter&#x27;s tape &amp; CA &lt;stack&gt;"
    )
    # Shop strings are never re-interpreted as template tokens.
    assert (
        bind_text("{{shop.tools.literal-braces.description}}", cad, {}, shop=SHOP_DATA)
        == "{{cad.not_a_feature}}"
    )

    # Native mode keeps full-precision floats and returns defensive copies of lists.
    assert (
        bind_data(
            "{{shop.workholding.vise-6.bed_height_mm}}",
            cad,
            {},
            scalar_mode="native",
            shop=SHOP_DATA,
        )
        == 73.3044
    )
    assert (
        bind_data(
            "{{shop.machines.mill-1.travel_mm.x}}",
            cad,
            {},
            scalar_mode="native",
            shop=SHOP_DATA,
        )
        == 584.2
    )
    bound_range = bind_data(
        "{{shop.gauges.calipers.range_mm}}",
        cad,
        {},
        scalar_mode="native",
        shop=SHOP_DATA,
    )
    assert bound_range == [0.0, 152.4]
    bound_range.append(999.0)
    assert SHOP_DATA["gauges"]["calipers"]["range_mm"] == [0.0, 152.4]


@pytest.mark.parametrize(
    ("token", "shop", "message"),
    [
        (
            "{{shop.workholding.vise-6.bed_height_mm}}",
            None,
            "shop.workholding.vise-6.bed_height_mm: requires plan.shop",
        ),
        (
            "{{shop.nope.key.field}}",
            SHOP_DATA,
            "unknown binding shop.nope.key.field",
        ),
        (
            "{{shop.workholding.missing.bed_height_mm}}",
            SHOP_DATA,
            "unknown shop workholding reference 'missing'",
        ),
        (
            "{{shop.workholding.vise-6.missing_mm}}",
            SHOP_DATA,
            "unknown binding shop.workholding.vise-6.missing_mm",
        ),
        (
            "{{shop.machines.mill-1.travel_mm.w}}",
            SHOP_DATA,
            "unknown binding shop.machines.mill-1.travel_mm.w",
        ),
        (
            "{{shop.workholding.vise-6.bed_height_mm.sub}}",
            SHOP_DATA,
            "unknown binding shop.workholding.vise-6.bed_height_mm.sub",
        ),
        (
            "{{shop.workholding.vise-6}}",
            SHOP_DATA,
            "expected a scalar or a whole-field list binding",
        ),
        (
            "{{shop.workholding}}",
            SHOP_DATA,
            "malformed or unknown binding",
        ),
        (
            "{{shop.limits.not_a_limit}}",
            SHOP_DATA,
            "shop.limits.not_a_limit: required but not declared",
        ),
        (
            "{{shop.bonds.blue-tape-ca.shear_mpa:in.2f}}",
            SHOP_DATA,
            "the in prefix needs a *_mm key",
        ),
        (
            "{{shop.tools.em-half.maker_chip_load_mm_per_tooth.steel_1018:in.3f}}",
            SHOP_DATA,
            "the in prefix needs a *_mm key",
        ),
        (
            "{{shop.bonds.blue-tape-ca.name:.2f}}",
            SHOP_DATA,
            "expected a scalar or a whole-field list binding",
        ),
        (
            "{{shop.gauges.calipers.range_mm}}",
            SHOP_DATA,
            "expected a scalar or a whole-field list binding",
        ),
        (
            "{{shop.workholding.vise-6.__class__}}",
            SHOP_DATA,
            "unknown binding shop.workholding.vise-6.__class__",
        ),
        (
            "{{shop.workholding.bad.bed_height_mm}}",
            {"workholding": {"bad": {"kind": "vise", "bed_height_mm": -5}}},
            "shop.workholding.bad.bed_height_mm: expected a positive number",
        ),
        (
            "{{shop.bonds.bad.thickness_mm}}",
            {"bonds": {"bad": {"shear_mpa": 0.6, "tensile_mpa": 0.6}}},
            "shop.bonds.bad: declare derating",
        ),
        (
            "{{shop.fluids.oil.name}}",
            {"fluids": {"oil": {"name": "Cutting oil"}}},
            "cutting fluids bind via {{fluid.*}}, not {{shop.*}}",
        ),
        (
            "{{shop.cutting_fluids.steel.drill}}",
            {"cutting_fluids": {"steel": {"materials": ["1018"], "drill": "oil"}}},
            "cutting fluids bind via {{fluid.*}}, not {{shop.*}}",
        ),
    ],
)
def test_invalid_shop_bindings_refuse_cleanly(token, shop, message):
    with pytest.raises(CadError, match=re.escape(message)):
        bind_text(token, _empty_cad(), {}, shop=shop)


def test_native_bind_data_validates_finiteness_preserves_int_and_avoids_double_lookup(
    monkeypatch,
):
    cad = _empty_cad()
    shop = {
        **SHOP_DATA,
        "tools": {
            **SHOP_DATA["tools"],
            "counts": {
                "description": "Index",
                "count": 24,
                "huge": 10**400,
                "inf_val": float("inf"),
                "nan_val": float("nan"),
            },
        },
    }
    whole = bind_data(
        "{{shop.tools.counts.count}}", cad, {}, scalar_mode="native", shop=shop
    )
    assert type(whole) is int and whole == 24
    for field in ("huge", "inf_val", "nan_val"):
        with pytest.raises(CadError, match="expected a finite number"):
            bind_data(
                f"{{{{shop.tools.counts.{field}}}}}",
                cad,
                {},
                scalar_mode="native",
                shop=shop,
            )
    with pytest.raises(PlanError, match="parameters.huge: expected a finite number"):
        _parameters({"huge": 10**400}, "parameters")

    calls = 0
    real_record = shop_records.record

    def spy_record(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_record(*args, **kwargs)

    monkeypatch.setattr(shop_records, "record", spy_record)
    assert (
        bind_data(
            "{{shop.bonds.blue-tape-ca.name}}",
            cad,
            {},
            scalar_mode="text",
            shop=SHOP_DATA,
        )
        == "Blue tape + CA"
    )
    assert calls == 1


def test_shop_bindings_work_across_prose_checks_parameters_and_diagrams(
    tmp_path, capsys
):
    (tmp_path / "shop.toml").write_text(SHOP_TOML, encoding="utf-8")
    (tmp_path / "mill.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="40">'
        '<text x="10" y="24">Jaw {{shop.workholding.vise-6.jaw_width_mm:in.3f}} in, '
        "tape {{shop.bonds.blue-tape-ca.thickness_mm:in.3dot}} in</text></svg>",
        encoding="utf-8",
    )
    (tmp_path / "lathe.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="40">'
        '<text x="10" y="24">Bore {{shop.machines.lathe-1.spindle_bore_mm:in.2f}} in</text></svg>',
        encoding="utf-8",
    )
    plan_text = """\
title = "Shop-bound part"
part = "DEMO-SHOP"
revision = "A"
material = "1018 steel"
stock = "Flat blank and bar"
note = "Mill X travel {{shop.machines.mill-1.travel_mm.x:ind}} in; bond {{shop.bonds.blue-tape-ca.name}}."
shop = "shop.toml"
milling_material = "steel_1018"

[parameters]
vise_jaw_width_mm = "{{shop.workholding.vise-6.jaw_width_mm}}"
tape_stack_mm = "{{shop.bonds.blue-tape-ca.thickness_mm}}"
parallel_height_mm = 25.4
plate_thickness_mm = 12.7
part_thickness_mm = 3.0
collet_gauge_mm = 6.3
tool_projection_mm = 25.4

[[tools]]
id = "em"
name = "1/8 in end mill"
ref = "em-eighth"

[[tools]]
id = "turn"
name = "Turning bit"
ref = "turn-rh"

[[setups]]
machine_kind = "other"
title = "Bonded plate outline"
machine = "Mill"
machine_ref = "mill-1"
holding = "Vise bed {{shop.workholding.vise-6.bed_height_mm:in.3f}} in, jaw {{process.vise_jaw_width_mm:in.3f}} in; {{shop.bonds.blue-tape-ca.description}} ({{shop.bonds.blue-tape-ca.thickness_mm:in.3dot}} in, band {{shop.bonds.blue-tape-ca.thickness_min_mm:in.3dot}}–{{shop.bonds.blue-tape-ca.thickness_max_mm:in.3dot}} in)."
datum = "Z0 plate top; bond stack {{process.tape_stack_mm:in.3dot}} in."
diagram = { file = "mill.svg", alt = "Vise opening {{shop.workholding.vise-6.opening_mm:in.2f}} in" }
envelope = { x_span_mm = [100.0, "{{shop.tools.em-eighth.diameter_mm}}"], y_span_mm = [50.0, "{{shop.tools.em-eighth.diameter_mm}}"], work_top_mm = ["{{shop.workholding.vise-6.bed_height_mm}}", "{{process.parallel_height_mm}}", "{{process.plate_thickness_mm}}", "{{shop.bonds.blue-tape-ca.thickness_max_mm}}", "{{process.part_thickness_mm}}"], deepest_cut_mm = ["{{shop.workholding.vise-6.bed_height_mm}}", "{{process.parallel_height_mm}}", "{{process.plate_thickness_mm}}"], longest_tool_mm = ["{{process.collet_gauge_mm}}", "{{process.tool_projection_mm}}"], shortest_tool_mm = ["{{process.collet_gauge_mm}}", "{{process.tool_projection_mm}}"] }
vise_hold = { vise = "vise-6", grips = "plate", across_jaws_mm = 76.2, along_jaws_mm = "{{shop.workholding.vise-6.jaw_width_mm}}", part_height_mm = "{{process.plate_thickness_mm}}", parallel_height_mm = "{{process.parallel_height_mm}}", overhang_mm = [0, 0], jaw_offset = "centred", fixed_jaw_face = "machined", moving_jaw_face = "machined", moving_jaw_contact = "flat" }
beam = { axis = "x", hold = "plate", extent_mm = [0, 100.0], seat = "sub-plate", seat_mm = [0, "{{shop.workholding.vise-6.jaw_width_mm}}"], bond = { ref = "blue-tape-ca", pieces = [{ name = "part", kind = "part", area_mm2 = 4424.0, width_mm = 16.0 }] } }
indexing = "none"

[[setups.operations]]
tool = "em"
speed_kind = "spindle"
drilling = "none"
sizing = "other"
rpm = 2400
feed = "6 in/min"
instruction = "Mill outline using {{shop.tools.em-eighth.diameter_mm:infraction}} in end mill (flute {{shop.tools.em-eighth.flute_length_mm:in.2f}} in)."
inspection = "Tape stack {{shop.bonds.blue-tape-ca.thickness_min_mm:in.3dot}}–{{shop.bonds.blue-tape-ca.thickness_max_mm:in.3dot}} in."
gauge_checks = [{ gauge = "micrometers", band_mm = ["{{shop.bonds.blue-tape-ca.thickness_min_mm}}", "{{shop.bonds.blue-tape-ca.thickness_max_mm}}"] }]
milling_cuts = [
  { name = "outline", kind = "slot", phase = "rough", cutter_dia_mm = "{{shop.tools.em-eighth.diameter_mm}}", flutes = 3, feed_per_tooth_mm = 0.0254, axial_doc_mm = 0.5, radial_woc_mm = "{{shop.tools.em-eighth.diameter_mm}}", traverse_mm = [10.0, 90.0] },
]

[[setups]]
machine_kind = "lathe"
title = "Face bar"
machine = "Lathe"
machine_ref = "lathe-1"
holding = "3-jaw chuck, spindle bore {{shop.machines.lathe-1.spindle_bore_mm:in.2f}} in."
diagram = { file = "lathe.svg", alt = "Chuck through-bore {{shop.workholding.chuck-3jaw.through_bore_mm:in.2f}} in" }
lathe_hold = { chuck = "chuck-3jaw", support = "none", rear = "spindle", stock_diameter_mm = 25.4, grip_diameter_mm = 25.4, minimum_diameter_mm = 25.4, stickout_mm = "{{shop.limits.tool_change_clearance_mm}}" }
indexing = "none"

[[setups.operations]]
tool = "turn"
speed_kind = "spindle"
drilling = "none"
sizing = "other"
cut_kind = "other"
rpm = 800
feed = "hand"
instruction = "Face end; max grip {{shop.workholding.chuck-3jaw.grip_range_mm}}."
"""
    # Note: operation 20 prose shouldn't embed a list; verify that fails first,
    # then fix it to a scalar and run all checks through the real CLI.
    plan = tmp_path / "plan.toml"
    out = tmp_path / "traveler.html"
    plan.write_text(plan_text, encoding="utf-8")
    assert (
        main(
            [
                "traveler",
                str(plan),
                "--profile",
                "hobby",
                "--out",
                str(out),
                "--disable-check",
                "stock_fit",
            ]
        )
        == 2
    )
    assert "expected a scalar or a whole-field list binding" in capsys.readouterr().err
    assert not out.exists()

    good_text = plan_text.replace(
        "max grip {{shop.workholding.chuck-3jaw.grip_range_mm}}.",
        "chuck bore {{shop.workholding.chuck-3jaw.through_bore_mm:in.2f}} in.",
    )
    plan.write_text(good_text, encoding="utf-8")
    assert (
        main(
            [
                "traveler",
                str(plan),
                "--profile",
                "hobby",
                "--out",
                str(out),
                "--disable-check",
                "stock_fit",
            ]
        )
        == 0
    ), capsys.readouterr().err

    loaded = load_plan(plan)
    assert loaded.parameters["vise_jaw_width_mm"] == 158.6738
    assert loaded.parameters["tape_stack_mm"] == 0.28
    assert loaded.data["setups"][0]["envelope"]["work_top_mm"][0] == 73.3044
    assert loaded.data["setups"][0]["envelope"]["work_top_mm"][3] == 0.33
    assert loaded.data["setups"][0]["operations"][0]["gauge_checks"][0]["band_mm"] == [
        0.23,
        0.33,
    ]
    assert loaded.data["setups"][1]["lathe_hold"]["stickout_mm"] == 25.0

    html = out.read_text(encoding="utf-8")
    assert "Mill X travel 23 in; bond Blue tape + CA." in html
    assert (
        "Vise bed 2.886 in, jaw 6.247 in; Painter&#x27;s tape &amp; CA (.011 in, band .009–.013 in)."
        in html
    )
    assert "Mill outline using 1/8 in end mill (flute 0.50 in)." in html
    assert "Tape stack .009–.013 in." in html
    assert "Face end; chuck bore 1.50 in." in html

    # Embedded SVGs also resolved {{shop.*}} tokens.
    pictures = [
        base64.b64decode(data).decode("utf-8")
        for data in re.findall(r"data:image/svg\+xml;base64,([A-Za-z0-9+/=]+)", html)
    ]
    assert any("Jaw 6.247 in, tape .011 in" in svg for svg in pictures)
    assert any("Bore 1.50 in" in svg for svg in pictures)

    # Editing shop.toml propagates directly to the rendered traveler without editing the plan.
    (tmp_path / "shop.toml").write_text(
        SHOP_TOML.replace("bed_height_mm = 73.3044", "bed_height_mm = 76.2"),
        encoding="utf-8",
    )
    refreshed = render_traveler(load_plan(plan), profile=HOBBY)
    assert "Vise bed 3.000 in" in refreshed


def test_shop_parameter_bindings_refuse_missing_shop_or_formatted_strings(
    tmp_path, capsys
):
    (tmp_path / "shop.toml").write_text(SHOP_TOML, encoding="utf-8")
    base = """\
title = "Param test"
part = "P1"
revision = "A"
material = "Steel"
stock = "Bar"
{shop_line}
[parameters]
bed_mm = "{expr}"

[[tools]]
id = "t"
description = "End mill"

[[setups]]
machine_kind = "other"
title = "Cut"
machine = "Mill"

[[setups.operations]]
instruction = "Cut."
"""
    for shop_line, expr, message in (
        (
            "",
            "{{shop.workholding.vise-6.bed_height_mm}}",
            "parameters.bed_mm: shop.workholding.vise-6.bed_height_mm: requires plan.shop",
        ),
        (
            'shop = "shop.toml"\n',
            "{{shop.workholding.vise-6.missing_mm}}",
            "parameters.bed_mm: unknown binding shop.workholding.vise-6.missing_mm",
        ),
        (
            'shop = "shop.toml"\n',
            "{{shop.fluids.oil.name}}",
            "parameters.bed_mm: shop.fluids.oil.name: cutting fluids bind via {{fluid.*}}, not {{shop.*}}",
        ),
        (
            'shop = "shop.toml"\n',
            "{{shop.workholding.vise-6.bed_height_mm:in.3f}}",
            "parameters.bed_mm: expected a finite number",
        ),
        (
            'shop = "shop.toml"\n',
            "{{shop.workholding.vise-6.kind}}",
            "parameters.bed_mm: expected a finite number",
        ),
    ):
        plan = tmp_path / "plan.toml"
        out = tmp_path / "out.html"
        plan.write_text(base.format(shop_line=shop_line, expr=expr), encoding="utf-8")
        with pytest.raises(PlanError, match=re.escape(message)):
            load_plan(plan)
        disable = [
            arg for name in ("stock_fit", *CHECKS) for arg in ("--disable-check", name)
        ]
        assert main(["traveler", str(plan), "--out", str(out), *disable]) == 2
        assert message in capsys.readouterr().err
        assert not out.exists()


def test_shop_bindings_work_in_family_plans(tmp_path):
    examples = Path(__file__).resolve().parents[1] / "examples"
    demo = (examples / "demo-clamp-pair.toml").read_text(encoding="utf-8")
    demo = demo.replace(
        'shop = "shop.toml"', f'shop = "{(examples / "shop.toml").as_posix()}"'
    )
    demo = demo.replace('file = "cad/', f'file = "{examples.as_posix()}/cad/')
    demo = demo.replace('file = "diagrams/', f'file = "{examples.as_posix()}/diagrams/')
    demo = demo.replace(
        "vise_jaw_height_mm = 44.9453",
        'vise_jaw_height_mm = "{{shop.workholding.vise-pm-6.jaw_height_mm}}"',
    )
    demo = demo.replace(
        'title = "{{cad.drawing_number}} demo clamp front"',
        'title = "{{cad.drawing_number}} front (vise {{shop.workholding.vise-pm-6.jaw_width_mm:in.2f}} in)"',
    )
    demo = demo.replace(
        "[parts.parameters]\nother_half_depth_min_mm = 15.24",
        "[parts.parameters]\n"
        'shop_bed_mm = "{{shop.workholding.vise-pm-6.bed_height_mm}}"\n'
        "other_half_depth_min_mm = 15.24",
    )
    plan = tmp_path / "pair.toml"
    plan.write_text(demo, encoding="utf-8")
    loaded = load_plan(plan)
    assert loaded.parameters["vise_jaw_height_mm"] == 44.9453
    assert loaded.parts["front"][1]["shop_bed_mm"] == 73.3044
    assert loaded.titles["front"].endswith("front (vise 6.25 in)")
    html = render_traveler(loaded, profile=HOBBY)
    assert "DEMO-CLAMP-FRONT" in html

    # A broken {{shop.*}} binding in [[parts]].parameters names the part parameter path.
    bad_part = tmp_path / "pair-bad.toml"
    bad_part.write_text(
        demo.replace(
            'shop_bed_mm = "{{shop.workholding.vise-pm-6.bed_height_mm}}"',
            'shop_bed_mm = "{{shop.workholding.vise-pm-6.no_such_mm}}"',
        ),
        encoding="utf-8",
    )
    with pytest.raises(
        PlanError,
        match=re.escape(
            "parts[1].parameters.shop_bed_mm: unknown binding shop.workholding.vise-pm-6.no_such_mm"
        ),
    ):
        load_plan(bad_part)


def test_shop_bindings_and_bonds_work_with_split_shop_directory(tmp_path):
    shop_dir = tmp_path / "shop"
    shop_dir.mkdir()
    (shop_dir / "vise.toml").write_text(
        "[workholding.vise-6]\n"
        'kind = "vise"\n'
        "jaw_width_mm = 158.6738\n"
        "bed_height_mm = 73.3044\n",
        encoding="utf-8",
    )
    (shop_dir / "bonds.toml").write_text(
        "[bonds.blue-tape-ca]\n"
        'name = "Blue tape + CA"\n'
        "shear_mpa = 0.6\n"
        "tensile_mpa = 0.6\n"
        'accepted_by = "the shop"\n'
        "thickness_mm = 0.28\n",
        encoding="utf-8",
    )
    plan = tmp_path / "plan.toml"
    plan.write_text(
        'title = "Split shop"\n'
        'part = "S1"\n'
        'revision = "A"\n'
        'material = "Steel"\n'
        'stock = "Bar"\n'
        'shop = "shop"\n'
        "[[tools]]\n"
        'id = "em"\n'
        'description = "End mill"\n'
        "[[setups]]\n"
        'title = "Cut"\n'
        'machine = "Mill"\n'
        'holding = "Bed {{shop.workholding.vise-6.bed_height_mm:in.3f}} in; '
        'tape {{shop.bonds.blue-tape-ca.thickness_mm:in.3dot}} in."\n'
        "[[setups.operations]]\n"
        'instruction = "Cut."\n',
        encoding="utf-8",
    )
    html = render_traveler(load_plan(plan))
    assert "Bed 2.886 in; tape .011 in." in html
