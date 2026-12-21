import base64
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


def _hole(name: str, x: float, y: float, height: str, band: float) -> str:
    """A #47 through hole (x, y) in from the hub: x signed, the height its size."""
    dx, dy = x * 25.4, abs(y) * 25.4
    return f"""
["features"."{name}"]
"kind" = "hole"
"frame" = "model"
"requirements" = ["dia", "thru", "x_from_pivot", "{height}"]
"at" = [{dx}, {8.0 + y * 25.4}, 0.0]
"axis" = [0.0, 0.0, 1.0]
"drill" = "#47"
"dia" = [1.9812, 2.0828]
"nominal_dia" = 1.9939
"thru" = true
"location_from" = "hub_hole"
"x_from_pivot" = [{dx - band}, {dx + band}]
"x_from_pivot_nominal" = {dx}
"{height}" = [{dy - band}, {dy + band}]
"{height}_nominal" = {dy}
"""


def _with_holes(tmp_path, *holes: str) -> Path:
    source = tmp_path / "cad.toml"
    source.write_text(SOURCE.read_text(encoding="utf-8") + "".join(holes), "utf-8")
    return source


def test_drilled_holes_bind_from_the_hub_and_in_the_plate_hold(tmp_path):
    source = _with_holes(
        tmp_path,
        _hole("rod_hole", 5.2389, 0.3329, "y_above_pivot", 0.0508),
        _hole("ref_hole_neg_x", -1.0, -0.11, "y_below_pivot", 0.254),
        _hole("ref_hole_pos_x", 1.0, -0.11, "y_below_pivot", 0.254),
    )
    values = load_arc_strap(source, PARAMETERS, "arc-strap").values
    assert values["rod_hole_from_hub_x_in"] == pytest.approx(5.2389)
    assert values["rod_hole_from_hub_y_in"] == pytest.approx(0.3329)
    assert values["rod_hole_from_hub_y_min_in"] == pytest.approx(0.3309)
    assert values["rod_hole_drill"] == "#47"
    assert values["rod_hole_dia_mm"] == 1.9939
    assert values["rod_hole_dia_max_in"] == pytest.approx(0.082)
    # Signed: the reference holes sit below the hub, one on each side, the
    # height's size binding about the signed offset.
    assert values["ref_hole_neg_x_from_hub_x_in"] == pytest.approx(-1.0)
    assert values["ref_hole_neg_x_from_hub_x_band_mm"] == pytest.approx(
        [-25.654, -25.146]
    )
    assert values["ref_hole_pos_x_from_hub_y_in"] == pytest.approx(-0.11)
    assert values["ref_hole_pos_x_from_hub_y_max_in"] == pytest.approx(-0.1)
    # Setup X from the end stop (hub at 6.000 in), Y from the fence (hub
    # 1.000 in in): above the hub is toward the fence.
    assert values["rod_hole_x_in"] == pytest.approx(11.2389)
    assert values["rod_hole_y_in"] == pytest.approx(0.6671)
    assert values["rod_hole_y_band_mm"] == pytest.approx([16.89354, 16.99514])
    assert values["ref_hole_neg_x_x_in"] == pytest.approx(5.0)
    assert values["ref_hole_neg_x_y_in"] == pytest.approx(1.11)


@pytest.mark.parametrize(
    ("hole", "message"),
    [
        (
            re.sub(
                r'("y_above_pivot_nominal" = )\S+',
                r"\g<1>8.5",
                _hole("rod_hole", 5.2389, 0.3329, "y_above_pivot", 0.0508),
            ),
            "rod_hole.at: disagrees",
        ),
        # The band's sign must be the offset's.
        (
            re.sub(
                r'"x_from_pivot" = .*\n"x_from_pivot_nominal" = .*',
                '"x_from_pivot" = [-25.654, -25.146]\n"x_from_pivot_nominal" = -25.4',
                _hole("ref_hole_pos_x", 1.0, -0.11, "y_below_pivot", 0.254),
            ),
            "ref_hole_pos_x.at: disagrees",
        ),
        (
            _hole("ref_hole_neg_x", 1.0, -0.11, "y_below_pivot", 0.254),
            "on the -X side",
        ),
        (
            _hole("ref_hole_pos_x", 1.0, 0.11, "y_below_pivot", 0.254),
            "ref_hole_pos_x.at: disagrees",
        ),
        (_hole("rod_hole", 5.75, 0.5, "y_above_pivot", 0.0508), "strap's end"),
        (_hole("rod_hole", 0.2, 0.05, "y_above_pivot", 0.0508), "hub hole"),
        (
            _hole("rod_hole", 3.0, 0.45, "y_above_pivot", 0.0508),
            "strap's arcs",
        ),
        (
            _hole("rod_hole", 5.2389, 0.3329, "y_above_pivot", 0.0508).replace(
                '"#47"', '"unknown"'
            ),
            "rod_hole.drill: expected a known",
        ),
        (_hole("spare_hole", 1.0, -0.11, "y_below_pivot", 0.254), "expected exactly"),
    ],
)
def test_a_drilled_hole_the_strap_cannot_carry_refuses(tmp_path, hole, message):
    with pytest.raises(CadError, match=message):
        load_arc_strap(_with_holes(tmp_path, hole), PARAMETERS, "arc-strap")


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
