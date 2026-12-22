import base64
import math
import re
import tomllib
from pathlib import Path
from xml.etree import ElementTree

import pytest

from prechips.cad import CadError
from prechips.cad_arc_strap import load_arc_strap
from prechips.cli import main

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "examples/cad/arc-strap-v50.toml"
PLAN = ROOT / "examples/demo-arc-strap.toml"
PARAMETERS = tomllib.loads(PLAN.read_text(encoding="utf-8"))["parameters"]


def _values(**changes) -> dict:
    return load_arc_strap(SOURCE, PARAMETERS | changes, "arc-strap").values


@pytest.mark.parametrize(("profile", "pictures"), [("pro", 0), ("hobby", 6)])
def test_the_demo_renders_with_every_check(tmp_path, profile, pictures):
    out = tmp_path / "strap.html"
    assert main(["traveler", str(PLAN), "--profile", profile, "--out", str(out)]) == 0
    html = out.read_text(encoding="utf-8")
    assert "DEMO-ARC-STRAP" in html and "Ø.4000–.4005" in html
    assert html.count('class="setup-diagram"') == pictures


def test_limits_envelope_and_facing_heights():
    cad = load_arc_strap(SOURCE, PARAMETERS, "arc-strap")
    values = cad.values
    assert values["thickness_band_mm"] == [2.4638, 2.5146]
    assert values["hub_dia_band_mm"] == [10.16, 10.1727]
    assert values["top_height_band_mm"] == [8.0, 8.508]
    assert values["bottom_height_band_mm"] == [7.492, 8.0]
    assert values["width_mm"] == pytest.approx(16.0)
    # Stations run along the strap; calipers from the hub read the slant to a
    # corner standing .625 (top) or .122 (bottom) above the hub centre.
    assert values["corner_station_band_mm"] == pytest.approx([145.796, 146.304])
    assert values["corner_rise_in"] == pytest.approx(0.6255, abs=1e-4)
    slants = [
        values[f"{name}_slant_{end}_in"]
        for name in ("corner", "foot")
        for end in ("min", "max")
    ]
    assert slants == pytest.approx([5.7740, 5.7939, 5.2114, 5.2314], abs=1e-4)
    # Length corner to corner, bounding height across, finished thickness.
    required = {axis.name: axis.required_mm for axis in cad.stock_requirement.axes}
    assert required == pytest.approx(
        {"length": 291.9567, "width": 29.2443, "thickness": 2.4892}, abs=1e-4
    )
    # .125 blank to .098: .0085 off each face, then .005 finish passes.
    heights = [
        values[f"{name}_z_in"]
        for name in ("rough_face_1", "rough_face_2", "finish_face_1")
    ]
    assert heights == pytest.approx([0.1165, 0.108, 0.103])
    assert values["face_rough_doc_mm"] == pytest.approx(0.2413)
    with pytest.raises(CadError, match="a 0.1160 in blank is not cleaned up"):
        _values(blank_thickness_min_in=0.116)


def test_the_strap_is_placed_in_its_blank_for_the_plate_hold():
    values = _values()
    assert values["part_x_mm"] == pytest.approx([6.4217, 298.3783], abs=1e-4)
    assert values["plate_x_mm"] == [-12.7, 317.5]
    assert values["clamp_x_mm"] == [25.4, 107.95, 196.85, 279.4]
    # The slot's outer wall is the arc 3.375 mm outside the strap's: 0.53 mm
    # left at the fence under the tips and 1.58 mm at the front edge under
    # the hub.
    assert values["fence_margin_mm"] == pytest.approx(0.5267, abs=1e-4)
    assert values["front_margin_mm"] == pytest.approx(1.579, abs=1e-4)
    # The Ø13.9 flange stays 0.54 mm inside the nearer edge at its least.
    assert values["bushing_clear_mm"] == pytest.approx(0.542)


def test_an_accepted_bond_prints_no_bond_line(tmp_path):
    import shutil

    from prechips.traveler import load_plan, render_traveler

    shutil.copytree(ROOT / "examples", tmp_path / "examples")
    plan = tmp_path / "examples/demo-arc-strap.toml"
    text = plan.read_text(encoding="utf-8")
    derated = 'derating = "{{process.bond_derating}}"'
    assert derated in text
    text = text.replace(derated, 'accepted_by = "the shop owner, 2026-01-05"')
    plan.write_text(text, encoding="utf-8")
    loaded = load_plan(plan)
    # The accepted basis is still read and checked like any bond.
    from prechips import milling
    from prechips.turning import load_config

    milling.check(loaded, load_config(None))
    html = render_traveler(loaded)
    # The basis stays in the plan; the sheet prints no provenance line.
    assert "Bond:" not in html
    assert "accepted by" not in html
    assert "data sheet" not in html
    assert "the shop owner" not in html


def test_the_bonded_outline_binds_depths_notches_and_bonded_areas():
    values = _values()
    # 2.4892 thick less the 0.25 skin; the skin plus 0.08 into the tape.
    assert values["outline_wall_depth_mm"] == pytest.approx(2.2392)
    assert values["outline_through_depth_mm"] == pytest.approx(0.33)
    assert values["fence_notch_left_x_mm"] == pytest.approx([2.4, 21.4])
    assert values["fence_notch_right_x_mm"] == pytest.approx([283.4, 302.4])
    assert values["fence_notch_x_mm"] == pytest.approx([2.4, 21.4, 283.4, 302.4])
    # Blank 304.8 × 38.1 less the Ø12.7 hole in the plate; the strap is
    # 16 mm wide along a 291 mm mean arc, less the same hole.
    assert values["blank_bond_area_mm2"] == pytest.approx(11486.2, abs=0.1)
    assert values["strap_bond_area_mm2"] == pytest.approx(4424.3, abs=0.1)
    assert values["fence_waste_area_mm2"] == pytest.approx(2663.2, abs=0.1)
    assert values["front_waste_area_mm2"] == pytest.approx(1372.2, abs=0.1)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"hub_y_mm": 24.8}, "reaches 0.073 mm into the fence"),
        ({"hub_y_mm": 27.4}, "runs 0.421 mm off the blank's clamped edge"),
        ({"hub_x_mm": 148.0}, "runs off the blank's end"),
        ({"clamp_5_x_mm": 100.0}, "expected ascending stations"),
        ({"clamp_6_x_mm": 300.0}, "number the clamps from 1 without gaps"),
        ({"plate_length_mm": 300.0}, "the plate does not back the blank"),
        # The Ø12.7 relief hole leaves 1.26 mm round the Ø.4005 hub hole.
        ({"x_stop_tolerance_mm": 1.5}, "leaves 1.264 mm round the hub hole"),
        # The hole in the plate is 4.7 mm deep.
        ({"ream_tip_z_mm": -4.5}, "ream_tip_z_mm: the tip, 4.5 mm below"),
        ({"bushing_flange_dia_mm": 14.0}, "the flange comes 0.492 mm from"),
        ({"outline_breakthrough_mm": 0.15}, "cuts through the 0.15 mm tape"),
        # The strip is under 2.5 mm from 133.5 to 148.0 mm from the hub.
        (
            {"fence_notch_outer_mm": 148.0},
            r"notches must span 131\.92\.\.149\.60 mm, not 131\.\.148 mm",
        ),
        ({"fence_notch_outer_mm": 153.0}, "the notches must lie on the blank"),
    ],
)
def test_a_placement_or_hold_the_route_cannot_carry_refuses(change, message):
    with pytest.raises(CadError, match=message):
        _values(**change)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        # The -X half must mirror the +X half the bindings are taken from.
        (
            '"corner" = [-145.97834386692335, 23.88664828627485, 0.0]',
            '"corner" = [-145.9, 23.88664828627485, 0.0]',
            "the two ends' corner points are not mirrored",
        ),
        (
            "[[-132.63835287134907, 11.109570274577436, 0.0],",
            "[[-132.6, 11.109570274577436, 0.0],",
            "bottom_arc.ends: not mirrored about the Y axis",
        ),
    ],
)
def test_a_manifest_whose_two_ends_differ_refuses(tmp_path, old, new, message):
    text = SOURCE.read_text(encoding="utf-8")
    assert old in text
    source = tmp_path / "cad.toml"
    source.write_text(text.replace(old, new), encoding="utf-8")
    with pytest.raises(CadError, match=message):
        load_arc_strap(source, PARAMETERS, "arc-strap")


def test_a_partial_hold_or_an_unexpected_feature_set_refuses(tmp_path):
    parameters = {k: v for k, v in PARAMETERS.items() if k != "plate_length_mm"}
    with pytest.raises(CadError, match="the plate hold also need plate_length_mm"):
        load_arc_strap(SOURCE, parameters, "arc-strap")
    text = SOURCE.read_text(encoding="utf-8")
    assert text.count('["features"."top_arc"]') == 1
    source = tmp_path / "cad.toml"
    source.write_text(
        text.replace('["features"."top_arc"]', '["features"."upper_arc"]'),
        encoding="utf-8",
    )
    with pytest.raises(CadError, match="expected exactly"):
        load_arc_strap(source, PARAMETERS, "arc-strap")


def test_strap_pictures_land_leaders_on_features_and_key_roles_truthfully():
    from prechips.profiles import HOBBY
    from prechips.traveler import load_plan, render_traveler

    html = render_traveler(load_plan(PLAN), profile=HOBBY)
    key, *_, outline, inspect = [
        ElementTree.fromstring(base64.b64decode(picture))
        for picture in re.findall(r'src="data:image/svg\+xml;base64,([^"]+)"', html)
    ]
    svg = "{http://www.w3.org/2000/svg}"
    words = " ".join(text.text for text in key.iter(f"{svg}text"))
    assert "vise jaw, work holder" in words and "tape, bond" in words
    assert "<dt>Bond:</dt>" not in html
    assert not {"strap", "clamp", "hold-down"} & set(re.split(r"[ ,]+", words))

    def group(root, role):
        return root.find(f"{svg}g[@class='{role}']")

    # Bonded outline: tape under the blank, no edge clamp (only the two vise
    # jaws hold the plate), the hub screw as hardware.
    assert len(group(outline, "bond")) == 1 and len(group(outline, "clamp")) == 2
    hardware = [
        e for e in outline.iter(f"{svg}circle") if e.get("class") == "part-rest"
    ]
    assert len(hardware) == 1
    # Inspection: the edge heights are called out on the hub's centre line,
    # at its two ends on the top and bottom edges, and the corner on its vertex.
    line = group(inspect, "centre-line")[0]
    hole = group(inspect, "holes")[0]
    assert line.get("x1") == line.get("x2") == hole.get("cx")
    dots = {
        (dot.get("cx"), dot.get("cy"))
        for dot in inspect.iter(f"{svg}circle")
        if dot.get("class") == "leader-dot"
    }
    assert {(line.get("x1"), line.get("y1")), (line.get("x1"), line.get("y2"))} <= dots
    # The corner is the outline's right-most point.
    path = group(inspect, "part-kept")[0].get("d")
    points = [
        tuple(map(float, pair)) for pair in re.findall(r"([\d.]+)[ ,]([\d.]+)", path)
    ]
    corner = max(points)
    assert any((float(x), float(y)) == pytest.approx(corner, abs=0.06) for x, y in dots)


def test_plate_pictures_draw_the_supports_their_beam_declares():
    from prechips.cad_diagrams import render_cad_svg
    from prechips.profiles import HOBBY
    from prechips.traveler import load_plan, render_traveler

    svg = "{http://www.w3.org/2000/svg}"
    cad = load_arc_strap(SOURCE, PARAMETERS, "arc-strap")
    content = (ROOT / "examples/diagrams/demo-arc-strap/rough.svg").read_bytes()
    jacks = (("jack", -6.35, "table"), ("jack_screw", 311.15, "block"))

    def heads(**supports):
        root = ElementTree.fromstring(
            render_cad_svg(content, cad, PARAMETERS, **supports)
        )
        words = " ".join(text.text or "" for text in root.iter(f"{svg}text"))
        group = root.find(f"{svg}g[@class='fixture-support']")
        circles = [] if group is None else list(group.iter(f"{svg}circle"))
        return circles, words

    circles, words = heads(supports=jacks)
    # Hidden under the plate: unfilled heads at each support's station, the
    # plate drawn 640 px long from x 40.
    scale = 640 / PARAMETERS["plate_length_mm"]
    stations = [40 + (x - PARAMETERS["plate_start_x_mm"]) * scale for _, x, _ in jacks]
    assert [float(c.get("cx")) for c in circles] == pytest.approx(stations, abs=0.06)
    assert {c.get("fill") for c in circles} == {"none"}
    assert "jack and jack screw under the plate" in words
    circles, words = heads()
    assert circles == [] and "under the plate" not in words
    # Pads half an inch in from the plate's ends stand under the end stop's
    # X0 line and the fence's Y0 label: the leader rises from the left head's
    # side, clear of both, not down the X0 line.
    ends = (("jack_screw", 0.0, "block"), ("jack", 304.8, "table"))
    root = ElementTree.fromstring(
        render_cad_svg(content, cad, PARAMETERS, supports=ends)
    )
    x0 = 40 - PARAMETERS["plate_start_x_mm"] * scale
    # Each leader's points run label, knee, anchor: x and y space-separated.
    tips = [
        float(line.get("points").split()[-2]) for line in root.iter(f"{svg}polyline")
    ]
    assert any(abs(tip - (x0 - 9)) < 0.06 for tip in tips)
    assert not any(abs(tip - x0) < 2 for tip in tips)
    # A lone jack under the fence's Y0 label moves that label left of it.
    right = (("jack", 304.8, "table"),)
    root = ElementTree.fromstring(
        render_cad_svg(content, cad, PARAMETERS, supports=right)
    )
    head = 40 + (304.8 - PARAMETERS["plate_start_x_mm"]) * scale
    y0 = next(text for text in root.iter(f"{svg}text") if text.text == "Y0: fence face")
    assert float(y0.get("x")) < head - 9
    tips = [
        float(line.get("points").split()[-2]) for line in root.iter(f"{svg}polyline")
    ]
    assert any(abs(tip - head) < 0.06 for tip in tips)
    # The demo's plate setups declare both jacks on every beam: each of its
    # four plate pictures draws them.
    html = render_traveler(load_plan(PLAN), profile=HOBBY)
    drawn = [
        len(group)
        for picture in re.findall(r'src="data:image/svg\+xml;base64,([^"]+)"', html)
        for group in ElementTree.fromstring(base64.b64decode(picture)).iter(f"{svg}g")
        if group.get("class") == "fixture-support"
    ]
    assert sorted(drawn)[-4:] == [2, 2, 2, 2] and sum(drawn) == 8


@pytest.mark.parametrize("station", [float("nan"), float("inf"), 10**400, "0"])
def test_a_support_the_pictures_cannot_place_refuses(station):
    from prechips.traveler import PlanError, _beam_supports

    # Read even with milling_deflection disabled, which would refuse them.
    with pytest.raises(PlanError, match="finite station_mm"):
        _beam_supports({"supports": []}, "setup")
    support = {"kind": "jack", "station_mm": station, "rests_on": "table"}
    with pytest.raises(PlanError, match="finite station_mm"):
        _beam_supports({"supports": [support]}, "setup")


# The demo's blank is 12.0 in from X0 and its plate starts at X -12.7: a
# 317.5 mm plate ends flush with the blank's right end.
@pytest.mark.parametrize("plate_length_mm", [317.5, 318.5, 367.5])
def test_bonded_blank_tape_stays_on_the_plate_and_shows(plate_length_mm):
    from prechips.strap_diagrams import _blank_plan, _Plan, _tape_peek

    plan = _Plan(_values(plate_length_mm=plate_length_mm), PARAMETERS)
    groups = {"part-waste": []}
    box = _blank_plan(groups, plan, ("part-waste",))
    (_, blank, _), (_, tape, _) = groups["part-waste"][0], _tape_peek(plan, box)

    def edges(rect):
        x, y = float(rect["x"]), float(rect["y"])
        return x + float(rect["width"]), y + float(rect["height"])

    (blank_right, blank_front), (right, front) = edges(blank), edges(tape)
    assert right <= plan.px(plan.plate[1]) + 0.01
    assert front <= plan.py(plan.plate_width - plan.fence) + 0.01
    # At least a pixel of tape shows past the blank's right end or front edge.
    assert max(right - blank_right, front - blank_front) >= 1.0


_REF_HOLES = "".join(
    f"""
["features"."ref_hole_{side}_x"]
"kind" = "hole"
"frame" = "model"
"requirements" = ["at", "dia", "thru"]
"at" = [{x}, 5.206, 0.0]
"axis" = [0.0, 0.0, 1.0]
"dia" = [1.994, 2.096]
"thru" = true
"""
    for side, x in (("pos", 25.4), ("neg", -25.4))
)
_REF_RELIEF = {
    "ref_relief_dia_mm": 3.302,
    "ref_relief_depth_mm": 2.794,
    "ref_drill_tip_z_mm": -1.1,
}


def _with_ref_holes(tmp_path, old="", new="", **changes) -> dict:
    assert old in _REF_HOLES
    source = tmp_path / "cad.toml"
    holes = _REF_HOLES.replace(old, new, 1) if old else _REF_HOLES
    source.write_text(SOURCE.read_text(encoding="utf-8") + holes, encoding="utf-8")
    return load_arc_strap(source, PARAMETERS | changes, "arc-strap").values


def test_reference_holes_are_placed_and_take_their_tape_off_the_bond(tmp_path):
    plain = _values()
    assert "ref_hole_x_mm" not in plain and "strap_lift_width_mm" not in plain
    relieved = _with_ref_holes(tmp_path, **_REF_RELIEF)
    # The hub sits at X 152.4, Y 25.4 in the blank; the holes 1.00 either side
    # of it and .11 further from the fence.
    assert relieved["ref_hole_x_mm"] == pytest.approx([127.0, 177.8])
    assert relieved["ref_hole_y_mm"] == pytest.approx(28.194)
    assert relieved["ref_hole_x_in"] == pytest.approx([5.0, 7.0])
    # Without a relief the tape is lost under the hole's own opening only.
    for values, dia in ((relieved, 3.302), (_with_ref_holes(tmp_path), 2.096)):
        lost = math.pi * dia**2 / 4
        for key in ("blank_bond_area_mm2", "strap_bond_area_mm2"):
            assert plain[key] - values[key] == pytest.approx(2 * lost)
        assert values["strap_lift_width_mm"] == pytest.approx(math.sqrt(256 - lost))
        assert values["fence_waste_area_mm2"] == plain["fence_waste_area_mm2"]


@pytest.mark.parametrize(
    ("old", "new", "changes", "message"),
    [
        ("ref_hole_neg_x", "ref_hole_low", {}, "expected exactly"),
        ('"thru" = true', '"thru" = false', {}, "expected a through hole along Z"),
        ('"kind" = "hole"', '"kind" = "slot"', {}, "expected a model-frame hole"),
        ("[-25.4, 5.206", "[-25.4, 5.3", {}, "not the mirror"),
        ("[1.994, 2.096]", "[1.994, 2.2]", {}, "not the mirror"),
        ("", "", {"ref_relief_dia_mm": 12.0}, "past the strap's edge"),
        ("", "", {"ref_relief_dia_mm": 3.0}, "leaves 0.452 mm round"),
        ("", "", {"ref_drill_tip_z_mm": -2.5}, "the tip, 2.5 mm below"),
        ("", "", {"ref_drill_tip_z_mm": 0.5}, "the tip, -0.5 mm below"),
    ],
)
def test_a_malformed_reference_hole_or_relief_refuses(
    tmp_path, old, new, changes, message
):
    with pytest.raises(CadError, match=message):
        _with_ref_holes(tmp_path, old, new, **(_REF_RELIEF | changes))


@pytest.mark.parametrize(
    ("x", "y", "message"),
    [
        (25.4, 1.2, "breaks out of the strap"),
        (25.4, 16.0, "breaks out of the strap"),
        # The same distance off the arcs' centre, on its far side.
        (25.4, 1623.23, "breaks out of the strap"),
        (5.5, 6.0, "clear of the hub"),
        # Clear of the hub hole, over the plate's Ø12.7 relief round it.
        (6.4, 5.206, "over the plate's hub relief"),
    ],
)
def test_reference_holes_off_the_strap_or_in_the_hub_refuse(tmp_path, x, y, message):
    source = tmp_path / "cad.toml"
    holes = _REF_HOLES.replace("25.4", str(x)).replace("5.206", str(y))
    source.write_text(SOURCE.read_text(encoding="utf-8") + holes, encoding="utf-8")
    with pytest.raises(CadError, match=message):
        load_arc_strap(source, PARAMETERS, "arc-strap")


def test_reference_reliefs_need_the_blind_hub_reliefs_parameters(tmp_path):
    source = tmp_path / "cad.toml"
    source.write_text(SOURCE.read_text(encoding="utf-8") + _REF_HOLES, encoding="utf-8")
    through = {
        key: value
        for key, value in PARAMETERS.items()
        if key not in ("hub_relief_depth_mm", "relief_floor_clearance_mm")
    }
    with pytest.raises(CadError, match="also needs the blind hub relief's"):
        load_arc_strap(source, through | _REF_RELIEF, "arc-strap")


_ROD_HOLE = """
["features"."rod_hole"]
"kind" = "hole"
"frame" = "model"
"requirements" = ["at", "dia", "thru", "x_from_pivot", "y_above_pivot"]
"at" = [133.067, 16.456, 0.0]
"axis" = [0.0, 0.0, 1.0]
"dia" = [1.994, 2.096]
"thru" = true
"x_from_pivot" = [133.016, 133.118]
"y_above_pivot" = [8.405, 8.507]
"""


def _with_rod_hole(tmp_path, old="", new="", holes=_REF_HOLES, **changes) -> dict:
    assert old in _ROD_HOLE
    source = tmp_path / "cad.toml"
    rod = _ROD_HOLE.replace(old, new, 1) if old else _ROD_HOLE
    text = SOURCE.read_text(encoding="utf-8") + holes + rod
    source.write_text(text, encoding="utf-8")
    parameters = PARAMETERS | _REF_RELIEF | changes
    return load_arc_strap(source, parameters, "arc-strap").values


def test_a_rod_pin_hole_is_placed_and_takes_its_tape_off_the_bond(tmp_path):
    two = _with_ref_holes(tmp_path, **_REF_RELIEF)
    three = _with_rod_hole(tmp_path)
    # The hub sits at X 152.4, Y 25.4 in the blank; the top arc is on the
    # fence's side of it.
    assert three["rod_hole_x_mm"] == pytest.approx(285.467)
    assert three["rod_hole_y_mm"] == pytest.approx(16.944)
    assert three["rod_hole_from_hub_x_band_mm"] == [133.016, 133.118]
    assert three["rod_hole_from_hub_y_min_in"] == pytest.approx(8.405 / 25.4)
    lost = math.pi * 3.302**2 / 4
    for key in ("blank_bond_area_mm2", "strap_bond_area_mm2"):
        assert two[key] - three[key] == pytest.approx(lost)
    # No lift patch holds it together with a reference hole.
    assert three["strap_lift_width_mm"] == two["strap_lift_width_mm"]


@pytest.mark.parametrize(
    ("old", "new", "changes", "message"),
    [
        ('"thru" = true', '"thru" = false', {}, "expected a through hole along Z"),
        ("[1.994, 2.096]", "[1.994, 2.2]", {}, "not the reference holes'"),
        ("[133.067,", "[133.2,", {}, "x_from_pivot: the hole lies outside"),
        ("16.456", "16.6", {}, "y_above_pivot: the hole lies outside"),
        ("", "", {"holes": ""}, "expected exactly"),
        # Its relief reaches the slanted end before it reaches either arc.
        ("", "", {"ref_relief_dia_mm": 7.2}, "past the strap's edge"),
    ],
)
def test_a_malformed_rod_pin_hole_refuses(tmp_path, old, new, changes, message):
    with pytest.raises(CadError, match=message):
        _with_rod_hole(tmp_path, old, new, **changes)


@pytest.mark.parametrize(
    ("x", "y", "message"),
    [
        (133.067, 12.0, "breaks out of the strap's \\+X end"),
        # Out through the tip land, and through each arc.
        (145.0, 26.0, "breaks out of the strap's \\+X end"),
        (120.0, 24.5, "breaks out of the strap's \\+X end"),
        (120.0, 9.5, "breaks out of the strap's \\+X end"),
        (-133.067, 16.456, "expected positive drawing limits"),
        # Over the hub hole, and too near the reference hole for one patch.
        (1.0, 9.0, "the strap's width beyond"),
        (30.0, 12.0, "the strap's width beyond"),
    ],
)
def test_a_rod_pin_hole_off_the_strap_or_beside_a_reference_hole_refuses(
    tmp_path, x, y, message
):
    source = tmp_path / "cad.toml"
    rod = _ROD_HOLE.replace("[133.067, 16.456", f"[{x}, {y}")
    rod = rod.replace("[133.016, 133.118]", f"[{x - 0.05}, {x + 0.05}]")
    rod = rod.replace("[8.405, 8.507]", f"[{y - 8.05}, {y - 7.95}]")
    text = SOURCE.read_text(encoding="utf-8") + _REF_HOLES + rod
    source.write_text(text, encoding="utf-8")
    with pytest.raises(CadError, match=message):
        load_arc_strap(source, PARAMETERS, "arc-strap")


def test_a_rod_pin_hole_in_its_band_must_stay_in_the_strap(tmp_path):
    """The hole clears the slanted end where it is drawn, not at its limit."""
    _with_rod_hole(tmp_path, "[133.016, 133.118]", "[132.8, 133.4]")
    with pytest.raises(CadError, match="breaks out of the strap's"):
        _with_rod_hole(tmp_path, "[133.016, 133.118]", "[131.0, 137.0]")


def test_a_relief_without_reference_holes_refuses():
    with pytest.raises(CadError, match="the strap has no reference hole"):
        _values(**_REF_RELIEF)
