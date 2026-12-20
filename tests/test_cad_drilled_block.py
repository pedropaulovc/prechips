from pathlib import Path

import pytest

from prechips.cad import CadError, bind_text, load_cad, tried_on
from prechips.cad_drilled_block import load_drilled_block
from prechips.cli import main

ROOT = Path(__file__).resolve().parents[1]
BRACKET = ROOT / "examples/cad/drilled-bracket-v51.toml"
DISC = ROOT / "examples/cad/drilled-disc-v51.toml"


def _variant(tmp_path: Path, source: Path, *pairs: str) -> Path:
    """The manifest with each (old, new) pair replaced; each old occurs once."""
    text = source.read_text(encoding="utf-8")
    for old, new in zip(pairs[::2], pairs[1::2], strict=True):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    path = tmp_path / source.name
    path.write_text(text, encoding="utf-8")
    return path


def test_the_bracket_binds_every_band_its_holes_and_envelope():
    cad = load_cad(BRACKET, {"blank_x_in": 0.75}, "drilled_block", "drilled-bracket")
    values = cad.values
    assert values["drawing_number"] == "DEMO-DRILLED-BRACKET"
    assert values["material_spec"] == "AISI 1018 cold-finished steel bar"
    assert values["material_name"] == "AISI 1018 cold-finished steel bar"
    # The envelope: the foot's length, the arch's top, the width.
    assert values["envelope_x_in"] == pytest.approx(0.70)
    assert values["envelope_y_in"] == pytest.approx(1.38)
    assert values["envelope_z_in"] == pytest.approx(0.64)
    assert [axis.required_mm for axis in cad.stock_requirement.axes] == pytest.approx(
        [17.78, 35.052, 16.256]
    )
    assert values["blank_x_mm"] == pytest.approx(19.05)
    # Any band, whatever it is named.
    assert values["ear_front_thickness_min_in"] == pytest.approx(0.316)
    assert values["ear_front_thickness_max_in"] == pytest.approx(0.324)
    assert values["bore_dia_band_mm"] == [6.5024, 6.604]
    assert values["bore_height_mm"] == pytest.approx(25.146)
    assert values["top_arc_radius_mm"] == pytest.approx(8.128)
    assert values["inside_corner_radius_max_in"] == pytest.approx(0.02)
    # A diameter's nominal binds beside its band, as any other nominal.
    assert values["bore_dia_mm"] == pytest.approx(6.5024)
    assert values["bore_process"] == "ream"
    # Coordinates from either end of the envelope on each axis.
    assert values["foot_hole_x_from_min_in"] == pytest.approx(0.49)
    assert values["foot_hole_x_from_max_in"] == pytest.approx(0.21)
    assert values["foot_hole_z_from_max_in"] == pytest.approx(0.32)
    assert values["bore_y_from_max_in"] == pytest.approx(0.39)
    assert values["foot_top_y_from_min_in"] == pytest.approx(0.24)
    # The tap: its thread, and the entry's distance to the bore's axis.
    assert values["top_tap_thread"] == "#4-40 UNC-2B"
    assert values["top_tap_thread_major_mm"] == pytest.approx(0.112 * 25.4)
    assert values["top_tap_thread_tpi"] == 40
    assert values["top_tap_into_axis_in"] == pytest.approx(0.39)


def test_the_disc_binds_its_turned_outside_and_walls():
    values = load_drilled_block(DISC, {}, "drilled-disc").values
    assert values["envelope_x_in"] == pytest.approx(0.575)
    assert values["envelope_z_in"] == pytest.approx(0.35)
    assert values["outside_dia_band_mm"] == pytest.approx([14.5542, 14.6558])
    assert values["bore_wall_min_in"] == pytest.approx(0.077)
    # The bore's least wall to the outside at the band extremes:
    # .573/2 − .083 (the offset) − .2515/2 = .07775.
    assert values["bore_wall_to_outside_worst_in"] == pytest.approx(0.07775, abs=1e-5)
    assert values["radial_tap_into_axis_in"] == pytest.approx(0.2875 - 0.083, abs=1e-4)


_ROUND_OUTSIDE = (
    '"kind" = "outside_cylinder"\n"frame" = "model"\n"requirements" = ["dia", "length"]',
    (
        '"kind" = "hex_prism"\n"frame" = "model"\n"requirements" = []\n'
        '"af_ref" = 12.7\n"corner" = [0, 1, 0]'
    ),
)


def test_a_hex_prism_bounds_the_part_at_its_corners_and_walls_holes_along_it(
    tmp_path,
):
    # The disc made from 1/2 in hex bar, its corners on ±Y.
    path = _variant(tmp_path, DISC, *_ROUND_OUTSIDE)
    values = load_drilled_block(path, {}, "drilled-disc").values
    assert values["outside_af_in"] == pytest.approx(0.5)
    assert values["outside_ac_in"] == pytest.approx(1 / 3**0.5)
    assert values["envelope_x_in"] == pytest.approx(0.5)
    assert values["envelope_y_in"] == pytest.approx(1 / 3**0.5)
    assert values["envelope_z_in"] == pytest.approx(0.35)
    # The bore lies 2.1082 toward a corner: its least wall is to the two
    # flats beside that corner, at 30° to its offset.
    assert values["bore_wall_to_outside_worst_mm"] == pytest.approx(
        6.35 - 2.1082 * 3**0.5 / 2 - 6.3881 / 2
    )
    # A banded size across the flats walls holes at its least.
    banded = _variant(
        tmp_path,
        path,
        '"requirements" = []\n"af_ref" = 12.7',
        '"requirements" = ["af"]\n"af" = [12.6, 12.7]\n"af_nominal" = 12.7',
    )
    values = load_drilled_block(banded, {}, "drilled-disc").values
    assert values["outside_af_mm"] == pytest.approx(12.7)
    assert values["bore_wall_to_outside_worst_mm"] == pytest.approx(
        6.3 - 2.1082 * 3**0.5 / 2 - 6.3881 / 2
    )
    # Corners on ±X: a cross hole along X from the envelope's side, 2.1082
    # off the axis, starts in the air beside a slanted flat.
    in_air = _variant(
        tmp_path,
        DISC,
        *_ROUND_OUTSIDE[:1],
        _ROUND_OUTSIDE[1].replace("[0, 1, 0]", "[1, 0, 0]"),
        '"at" = [0.0, -7.3025, 4.064]\n"axis" = [0, 1, 0]',
        '"at" = [-6.35, -2.1082, 4.064]\n"axis" = [1, 0, 0]',
    )
    with pytest.raises(CadError, match="radial_tap: enters in the air off outside"):
        load_drilled_block(in_air, {}, "drilled-disc")
    # The export's size across the corners is checked, not bound twice.
    exported = _variant(
        tmp_path,
        DISC,
        *_ROUND_OUTSIDE,
        '"af_ref" = 12.7',
        '"af_ref" = 12.7\n"ac_nominal" = 14.6647',
    )
    values = load_drilled_block(exported, {}, "drilled-disc").values
    assert values["outside_ac_mm"] == pytest.approx(14.6647)
    assert values["outside_ac_in"] == pytest.approx(1 / 3**0.5)
    skewed = _variant(
        tmp_path,
        DISC,
        *_ROUND_OUTSIDE,
        '"af_ref" = 12.7',
        '"af_ref" = 12.7\n"ac_nominal" = 14.9',
    )
    with pytest.raises(CadError, match="not a regular hexagon"):
        load_drilled_block(skewed, {}, "drilled-disc")
    banded_ac = _variant(
        tmp_path,
        DISC,
        *_ROUND_OUTSIDE,
        '"requirements" = []\n"af_ref" = 12.7',
        '"requirements" = ["ac"]\n"af_ref" = 12.7\n"ac" = [14.6, 14.7]',
    )
    values = load_drilled_block(banded_ac, {}, "drilled-disc").values
    assert values["outside_ac_mm"] == pytest.approx(12.7 * 2 / 3**0.5)
    along = _variant(tmp_path, path, '"corner" = [0, 1, 0]', '"corner" = [0, 0, 1]')
    with pytest.raises(CadError, match="square to the prism's axis"):
        load_drilled_block(along, {}, "drilled-disc")


def test_an_arc_bounds_the_part_only_at_its_apex(tmp_path):
    # A segmental arch wider than the ear: its circle overhangs the sides,
    # but the sides clip it, so only its apex extends the envelope.
    path = _variant(
        tmp_path,
        BRACKET,
        '"center" = [0.0, 26.924, 0.0]',
        '"center" = [0.0, 15.052, 0.0]',
        '"radius" = [7.874, 8.382]\n"radius_nominal" = 8.128',
        '"radius" = [19.746, 20.254]\n"radius_nominal" = 20.0',
    )
    values = load_drilled_block(path, {}, "drilled-bracket").values
    assert values["envelope_y_in"] == pytest.approx(1.38)
    assert values["envelope_z_in"] == pytest.approx(0.64)


def test_a_hole_outside_a_turned_outsides_length_is_not_walled_by_it(tmp_path):
    # A flanged bushing: a bolt hole through the flange runs beside the
    # spigot's axis but never inside its length.
    path = _variant(
        tmp_path,
        DISC,
        '["features"."bore"]',
        """["features"."spigot"]
"kind" = "outside_cylinder"
"frame" = "model"
"requirements" = ["dia", "length"]
"at" = [0.0, 0.0, 8.89]
"axis" = [0, 0, 1]
"dia" = [4.9, 5.1]
"nominal_dia" = 5.0
"length" = [4.9, 5.1]
"length_nominal" = 5.0

["features"."bolt_hole"]
"kind" = "hole"
"frame" = "model"
"requirements" = ["dia", "thru"]
"at" = [5.0, 0.0, 8.89]
"axis" = [0, 0, -1]
"dia" = [2.0, 2.1]
"process" = "drill"
"thru" = true

["features"."bore"]""",
    )
    values = load_drilled_block(path, {}, "drilled-disc").values
    assert "bolt_hole_wall_to_spigot_worst_mm" not in values
    assert values["bolt_hole_wall_to_outside_worst_mm"] > 0


_PIN = '"at" = [0.0, 6.6, 8.89]\n"axis" = [0, 0, -1]\n"thru" = true'
_CROSS = '"at" = [3.0, 6.6, 4.0]\n"into" = "pin_hole"'
_NECK = (
    '"kind" = "outside_cylinder"\n"requirements" = ["dia"]\n"at" = [0.0, 0.0, 0.0]\n'
    '"dia" = [10.9, 11.0]\n"nominal_dia" = 11.0'
)
# A hex neck, its flats square to y 6.0 mm off the axis.
_HEX_NECK = (
    '"kind" = "hex_prism"\n"requirements" = []\n"at" = [0.0, 0.0, 0.0]\n'
    '"af_ref" = 12.0\n"corner" = [1, 0, 0]'
)
# A taper whose large end may turn to Ø12.4 over its Ø12 nominal.
_CONE_NECK = (
    '"kind" = "outside_cone"\n"requirements" = ["dia"]\n"at" = [0.0, 0.0, 0.0]\n'
    '"dia" = [11.9, 12.4]\n"nominal_dia" = 12.0\n"small_dia_ref" = 10.8'
)


def _collar_and_neck(
    tmp_path: Path, pin: str = _PIN, cross: str = _CROSS, neck: str = _NECK
) -> Path:
    """The disc as a stepped turned part: the disc a collar, a smaller neck
    turned behind it, a pin hole reamed through the collar off its axis and a
    cross hole drilled square to it."""
    pin_requirements = '["dia", "depth"]' if '"depth"' in pin else '["dia"]'
    return _variant(
        tmp_path,
        DISC,
        '["features"."bore"]',
        f"""["features"."neck"]
"frame" = "model"
{neck}
"axis" = [0, 0, -1]
"length_nominal" = 3.0

["features"."pin_hole"]
"kind" = "hole"
"frame" = "model"
"requirements" = {pin_requirements}
{pin}
"dia" = [0.99, 1.0]
"process" = "ream"

["features"."cross_hole"]
"kind" = "hole"
"frame" = "model"
"requirements" = ["dia"]
{cross}
"axis" = [-1, 0, 0]
"dia" = [0.5, 0.55]
"process" = "drill"

["features"."bore"]""",
    )


def test_a_through_hole_leaves_the_part_at_the_collar_face_it_exits(tmp_path):
    # The pin hole runs 6.1-7.1 mm off the axis: it leaves the collar's back
    # face into air, 0.6 mm clear of the Ø11 neck behind it, so the neck is
    # not its wall. The eccentric bore overlaps the neck, so it runs on
    # through it and is walled by both.
    values = load_drilled_block(_collar_and_neck(tmp_path), {}, "drilled-disc").values
    assert "pin_hole_wall_to_neck_worst_mm" not in values
    assert values["pin_hole_wall_to_outside_worst_mm"] == pytest.approx(
        14.5542 / 2 - 6.6 - 0.5
    )
    assert values["bore_wall_to_neck_worst_mm"] == pytest.approx(
        10.9 / 2 - 2.1082 - 6.3881 / 2
    )
    assert values["cross_hole_into_axis_mm"] == pytest.approx(3.0)


def test_a_through_hole_clear_of_a_hex_necks_flats_leaves_at_the_collar(tmp_path):
    # The pin hole (6.1-7.1 mm off the axis) lies inside the hex neck's
    # corner circle (6.93 mm) but clear of its flat at 6.0 mm.
    path = _collar_and_neck(tmp_path, neck=_HEX_NECK)
    values = load_drilled_block(path, {}, "drilled-disc").values
    assert "pin_hole_wall_to_neck_worst_mm" not in values
    assert values["bore_wall_to_neck_worst_mm"] == pytest.approx(
        6.0 - 2.1082 - 6.3881 / 2
    )


@pytest.mark.parametrize(
    ("pin", "cross", "neck", "message"),
    [
        # The pin hole ends at the collar's back face: nothing to cross below.
        (
            _PIN,
            _CROSS.replace("4.0", "-1.5"),
            _NECK,
            "cross_hole.into: pin_hole does not reach its axis",
        ),
        # Over the neck behind the collar, it breaks out of the neck.
        (_PIN.replace("6.6", "5.9"), _CROSS, _NECK, "pin_hole: breaks out of neck"),
        # Entered in the air beside the neck, it breaks out of it.
        (
            '"at" = [0.0, 6.6, -3.0]\n"axis" = [0, 0, 1]\n"thru" = true',
            _CROSS,
            _NECK,
            "pin_hole: breaks out of neck",
        ),
        # Off the collar in its bounding box's corner, it is in the air.
        (
            '"at" = [6.5, 6.5, 8.89]\n"axis" = [0, 0, -1]\n"thru" = true',
            '"at" = [3.0, 6.5, 4.0]\n"into" = "pin_hole"',
            _NECK,
            "pin_hole: breaks out of outside",
        ),
        # A blind pin hole's drill point through the collar's back face.
        (
            _PIN.replace('"thru" = true', '"depth" = [8.5, 8.7]'),
            _CROSS,
            _NECK,
            "pin_hole: its blind end breaks out of the part",
        ),
        # The same over the neck: its point is walled by the neck.
        (
            _PIN.replace("6.6", "5.9").replace('"thru" = true', '"depth" = [8.5, 8.7]'),
            _CROSS.replace("6.6", "5.9"),
            _NECK,
            "pin_hole: breaks out of neck",
        ),
        # Run into a hole crossing below the collar's back face.
        (
            _PIN.replace('"thru" = true', '"into" = "cross_hole"'),
            '"at" = [3.0, 6.6, -1.5]\n"thru" = true',
            _NECK,
            "pin_hole: leaves the part before reaching cross_hole",
        ),
        # A taper neck's large end may turn over the pin hole's inner edge.
        (_PIN, _CROSS, _CONE_NECK, "pin_hole: breaks out of neck"),
        # Printed beside its nominal unlisted, the band still counts.
        (
            _PIN,
            _CROSS,
            _CONE_NECK.replace('["dia"]', "[]"),
            "pin_hole: breaks out of neck",
        ),
        (
            _PIN,
            _CROSS,
            _CONE_NECK.replace('["dia"]', "[]").replace("[11.9, 12.4]", "[12.4, 11.9]"),
            "neck.dia: reversed band",
        ),
        (
            _PIN,
            _CROSS,
            _CONE_NECK.replace("[11.9, 12.4]", "[10.8, 12.4]"),
            "neck.dia: its least is not over the small end",
        ),
        # A neck off the pin hole's axis line never ends it: it runs on and is
        # walled by that neck as by any parallel outside along its run.
        (
            _PIN,
            _CROSS,
            _NECK.replace("[0.0, 0.0, 0.0]", "[0.0, -20.0, 0.0]"),
            "pin_hole: breaks out of neck",
        ),
    ],
)
def test_a_hole_past_where_its_collar_turns_clear_of_it_is_refused(
    tmp_path, pin, cross, neck, message
):
    path = _collar_and_neck(tmp_path, pin, cross, neck)
    with pytest.raises(CadError, match=message):
        load_drilled_block(path, {}, "drilled-disc")


def test_a_through_hole_runs_on_past_its_outside_into_material_no_outside_bounds(
    tmp_path,
):
    # A hub behind the disc exported as a plain diameter, not a turned
    # outside: nothing shows where the bore leaves the material, so it runs
    # to the back face and a tap below the disc still reaches it.
    path = _variant(
        tmp_path,
        DISC,
        '"axis" = "z", "value" = 0 }',
        '"axis" = "z", "value" = -3.0 }',
        '"at" = [0.0, -7.3025, 4.064]',
        '"at" = [0.0, -7.3025, -1.5]',
        '"station" = [3.81, 4.318]\n"station_nominal" = 4.064',
        '"station" = [1.4, 1.6]\n"station_nominal" = 1.5',
    )
    values = load_drilled_block(path, {}, "drilled-disc").values
    assert values["radial_tap_into_axis_in"] == pytest.approx(0.2875 - 0.083, abs=1e-4)


def test_a_located_band_without_a_nominal_is_checked_against_its_band(tmp_path):
    nominal = '"station_nominal" = 12.446\n"station_from"'
    path = _variant(tmp_path, BRACKET, nominal, '"station_from"')
    assert load_drilled_block(path, {}, "drilled-bracket").values[
        "foot_hole_station_band_mm"
    ] == [12.192, 12.7]
    path = _variant(
        tmp_path,
        BRACKET,
        nominal,
        '"station_from"',
        '"station" = [12.192, 12.7]',
        '"station" = [13.0, 13.5]',
    )
    with pytest.raises(CadError, match="foot_hole.station: .* outside its band"):
        load_drilled_block(path, {}, "drilled-bracket")


def test_a_kind_with_no_position_binds_its_located_band(tmp_path):
    path = _variant(
        tmp_path,
        BRACKET,
        '["features"."inside_corner"]',
        """["features"."relief"]
"kind" = "pocket"
"frame" = "model"
"requirements" = ["depth"]
"depth" = [1.0, 1.2]
"depth_from" = "foot_top"

["features"."inside_corner"]""",
    )
    values = load_drilled_block(path, {}, "drilled-bracket").values
    assert values["relief_depth_band_mm"] == [1.0, 1.2]


_BLIND_FOOT_HOLE = (
    '"requirements" = ["dia", "thru", "station"]',
    '"requirements" = ["dia", "depth", "station"]',
    '"thru" = true\n"station"',
    '"depth" = [50.0, 51.0]\n"station"',
)


def _blind_bore(depth: str) -> tuple[str, ...]:
    return (
        '"requirements" = ["dia", "thru", "height"]',
        '"requirements" = ["dia", "depth", "height"]',
        '"thru" = true\n"height"',
        f'"depth" = {depth}\n"height"',
    )


def test_a_tap_threaded_part_way_into_a_cross_bore_loads(tmp_path):
    path = _variant(
        tmp_path,
        BRACKET,
        '"requirements" = ["thread", "dia", "station"]',
        '"requirements" = ["thread", "dia", "station", "thread_depth"]',
        '"into" = "bore"',
        '"into" = "bore"\n"thread_depth" = [3.0, 4.0]',
    )
    values = load_drilled_block(path, {}, "drilled-bracket").values
    assert values["top_tap_thread_depth_band_mm"] == [3.0, 4.0]


@pytest.mark.parametrize(
    ("source", "pairs", "message"),
    [
        (
            BRACKET,
            ('"station_nominal" = 12.446', '"station_nominal" = 12.3'),
            "not its",
        ),
        (
            BRACKET,
            (
                '"axis" = [0, -1, 0]\n"dia" = [4.572',
                '"axis" = [0, -0.5, 0]\n"dia" = [4.572',
            ),
            "unit vector",
        ),
        (BRACKET, ('"into" = "bore"', '"into" = "foot_hole"'), "square to"),
        (BRACKET, _blind_bore("[2.0, 2.5]"), "bore does not reach its axis"),
        # Drilled to the least of its band, the bore stops short of the tap.
        (BRACKET, _blind_bore("[3.0, 5.0]"), "bore does not reach its axis"),
        # A reamed blind hole's pilot point still breaks out of the far end.
        (BRACKET, _blind_bore("[17.0, 17.5]"), "bore: its blind end breaks out"),
        (
            BRACKET,
            _BLIND_FOOT_HOLE[:3] + ('"depth" = [-3.0, -2.0]\n"station"',),
            "foot_hole.depth: expected a positive depth band",
        ),
        (
            BRACKET,
            ('"height" = [24.892, 25.4]', '"height" = [20.0, 20.5]'),
            "bore.height_nominal: 25.146 mm lies outside its band",
        ),
        (
            BRACKET,
            (
                '"station" = [12.192, 12.7]\n"station_nominal" = 12.446\n',
                '"station" = [-12.7, -12.192]\n',
            ),
            (
                "foot_hole.station: the model puts it 12.4460 mm from ear_back, "
                "outside its band"
            ),
        ),
        (
            BRACKET,
            (
                '"into" = "bore"',
                '"into" = "near_side"',
                '["features"."inside_corner"]',
                (
                    '["features"."pin"]\n"kind" = "hole"\n"frame" = "model"\n'
                    '"requirements" = ["dia"]\n"at" = [4.064, 30.0, 8.128]\n'
                    '"axis" = [0, 0, -1]\n"dia" = [1.0, 1.1]\n"process" = "drill"\n'
                    '"into" = "top_tap"\n\n["features"."inside_corner"]'
                ),
            ),
            "top_tap.into: expected another hole, not 'near_side'",
        ),
        (
            BRACKET,
            ('"thread" = "#4-40 UNC-2B"', '"thread" = "#1-64 UNC-2B"'),
            "major diameter",
        ),
        (BRACKET, ('"thread" = "#4-40 UNC-2B"', '"thread" = "M3x0.5"'), "inch thread"),
        (
            BRACKET,
            ('"thread" = "#4-40 UNC-2B"', '"thread" = "#4-0 UNC-2B"'),
            "inch thread",
        ),
        (
            BRACKET,
            ('"thread" = "#4-40 UNC-2B"', '"thread" = "1/0-20 UNC-2B"'),
            "inch thread",
        ),
        (
            BRACKET,
            (
                '"requirements" = ["thread", "dia", "station"]',
                (
                    '"requirements" = ["thread", "dia", "station", "drill_depth", '
                    '"thread_depth"]'
                ),
                '"into" = "bore"',
                (
                    '"drill_depth" = [5.0, 5.2]\n"thread_depth" = [4.0, 4.9]\n'
                    '"plug_tap_lead" = 2.0'
                ),
            ),
            "does not clear 4.9 mm of thread plus the tap's 2 mm lead",
        ),
        (BRACKET, ('"process" = "drill"', '"process" = "bore"'), "process"),
        (
            BRACKET,
            (
                '"thru" = true\n"station"',
                '"thru" = true\n"depth" = [1.0, 2.0]\n"station"',
            ),
            "exactly one of",
        ),
        (
            BRACKET,
            ('"at" = [12.446, 6.096, 0.0]', '"at" = [12.446, 6.096, 7.0]'),
            "foot_hole: breaks out of the part along z",
        ),
        (BRACKET, _BLIND_FOOT_HOLE, "foot_hole: its blind end breaks out"),
        (
            BRACKET,
            (
                '"frame" = "model"\n"requirements" = ["dia", "thru", "station"]',
                '"frame" = "setup"\n"requirements" = ["dia", "thru", "station"]',
            ),
            "foot_hole: expected a model-frame feature",
        ),
        (BRACKET, ('"apex" = [0, 1, 0]\n', ""), "top_arc.apex"),
        (BRACKET, ('"apex" = [0, 1, 0]', '"apex" = [1, 0, 0]'), "square to the arc"),
        (
            DISC,
            ('"at" = [0.0, -2.1082, 8.89]', '"at" = [4.0, -4.0, 8.89]'),
            "breaks out of outside",
        ),
        (DISC, ('"axis" = [0, 1, 0]', '"axis" = [0, -1, 0]'), "behind its entry"),
        (
            DISC,
            (
                '"requirements" = ["dia", "length"]',
                '"requirements" = ["length"]',
                '"dia" = [14.5542, 14.6558]\n',
                "",
            ),
            "outside.dia",
        ),
    ],
)
def test_bad_geometry_is_refused(tmp_path, source, pairs, message):
    path = _variant(tmp_path, source, *pairs)
    part = source.name.removesuffix("-v51.toml")
    with pytest.raises(CadError, match=message):
        load_drilled_block(path, {}, part)


def test_an_axis_no_outside_face_bounds_is_refused(tmp_path):
    # The x faces become reference planes: still located, no longer outside.
    pairs = []
    for face in ("ear_back", "ear_front", "foot_end"):
        old = f'["features"."{face}"]\n"kind" = "face"'
        pairs += [old, old.replace('"face"', '"reference_plane"')]
    path = _variant(tmp_path, BRACKET, *pairs)
    with pytest.raises(
        CadError, match="^cad.features: no outside face, round or corners span x$"
    ):
        load_drilled_block(path, {}, "drilled-bracket")


_SLANT = """["features"."slant"]
"kind" = "tapered_side"
"frame" = "model"
"requirements" = []
"corners" = [[0.0, 0.0, -8.128], [0.0, 0.0, 8.128], [17.78, 6.096, %s]]

["features"."bore"]"""


def test_corners_bound_an_axis_no_outside_face_bounds(tmp_path):
    # The z faces become reference planes; a face square to no model axis
    # declares its corners, and they alone bound z.
    pairs = [
        '["features"."bore"]',
        _SLANT % "8.128",
    ]
    for face in ("near_side", "far_side"):
        old = f'["features"."{face}"]\n"kind" = "face"'
        pairs += [old, old.replace('"face"', '"reference_plane"')]
    values = load_drilled_block(
        _variant(tmp_path, BRACKET, *pairs), {}, "drilled-bracket"
    ).values
    assert values["envelope_z_in"] == pytest.approx(0.64)
    assert values["envelope_x_in"] == pytest.approx(0.70)


def test_a_corner_outside_the_faces_on_its_axis_is_refused(tmp_path):
    # z is spanned by its faces: a corner there must lie between them.
    path = _variant(tmp_path, BRACKET, '["features"."bore"]', _SLANT % "10.0")
    with pytest.raises(
        CadError, match="^slant.corners: a corner lies outside the faces bounding z$"
    ):
        load_drilled_block(path, {}, "drilled-bracket")


def test_a_one_sided_limit_binds_in_mm_beside_a_band_of_its_stem(tmp_path):
    # A `wall` band and a least `wall_min` on one feature: the limit binds
    # `_mm` (printed in inches by the `in` format), the band its own ends.
    path = _variant(
        tmp_path,
        DISC,
        '"requirements" = ["dia", "thru", "wall"]',
        '"requirements" = ["dia", "thru", "wall", "wall_min"]',
        '"wall_nominal" = 2.0066',
        '"wall_nominal" = 2.0066\n"wall_min" = 2.02438',
    )
    cad = load_drilled_block(path, {}, "drilled-disc")
    assert cad.values["bore_wall_min"] == 2.02438
    assert cad.values["bore_wall_min_mm"] == 2.02438
    assert cad.values["bore_wall_min_in"] == pytest.approx(0.077)
    assert bind_text("{{cad.bore_wall_min_mm:in.4dot}}", cad, {}) == ".0797"


def _reference_outside(*fit: str) -> tuple[str, ...]:
    """The disc's outside as a reference size, with an optional fit band."""
    listed = "".join(f', "{line.split(" = ")[0].strip('"')}"' for line in fit)
    return (
        '"requirements" = ["dia", "length"]\n"at" = [0.0, 0.0, 0.0]',
        f'"requirements" = ["dia_ref", "length"{listed}]\n"at" = [0.0, 0.0, 0.0]',
        '"dia" = [14.5542, 14.6558]\n"nominal_dia" = 14.605',
        '"dia_ref" = 14.605' + "".join(f"\n{line}" for line in fit),
    )


def test_a_reference_outside_binds_its_size_and_walls_at_it(tmp_path):
    # Left as bought, no least size given: walls read at the reference.
    values = load_drilled_block(
        _variant(tmp_path, DISC, *_reference_outside()), {}, "drilled-disc"
    ).values
    assert values["outside_dia_ref_in"] == pytest.approx(0.575)
    assert values["outside_dia_least_in"] == pytest.approx(0.575)
    assert values["envelope_x_in"] == pytest.approx(0.575)
    # .575/2 - .083 - .2515/2 = .07875.
    assert values["bore_wall_to_outside_worst_in"] == pytest.approx(0.07875, abs=1e-5)


@pytest.mark.parametrize(
    ("fit", "least_in", "envelope_in"),
    [
        # Under a measured mate: the reference less the most clearance; the
        # envelope at the reference, the most it can be.
        ('"diametral_clearance" = [0.0254, 0.0508]', 0.573, 0.575),
        # Pressed into a measured mate: the reference plus the least; the
        # envelope at the reference plus the most.
        ('"diametral_interference" = [0.01016, 0.03048]', 0.5754, 0.5762),
        # Bought, arriving as small as its least size.
        ('"dia_ref_min" = 14.5542', 0.573, 0.575),
    ],
)
def test_a_reference_outside_turned_to_a_mate_walls_at_its_least(
    tmp_path, fit, least_in, envelope_in
):
    path = _variant(tmp_path, DISC, *_reference_outside(fit))
    values = load_drilled_block(path, {}, "drilled-disc").values
    assert values["outside_dia_least_in"] == pytest.approx(least_in)
    assert values["envelope_x_in"] == pytest.approx(envelope_in)
    assert values["outside_dia_ref_mm"] == pytest.approx(14.605)
    assert values["bore_wall_to_outside_worst_in"] == pytest.approx(
        least_in / 2 - 0.083 - 0.2515 / 2, abs=1e-5
    )


def test_a_banded_outside_binds_its_least(tmp_path):
    values = load_drilled_block(DISC, {}, "drilled-disc").values
    assert values["outside_dia_least_in"] == pytest.approx(0.573)
    assert "outside_dia_ref_mm" not in values
    # A fit printed beside a band is bound as a band, as turned_bush prints it.
    path = _variant(
        tmp_path,
        DISC,
        '"nominal_dia" = 14.605',
        '"nominal_dia" = 14.605\n"diametral_clearance" = [0.0, 0.1]',
    )
    fitted = load_drilled_block(path, {}, "drilled-disc").values
    assert fitted["outside_dia_least_in"] == pytest.approx(0.573)
    assert fitted["outside_diametral_clearance_band_mm"] == [0.0, 0.1]


_REF_BORE = (
    '"requirements" = ["dia", "thru", "wall"]',
    '"requirements" = ["dia_ref", "thru", "wall"]',
    '"dia" = [6.3754, 6.3881]\n"nominal_dia" = 6.3754',
    '"dia_ref" = 6.3754\n"mate" = "DEMO-SHAFT"\n"fit_feel" = "SLIDES IN BY HAND"',
)


def test_a_hole_at_its_reamers_size_binds_no_band_and_walls_at_that_size(tmp_path):
    values = load_drilled_block(
        _variant(tmp_path, DISC, *_REF_BORE), {}, "drilled-disc"
    ).values
    assert values["bore_dia_ref_in"] == pytest.approx(0.251)
    assert values["bore_dia_ref_mm"] == pytest.approx(6.3754)
    assert values["bore_mate"] == "DEMO-SHAFT"
    assert values["bore_fit_feel"] == "SLIDES IN BY HAND"
    assert values["bore_tried_on"] == "DEMO-SHAFT"
    assert not {"bore_dia_min_in", "bore_dia_max_in", "bore_dia_mm"} & set(values)
    assert "bore_dia_band_mm" not in values
    # .573/2 - .083 - .2510/2 = .078.
    assert values["bore_wall_to_outside_worst_in"] == pytest.approx(0.078, abs=1e-5)
    # Finished at assembly, it is not tried on its mate on this traveler.
    (tmp_path / "assembly").mkdir()
    assembly = _variant(
        tmp_path / "assembly",
        _variant(tmp_path, DISC, *_REF_BORE),
        '"mate" = "DEMO-SHAFT"',
        '"mate" = "DEMO-SHAFT"\n"made_at" = "assembly"',
    )
    values = load_drilled_block(assembly, {}, "drilled-disc").values
    assert values["bore_mate"] == "DEMO-SHAFT" and "bore_tried_on" not in values


@pytest.mark.parametrize(
    ("pairs", "message"),
    [
        # Accepted only by trying its mate: no mate, no form.
        (
            ('\n"mate" = "DEMO-SHAFT"', ""),
            "bore.mate: expected a known nonempty string",
        ),
        (
            ('"dia_ref" = 6.3754', '"dia_ref" = 6.3754\n"dia" = [6.3754, 6.3881]'),
            "bore.dia_ref: a hole at its tool's size takes no dia band",
        ),
        (
            ('"dia_ref" = 6.3754', '"dia_ref" = 6.3754\n"nominal_dia" = 6.3754'),
            "bore.dia_ref: a hole at its tool's size takes no dia band",
        ),
        (
            ('"dia_ref" = 6.3754', '"dia_ref" = 6.3754\n"dia_nominal" = 6.3754'),
            "bore.dia_ref: a hole at its tool's size takes no dia band",
        ),
        # A listed acceptance is given.
        (
            (
                '\n"fit_feel" = "SLIDES IN BY HAND"',
                "",
                '["dia_ref",',
                '["dia_ref", "fit_feel",',
            ),
            "bore.fit_feel: missing drawing requirement",
        ),
    ],
)
def test_a_hole_at_its_tools_size_needs_its_mate_and_no_band(tmp_path, pairs, message):
    (tmp_path / "base").mkdir()
    base = _variant(tmp_path / "base", DISC, *_REF_BORE)
    path = _variant(tmp_path, base, *pairs)
    with pytest.raises(CadError, match=message):
        load_drilled_block(path, {}, "drilled-disc")


def test_a_banded_hole_with_an_unlisted_dia_ref_reads_its_band(tmp_path):
    # Not the no-band form: the dia_ref rides along unlisted, the band holds,
    # nothing is tried on a mate, and a fit by feel on it is refused.
    path = _variant(
        tmp_path,
        DISC,
        '"nominal_dia" = 6.3754',
        '"nominal_dia" = 6.3754\n"dia_ref" = 6.3754',
    )
    values = load_drilled_block(path, {}, "drilled-disc").values
    assert values["bore_dia_band_mm"] == pytest.approx([6.3754, 6.3881])
    assert "bore_tried_on" not in values
    (tmp_path / "feel").mkdir()
    feel = _variant(
        tmp_path / "feel", path, '"dia_ref" = 6.3754', '"fit_feel" = "BY HAND"'
    )
    with pytest.raises(CadError, match="bore.fit_feel: a fit by feel is a dia_ref"):
        load_drilled_block(feel, {}, "drilled-disc")


def test_a_feature_is_tried_on_one_mate_bound_once():
    # A manifest field that lands on the same key is refused, never overwritten.
    values = {"bore_tried_on": "DEMO-OTHER"}
    with pytest.raises(CadError, match="bore_tried_on: bound twice"):
        tried_on(values, "bore", "DEMO-SHAFT")
    assert values == {"bore_tried_on": "DEMO-OTHER"}


def test_an_outside_made_to_fit_by_feel_names_its_mate(tmp_path):
    feel = ('"fit_feel" = "TURNS FREE, NO SHAKE"', '"mate" = "DEMO-HUB"')
    path = _variant(tmp_path, DISC, *_reference_outside(*feel))
    values = load_drilled_block(path, {}, "drilled-disc").values
    assert values["outside_fit_feel"] == "TURNS FREE, NO SHAKE"
    assert values["outside_mate"] == "DEMO-HUB"
    assert values["outside_tried_on"] == "DEMO-HUB"
    assert values["outside_dia_least_in"] == pytest.approx(0.575)
    # The acceptance is the drawing's: listed, never bound unlisted.
    (tmp_path / "unlisted").mkdir()
    unlisted = _variant(
        tmp_path / "unlisted",
        DISC,
        *_reference_outside(),
    )
    unlisted = _variant(
        tmp_path,
        unlisted,
        '"dia_ref" = 14.605',
        f'"dia_ref" = 14.605\n{feel[0]}\n{feel[1]}',
    )
    with pytest.raises(CadError, match="outside.fit_feel: missing drawing"):
        load_drilled_block(unlisted, {}, "drilled-disc")
    (tmp_path / "bare").mkdir()
    bare = _variant(tmp_path / "bare", DISC, *_reference_outside(feel[0]))
    with pytest.raises(CadError, match="outside.mate: expected a known"):
        load_drilled_block(bare, {}, "drilled-disc")


@pytest.mark.parametrize(
    ("pairs", "message"),
    [
        (
            ('"nominal_dia" = 14.605', '"nominal_dia" = 14.605\n"dia_ref" = 14.605'),
            "outside.dia_ref: a reference size takes no dia band",
        ),
        (
            ('"nominal_dia" = 14.605', '"nominal_dia" = 14.605\n"dia_ref_min" = 14.5'),
            "outside.dia_ref_min: goes with a dia_ref",
        ),
        (
            _reference_outside('"nominal_dia" = 99.0'),
            "outside.nominal_dia: a reference size takes none",
        ),
        (
            _reference_outside('"dia_ref_min" = 15.0'),
            "outside.dia_ref_min: over the dia_ref",
        ),
        (
            _reference_outside(
                '"dia_ref_min" = 14.5', '"diametral_clearance" = [0.0, 0.1]'
            ),
            "outside.dia_ref_min: a fit sets the least size",
        ),
        (
            _reference_outside('"diametral_clearance" = [0.0, 20.0]'),
            "outside: its least diameter is not positive",
        ),
        (
            _reference_outside(
                '"diametral_clearance" = [0.0, 0.1]',
                '"diametral_interference" = [0.0, 0.1]',
            ),
            "a clearance or a press, not both",
        ),
        (
            _reference_outside('"diametral_interference" = [-0.01, 0.1]'),
            "outside.diametral_interference: expected a positive band",
        ),
    ],
)
def test_a_bad_reference_outside_is_refused(tmp_path, pairs, message):
    path = _variant(tmp_path, DISC, *pairs)
    with pytest.raises(CadError, match=message):
        load_drilled_block(path, {}, "drilled-disc")


_TAPER_PIN = """
["features"."big_end"]
"kind" = "face"
"frame" = "model"
"requirements" = ["plane"]
"plane" = { "frame" = "model", "axis" = "x", "value" = 0.0 }

["features"."small_end"]
"kind" = "face"
"frame" = "model"
"requirements" = ["plane"]
"plane" = { "frame" = "model", "axis" = "x", "value" = 44.45 }

["features"."taper"]
"kind" = "outside_cone"
"frame" = "model"
"requirements" = ["stock"]
"at" = [0.0, 0.0, 0.0]
"axis" = [1.0, 0.0, 0.0]
"stock" = "NO. 3 TAPER PIN"
"dia_ref" = 5.5626
"small_dia_ref" = 4.6366
"length_ref" = 44.45

["features"."ring_hole"]
"kind" = "hole"
"frame" = "model"
"requirements" = ["dia", "thru", "station"]
"at" = [3.81, 0.0, 2.7416]
"axis" = [0.0, 0.0, -1.0]
"dia" = [2.0828, 2.1844]
"nominal_dia" = 2.0828
"thru" = true
"process" = "drill"
"station" = [3.556, 4.064]
"station_nominal" = 3.81
"station_from" = "big_end"
"""


def _taper_pin(tmp_path: Path, *pairs: str) -> Path:
    """The disc's header with a bought taper pin's features, cross-drilled."""
    header = DISC.read_text(encoding="utf-8").split('["features"."back_face"]')[0]
    text = header + _TAPER_PIN
    for old, new in zip(pairs[::2], pairs[1::2], strict=True):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    path = tmp_path / "taper-pin.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_an_outside_cone_bounds_the_part_by_its_large_end(tmp_path):
    cad = load_drilled_block(_taper_pin(tmp_path), {}, "drilled-disc")
    values = cad.values
    assert values["envelope_x_in"] == pytest.approx(1.75)
    assert values["envelope_y_mm"] == pytest.approx(5.5626)
    assert values["envelope_z_mm"] == pytest.approx(5.5626)
    assert values["taper_half_angle_deg"] == pytest.approx(0.5968, abs=1e-4)
    assert values["taper_stock"] == "NO. 3 TAPER PIN"
    assert values["ring_hole_station_in"] == pytest.approx(0.15)
    assert values["ring_hole_x_from_min_in"] == pytest.approx(0.15)
    # A cross hole is not walled by the cone it crosses.
    assert "ring_hole_wall_to_taper_worst_mm" not in values


def test_a_hole_along_an_outside_cone_is_walled_by_its_small_end(tmp_path):
    path = _taper_pin(
        tmp_path,
        '"at" = [3.81, 0.0, 2.7416]\n"axis" = [0.0, 0.0, -1.0]',
        '"at" = [44.45, 0.0, 0.0]\n"axis" = [-1.0, 0.0, 0.0]',
        '"station" = [3.556, 4.064]\n"station_nominal" = 3.81\n'
        '"station_from" = "big_end"\n',
        "",
        '"requirements" = ["dia", "thru", "station"]',
        '"requirements" = ["dia", "thru"]',
    )
    values = load_drilled_block(path, {}, "drilled-disc").values
    # (4.6366 - 2.1844) / 2: the small end less the hole's largest size.
    assert values["ring_hole_wall_to_taper_worst_mm"] == pytest.approx(1.2261)


def test_an_outside_cone_needs_a_small_end_under_its_large_end(tmp_path):
    path = _taper_pin(tmp_path, '"small_dia_ref" = 4.6366', '"small_dia_ref" = 5.6')
    with pytest.raises(CadError, match="^taper: expected a small end under"):
        load_drilled_block(path, {}, "drilled-disc")


# A post turned on three axes: a body and head on a frame whose z is model Y,
# a cross boss on a frame raised up Y, and a boss on a frame tilted 12° about
# Y, through which the datum bore runs on that oblique axis.
_COS, _SIN = 0.9780578828587919, 0.20833333333333331
_INCLINED_POST = f"""
"part" = "inclined-post"
"units" = "mm"

["drawing"]
"number" = "DEMO-INCLINED-POST"
"revision" = "v1"

["material"]
"spec" = "gray iron"
"name" = "gray iron"
"finish" = "paint"

["general_tolerances"]
"edge_break_r" = 0.254
"chamfer_max" = 0.254

["frames"]
"setup" = "unknown"

["frames"."model"]
"origin" = [0.0, 0.0, 0.0]
"x" = [1.0, 0.0, 0.0]
"y" = [0.0, 1.0, 0.0]
"z" = [0.0, 0.0, 1.0]

["frames"."body_axis"]
"origin" = [0.0, 0.0, 0.0]
"x" = [1.0, 0.0, 0.0]
"y" = [0.0, 0.0, -1.0]
"z" = [0.0, 1.0, 0.0]

["frames"."cross_axis"]
"origin" = [0.0, 81.1276, 0.0]
"x" = [1.0, 0.0, 0.0]
"y" = [0.0, 1.0, 0.0]
"z" = [0.0, 0.0, 1.0]

["frames"."tilt_axis"]
"origin" = [0.0, 38.1, 0.0]
"x" = [{_COS}, 0.0, -{_SIN}]
"y" = [0.0, 1.0, 0.0]
"z" = [{_SIN}, 0.0, {_COS}]

["features"."foot"]
"kind" = "face"
"frame" = "model"
"requirements" = ["finish_ra"]
"finish_ra" = 3.2
"plane" = {{ "frame" = "model", "axis" = "y", "value" = 0.0 }}

["features"."body"]
"kind" = "outside_cylinder"
"frame" = "body_axis"
"requirements" = ["dia", "height"]
"at" = [0.0, 0.0, 0.0]
"axis" = [0.0, 0.0, 1.0]
"dia" = [40.386, 40.894]
"nominal_dia" = 40.64
"height" = [94.488, 94.996]
"height_nominal" = 94.742
"length_nominal" = 68.072

["features"."head"]
"kind" = "outside_cylinder"
"frame" = "body_axis"
"requirements" = ["dia"]
"at" = [0.0, 0.0, 68.072]
"axis" = [0.0, 0.0, 1.0]
"dia" = [42.418, 42.926]
"nominal_dia" = 42.672
"length_nominal" = 26.67

["features"."cross_boss"]
"kind" = "outside_cylinder"
"frame" = "cross_axis"
"requirements" = ["dia"]
"at" = [0.0, 0.0, -21.3868]
"axis" = [0.0, 0.0, 1.0]
"dia" = [21.59, 22.098]
"nominal_dia" = 21.844
"length_nominal" = 72.0344

["features"."cross_bore"]
"kind" = "hole"
"frame" = "model"
"requirements" = ["dia", "thru", "separation"]
"at" = [0.0, 81.1276, -21.3868]
"axis" = [0.0, 0.0, 1.0]
"dia" = [11.1379, 11.1506]
"nominal_dia" = 11.1379
"thru" = true
"process" = "ream"
"separation" = [43.0276, 43.3832]
"separation_from" = "tilt_bore"
"separation_axis" = "y"

["features"."mount"]
"kind" = "hole"
"frame" = "model"
"requirements" = ["dia", "thru"]
"at" = [-12.954, 94.742, 0.0]
"axis" = [0.0, -1.0, 0.0]
"dia" = [7.493, 7.5946]
"nominal_dia" = 7.493
"thru" = true
"process" = "drill"

["features"."tilt_boss"]
"kind" = "outside_cylinder"
"frame" = "tilt_axis"
"requirements" = ["dia"]
"at" = [0.0, 0.0, -21.0055]
"axis" = [0.0, 0.0, 1.0]
"dia" = [17.018, 17.526]
"nominal_dia" = 17.272
"length_nominal" = 42.011

["features"."tilt_bore"]
"kind" = "hole"
"frame" = "model"
"requirements" = ["dia", "thru", "height", "unknown"]
"at" = [0.0, 38.1, 0.0]
"axis" = [{_SIN}, 0.0, {_COS}]
"dia" = [11.1379, 11.1506]
"nominal_dia" = 11.1379
"thru" = true
"process" = "ream"
"height" = [37.846, 38.354]
"height_from" = "foot"
"note" = "BREAK BOTH RIMS"

["features"."tilt_face"]
"kind" = "face"
"frame" = "tilt_axis"
"requirements" = ["length"]
"plane" = {{ "frame" = "tilt_axis", "axis" = "z", "value" = -21.0055 }}
"normal" = [0.0, 0.0, -1.0]
"length" = [41.8846, 42.1386]
"length_nominal" = 42.011
"""
_UNCHECKED = {"unchecked_oblique_holes": ["tilt_bore"]}


def _inclined_post(tmp_path: Path, *pairs: str) -> Path:
    text = _INCLINED_POST
    for old, new in zip(pairs[::2], pairs[1::2], strict=True):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    path = tmp_path / "inclined-post.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_named_frames_and_an_oblique_bore_bind_in_the_model_frame(tmp_path):
    path = _inclined_post(tmp_path)
    values = load_drilled_block(path, _UNCHECKED, "inclined-post").values
    # X: the head; Y: body and head stacked up their frame's z (model Y);
    # Z: the cross boss's far end, and the tilted boss's end disc, which
    # reaches 21.0055·cos 12° + 8.636·sin 12° below the axis.
    assert values["envelope_x_mm"] == pytest.approx(42.672)
    assert values["envelope_y_mm"] == pytest.approx(94.742)
    low_z = -(21.0055 * _COS + 17.272 / 2 * _SIN)
    assert values["z_min_mm"] == pytest.approx(low_z)
    assert values["envelope_z_mm"] == pytest.approx(50.6476 - low_z)
    assert values["body_dia_min_in"] == pytest.approx(40.386 / 25.4)
    assert values["body_height_mm"] == pytest.approx(94.742)
    # Rotated outsides wall the holes run along them.
    assert values["mount_wall_to_head_worst_mm"] == pytest.approx(
        42.418 / 2 - 12.954 - 7.5946 / 2
    )
    assert values["mount_wall_to_body_worst_mm"] == pytest.approx(
        40.386 / 2 - 12.954 - 7.5946 / 2
    )
    assert values["cross_bore_wall_to_cross_boss_worst_mm"] == pytest.approx(
        21.59 / 2 - 11.1506 / 2
    )
    # The oblique bore: its bands, text, point and angles.
    assert values["tilt_bore_dia_band_mm"] == [11.1379, 11.1506]
    assert values["tilt_bore_height_min_in"] == pytest.approx(37.846 / 25.4)
    assert values["tilt_bore_note"] == "BREAK BOTH RIMS"
    assert values["tilt_bore_y_mm"] == pytest.approx(38.1)
    assert values["tilt_bore_angle_to_z_deg"] == pytest.approx(12.0247, abs=1e-4)
    assert values["tilt_bore_angle_to_y_deg"] == pytest.approx(90.0)
    # Nothing is judged along its axis.
    assert not any(key.startswith("tilt_bore_wall_to") for key in values)
    # An oblique face binds its bands and nothing positional.
    assert values["tilt_face_length_mm"] == pytest.approx(42.011)
    assert "tilt_face_x_mm" not in values


@pytest.mark.parametrize(
    ("pairs", "parameters", "message"),
    [
        ((), {}, r"^tilt_bore: its axis \[0.2083, 0, 0.9781\] lies along no model"),
        (
            (),
            {"unchecked_oblique_holes": ["tilt_bore", "mount"]},
            "'mount' is not a hole on an oblique axis",
        ),
        (
            (
                '"frame" = "tilt_axis"\n"requirements" = ["dia"]',
                '"frame" = "tilted"\n"requirements" = ["dia"]',
            ),
            _UNCHECKED,
            r"^tilt_boss: .*no \[frames.tilted\] table",
        ),
        (
            (
                '"frame" = "tilt_axis"\n"requirements" = ["length"]',
                '"frame" = "setup"\n"requirements" = ["length"]',
            ),
            _UNCHECKED,
            r"no \[frames.setup\] table",
        ),
        (
            (
                '"length_nominal" = 26.67',
                '"length_nominal" = 26.67\n"z_mm" = [0.0, 1.0]',
            ),
            _UNCHECKED,
            "^head.z_mm: a span along frame body_axis's z axis",
        ),
        (
            ('"y" = [0.0, 0.0, -1.0]', '"y" = [0.0, 0.0, 1.0]'),
            _UNCHECKED,
            "frames.body_axis: expected a right-handed frame",
        ),
        (
            ('"y" = [0.0, 0.0, -1.0]', '"y" = [0.0, 0.5, -1.0]'),
            _UNCHECKED,
            "frames.body_axis: expected orthonormal",
        ),
        # A distance read along Y needs an axis square to Y.
        (
            (f'"axis" = [{_SIN}, 0.0, {_COS}]', f'"axis" = [{_SIN}, {_COS}, 0.0]'),
            _UNCHECKED,
            "tilt_bore's oblique axis is not square to y",
        ),
        (
            (
                '"requirements" = ["dia", "thru", "separation"]',
                '"requirements" = ["dia", "separation"]',
                '"thru" = true\n"process" = "ream"\n"separation"',
                '"into" = "tilt_bore"\n"process" = "ream"\n"separation"',
            ),
            _UNCHECKED,
            "cross_bore.into: tilt_bore runs on an oblique axis",
        ),
    ],
)
def test_bad_frames_and_oblique_holes_are_refused(tmp_path, pairs, parameters, message):
    path = _inclined_post(tmp_path, *pairs)
    with pytest.raises(CadError, match=message):
        load_drilled_block(path, parameters, "inclined-post")


# The post built up: a sleeve and two pad plugs, as made, bonded into a body.
_BUILT_UP = (
    '"units" = "mm"\n',
    '"units" = "mm"\n"construction" = "built_up_permitted"\n',
    '["features"."tilt_face"]',
    (
        '["features"."sleeve"]\n"kind" = "piece"\n"frame" = "model"\n'
        '"requirements" = ["length"]\n"dia_ref" = 21.844\n'
        '"length" = [73.406, 73.914]\n"length_nominal" = 73.66\n\n'
        '["features"."pad"]\n"kind" = "piece"\n"frame" = "model"\n'
        '"requirements" = ["length"]\n"dia_ref" = 17.272\n"count" = 2\n'
        '"length" = [10.922, 11.43]\n"length_nominal" = 11.176\n\n'
        '["features"."tilt_face"]'
    ),
)
_GROUPS = {
    **_UNCHECKED,
    "blank_groups": ["body", "small"],
    "body_blank_dia_fields": ["head.dia"],
    "body_blank_length_fields": ["body.height"],
    "body_piece_allowance_in": 0.1,
    "small_blank_dia_fields": ["sleeve.dia_ref", "pad.dia_ref"],
    "small_blank_length_fields": ["sleeve.length", "pad.length", "pad.length"],
    "small_piece_allowance_in": 0.1,
}


def test_a_built_up_part_is_cut_from_its_blank_groups(tmp_path):
    path = _inclined_post(tmp_path, *_BUILT_UP)
    cad = load_drilled_block(path, _GROUPS, "inclined-post")
    # Each group is one round bar: its largest diameter, and its pieces end
    # to end (band high ends) with one allowance each.
    assert [(axis.name, axis.parameter) for axis in cad.stock_requirement.axes] == [
        ("body dia", "body_blank_dia_in"),
        ("body length", "body_blank_length_in"),
        ("small dia", "small_blank_dia_in"),
        ("small length", "small_blank_length_in"),
    ]
    required = [axis.required_mm for axis in cad.stock_requirement.axes]
    assert required == pytest.approx(
        [42.926, 94.996 + 2.54, 21.844, 73.914 + 2 * 11.43 + 3 * 2.54]
    )
    values = cad.values
    assert values["small_envelope_length_in"] == pytest.approx(required[3] / 25.4)
    # The pieces bind their bands only; the finished envelope still binds.
    assert values["sleeve_length_max_in"] == pytest.approx(73.914 / 25.4)
    assert values["pad_count"] == 2
    assert values["envelope_y_mm"] == pytest.approx(94.742)


@pytest.mark.parametrize(
    ("pairs", "parameters", "message"),
    [
        (_BUILT_UP[2:], _GROUPS, "construction is not built_up_permitted"),
        (_BUILT_UP, {**_GROUPS, "blank_y_in": 4.0}, "drop blank_y_in"),
        (
            _BUILT_UP,
            {k: v for k, v in _GROUPS.items() if k != "small_piece_allowance_in"},
            "process.small_piece_allowance_in: expected a finite number",
        ),
        (
            _BUILT_UP,
            {**_GROUPS, "small_blank_dia_fields": ["sleeve.width"]},
            "'sleeve.width' names no declared feature's field",
        ),
        (
            _BUILT_UP,
            {**_GROUPS, "body_blank_dia_fields": ["foot.finish_ra"]},
            "foot.finish_ra is not a length",
        ),
        (
            _BUILT_UP,
            {**_GROUPS, "blank_groups": ["body", "body"]},
            "unique snake_case names",
        ),
    ],
)
def test_bad_blank_groups_are_refused(tmp_path, pairs, parameters, message):
    path = _inclined_post(tmp_path, *pairs)
    with pytest.raises(CadError, match=message):
        load_drilled_block(path, parameters, "inclined-post")


def test_near_axis_directions_and_rounded_frames_are_model_axes(tmp_path):
    # CAD float noise on a model-frame axis, and a right-handed frame rounded
    # to six places: still model axes, so the walls along them are judged.
    path = _inclined_post(
        tmp_path,
        '"at" = [0.0, 81.1276, -21.3868]\n"axis" = [0.0, 0.0, 1.0]',
        '"at" = [0.0, 81.1276, -21.3868]\n"axis" = [6.12e-17, 0.0, 0.9999999]',
        '"x" = [1.0, 0.0, 0.0]\n"y" = [0.0, 0.0, -1.0]\n"z" = [0.0, 1.0, 0.0]',
        '"x" = [1.0000004, 0.0, 0.0]\n"y" = [0.0, 0.0, -1.0000004]\n'
        '"z" = [0.0, 0.9999996, 0.0]',
    )
    values = load_drilled_block(path, _UNCHECKED, "inclined-post").values
    assert "cross_bore_wall_to_cross_boss_worst_mm" in values
    assert values["mount_wall_to_head_worst_mm"] > 0
    assert values["envelope_y_mm"] == pytest.approx(94.742, abs=1e-3)


@pytest.mark.parametrize(
    ("pairs", "message"),
    [
        (
            ('"at" = [0.0, 38.1, 0.0]', '"at" = [0.0, 38.1, 60.0]'),
            "tilt_bore: its entry lies outside the part along z",
        ),
        (
            (
                '"requirements" = ["dia", "thru", "height", "unknown"]',
                '"requirements" = ["dia", "height", "unknown"]',
                '"thru" = true\n"process" = "ream"\n"height"',
                '"into" = "cross_bore"\n"process" = "ream"\n"height"',
            ),
            "tilt_bore.into: runs on an oblique axis",
        ),
        (
            (
                '"requirements" = ["dia", "thru", "separation"]',
                '"requirements" = ["dia", "separation"]',
                '"thru" = true\n"process" = "ream"\n"separation"',
                '"into" = ["tilt_bore"]\n"process" = "ream"\n"separation"',
            ),
            "cross_bore.into: expected a hole's name",
        ),
    ],
)
def test_an_oblique_hole_is_refused_outside_the_part_or_run_into(
    tmp_path, pairs, message
):
    path = _inclined_post(tmp_path, *pairs)
    with pytest.raises(CadError, match=message):
        load_drilled_block(path, _UNCHECKED, "inclined-post")


def test_blank_group_sizes_read_unlisted_bands_and_bind_the_declared_bar(tmp_path):
    path = _inclined_post(
        tmp_path,
        *_BUILT_UP[:3],
        _BUILT_UP[3].replace('"count" = 2', '"count" = 2\n"socket" = [17.3, 17.5]'),
    )
    parameters = {
        **_GROUPS,
        "small_blank_dia_fields": ["sleeve.dia_ref", "pad.socket"],
        "small_blank_dia_in": 1.25,
    }
    values = load_drilled_block(path, parameters, "inclined-post").values
    assert values["small_envelope_dia_mm"] == pytest.approx(21.844)
    assert values["small_blank_dia_mm"] == pytest.approx(31.75)


@pytest.mark.parametrize(
    ("field", "name", "message"),
    [
        ('"angle" = 12.0', "angle", "pad.angle is not a length"),
        ('"taper_angle_nominal" = 3.0', "taper_angle_nominal", "is not a length"),
        ('"angle_max" = 3.0', "angle_max", "is not a length"),
        ('"angle_ref_min" = 3.0', "angle_ref_min", "is not a length"),
        ('"socket" = [-1.0, 17.5]', "socket", "pad.socket: expected a positive number"),
    ],
)
def test_blank_group_sizes_refuse_angles_and_signed_bands(
    tmp_path, field, name, message
):
    path = _inclined_post(
        tmp_path,
        *_BUILT_UP[:3],
        _BUILT_UP[3].replace('"count" = 2', f'"count" = 2\n{field}'),
    )
    parameters = {**_GROUPS, "small_blank_dia_fields": [f"pad.{name}"]}
    with pytest.raises(CadError, match=message):
        load_drilled_block(path, parameters, "inclined-post")


_POST_PLAN = """\
title = "Built-up post"
part = "P1"
revision = "A"
material = "Gray iron"
stock = "1-3/4 and 1-1/4 rounds"

[cad]
file = "inclined-post.toml"
adapter = "drilled_block"
part = "inclined-post"

[parameters]
unchecked_oblique_holes = ["tilt_bore"]
blank_groups = ["body", "small"]
body_blank_dia_fields = ["head.dia"]
body_blank_length_fields = ["body.height"]
body_piece_allowance_in = 0.1
body_blank_dia_in = 1.75
body_blank_length_in = 4.5
small_blank_dia_fields = ["sleeve.dia_ref", "pad.dia_ref"]
small_blank_length_fields = ["sleeve.length", "pad.length", "pad.length"]
small_piece_allowance_in = 0.1
small_blank_dia_in = 1.25
small_blank_length_in = 5.5

[[tools]]
id = "saw"
description = "Bandsaw"

[[setups]]
title = "Saw blanks"
machine = "Bandsaw"
machine_kind = "other"

[[setups.operations]]
tool = "saw"
instruction = "Saw {{process.small_blank_length_in}} in; bore at {{cad.tilt_bore_angle_to_z_deg:.2f}} deg."
"""


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("", "", ""),
        ("body_blank_length_in = 4.5", "body_blank_length_in = 3.8", "body length"),
        (
            'unchecked_oblique_holes = ["tilt_bore"]',
            'unchecked_oblique_holes = "tilt_bore"',
            "parameters.unchecked_oblique_holes: expected a nonempty list of names",
        ),
    ],
)
def test_a_built_up_plan_renders_from_its_blank_groups(
    tmp_path, capsys, old, new, message
):
    _inclined_post(tmp_path, *_BUILT_UP)
    plan = tmp_path / "plan.toml"
    plan.write_text(_POST_PLAN.replace(old, new) if old else _POST_PLAN, "utf-8")
    profile = tmp_path / "stock.toml"
    profile.write_text(
        'name = "Stock"\nfeatures = []\nenforce = ["stock_fit"]\n', encoding="utf-8"
    )
    out = tmp_path / "traveler.html"
    args = ["traveler", str(plan), "--out", str(out), "--profile", str(profile)]
    assert main(args) == (2 if message else 0)
    error = capsys.readouterr().err
    assert message in error if message else error == ""
    if not message:
        assert "Saw 5.5 in; bore at 12.02 deg." in out.read_text(encoding="utf-8")


_NORMAL_PLANES = (
    '["features"."tilt_face"]',
    (
        '["features"."top"]\n"kind" = "face"\n"frame" = "body_axis"\n'
        '"requirements" = []\n"plane" = { "frame" = "body_axis", '
        '"normal" = [0.0, 0.0, 1.0], "value" = 94.742 }\n\n'
        '["features"."cap"]\n"kind" = "face"\n"frame" = "model"\n'
        '"requirements" = []\n"plane" = { "frame" = "model", '
        '"normal" = [0.0, -0.9999999, 0.0], "value" = -94.742 }\n\n'
        '["features"."ledge"]\n"kind" = "face"\n"frame" = "cross_axis"\n'
        '"requirements" = []\n"plane" = { "frame" = "cross_axis", '
        '"normal" = [0.0, 1.0, 0.0], "value" = 10.0 }\n\n'
        '["features"."tilt_face"]'
    ),
)


def test_a_normal_plane_along_a_model_axis_is_that_axis_plane(tmp_path):
    path = _inclined_post(
        tmp_path,
        '"plane" = { "frame" = "model", "axis" = "y", "value" = 0.0 }',
        '"plane" = { "frame" = "model", "normal" = [0.0, -0.9999999, 0.0], '
        '"value" = 0.0 }',
        '"plane" = { "frame" = "tilt_axis", "axis" = "z", "value" = -21.0055 }',
        '"plane" = { "frame" = "tilt_axis", "normal" = [0.0, 0.0, -1.0], '
        '"value" = 21.0055 }',
        *_NORMAL_PLANES,
    )
    values = load_drilled_block(path, _UNCHECKED, "inclined-post").values
    assert str(values["foot_y_mm"]) == "0.0"
    assert values["tilt_bore_y_from_min_mm"] == pytest.approx(38.1)
    # A named frame's normal plane, and a negative model normal off zero.
    assert values["top_y_mm"] == pytest.approx(94.742)
    assert values["cap_y_mm"] == pytest.approx(94.742)
    assert values["ledge_y_mm"] == pytest.approx(91.1276)
    assert values["tilt_face_length_mm"] == pytest.approx(42.011)
    assert "tilt_face_x_mm" not in values


@pytest.mark.parametrize(
    ("old", "new", "name"),
    [
        (
            '"axis" = "z", "value" = -21.0055 }',
            '"axis" = "z", "normal" = [0.0, 0.0, 1.0], "value" = -21.0055 }',
            "tilt_face",
        ),
        (
            '"frame" = "model", "axis" = "y", "value" = 0.0 }',
            (
                '"frame" = "model", "axis" = "y", "normal" = [0.0, 1.0, 0.0], '
                '"value" = 0.0 }'
            ),
            "foot",
        ),
    ],
)
def test_a_plane_with_both_an_axis_and_a_normal_is_refused(tmp_path, old, new, name):
    path = _inclined_post(tmp_path, old, new)
    with pytest.raises(CadError, match=f"{name}.plane: expected exactly one of"):
        load_drilled_block(path, _UNCHECKED, "inclined-post")


def test_rounding_in_a_frame_and_its_feature_compounds_to_a_model_axis(tmp_path):
    path = _inclined_post(
        tmp_path,
        '"x" = [1.0, 0.0, 0.0]\n"y" = [0.0, 0.0, -1.0]\n"z" = [0.0, 1.0, 0.0]',
        '"x" = [1.0, -9e-7, 0.0]\n"y" = [0.0, 0.0, -1.0]\n"z" = [9e-7, 1.0, 0.0]',
        '"at" = [0.0, 0.0, 68.072]\n"axis" = [0.0, 0.0, 1.0]',
        # Turned: x = 1.8e-6, past the frame tolerance, within rounding.
        '"at" = [0.0, 0.0, 68.072]\n"axis" = [9e-7, 0.0, 0.9999995]',
    )
    values = load_drilled_block(path, _UNCHECKED, "inclined-post").values
    assert values["mount_wall_to_head_worst_mm"] > 0


def test_a_named_frame_feature_turns_only_the_directions_its_kind_reads(tmp_path):
    # A pocket's corner is a corner radius band, not a direction.
    path = _inclined_post(
        tmp_path,
        '["features"."tilt_face"]',
        '["features"."relief"]\n"kind" = "pocket"\n"frame" = "tilt_axis"\n'
        '"requirements" = ["corner"]\n"corner" = [0.2, 0.5]\n'
        '"at" = [0.0, 0.0, -21.0055]\n\n["features"."tilt_face"]',
    )
    values = load_drilled_block(path, _UNCHECKED, "inclined-post").values
    assert values["relief_corner_band_mm"] == [0.2, 0.5]
    assert values["relief_y_mm"] == pytest.approx(38.1)


def test_unchecked_oblique_holes_listed_twice_are_refused(tmp_path):
    path = _inclined_post(tmp_path)
    parameters = {"unchecked_oblique_holes": ["tilt_bore", "tilt_bore"]}
    with pytest.raises(CadError, match="expected a list of unique names"):
        load_drilled_block(path, parameters, "inclined-post")
