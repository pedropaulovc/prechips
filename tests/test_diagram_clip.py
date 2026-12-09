"""Unit and CLI tests for pure-Python SVG ``diagram_clipping`` checks."""

import pytest

from prechips import checks
from prechips.checks import CheckError
from prechips.cli import main
from prechips.diagram_clip import svg_findings
from prechips.traveler import PlanError, load_plan

PLAN_TEMPLATE = """\
title = "Clip test"
part = "DEMO"
revision = "A"
material = "Al"
stock = "Bar"

[[tools]]
id = "em"
description = "1/2 in end mill"

[[setups]]
title = "Face"
machine = "Mill"
diagram = {{ file = "setup.svg", alt = "Setup 1 view."{waivers} }}

[[setups.operations]]
tool = "em"
instruction = "Face top."
"""


def test_clean_svg_has_no_findings():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 120" '
        'font-family="Arial, Helvetica, sans-serif" font-size="12">'
        '<rect x="20" y="30" width="120" height="40"/>'
        '<text x="20" y="20">Top label</text>'
        '<line class="leader" x1="80" y1="50" x2="155" y2="50"/>'
        '<text x="160" y="54">Callout</text>'
        "</svg>"
    )
    assert svg_findings(svg, "clean") == []


@pytest.mark.parametrize(
    ("svg", "kind", "fragment"),
    [
        (
            '<svg xmlns="http://www.w3.org/2000/svg"><text x="10" y="20">Hi</text></svg>',
            "CLIP",
            "extent is unknown",
        ),
        (
            (
                '<svg xmlns="http://www.w3.org/2000/svg" width="100%">'
                '<text x="10" y="20">Hi</text></svg>'
            ),
            "CLIP",
            "extent is unknown",
        ),
        (
            (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60" font-size="14">'
                '<text x="70" y="30">Way too wide label</text></svg>'
            ),
            "CLIP",
            "Way too wide label",
        ),
        (
            (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60" font-size="14">'
                '<text x="5" y="30" text-anchor="end">Left clip</text></svg>'
            ),
            "CLIP",
            "Left clip",
        ),
        (
            (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60" font-size="14">'
                '<text x="10" y="4">Top clip</text></svg>'
            ),
            "CLIP",
            "Top clip",
        ),
        (
            (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60" font-size="14">'
                '<text x="10" y="62">Bottom clip</text></svg>'
            ),
            "CLIP",
            "Bottom clip",
        ),
        (
            (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" font-size="12">'
                '<text x="20" y="40">First label</text>'
                '<text x="40" y="42">Second label</text></svg>'
            ),
            "TEXT",
            "First label / Second label",
        ),
        (
            (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" font-size="12">'
                '<text x="60" y="50">Crossed</text>'
                '<line class="leader" x1="80" y1="20" x2="80" y2="80"/></svg>'
            ),
            "LEADER",
            "Crossed",
        ),
        (
            (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" font-size="12">'
                '<text x="60" y="50">Curved</text>'
                '<g class="leader"><path d="M 40 20 Q 85 50 130 80"/></g></svg>'
            ),
            "LEADER",
            "Curved",
        ),
    ],
)
def test_svg_findings_detects_clip_overlap_and_leader_crossings(svg, kind, fragment):
    found = svg_findings(svg, "pic")
    assert any(item.kind == kind and fragment in item.text for item in found), found


def test_transforms_tspans_halos_and_hidden_elements():
    # Identical halo + text at the same coordinates must not self-overlap;
    # hidden text is ignored; translated text extending past right edge clips.
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" font-size="12">'
        '<text x="20" y="30" class="label-halo">Halo</text>'
        '<text x="20" y="30">Halo</text>'
        '<text x="500" y="50" display="none">Hidden</text>'
        '<text x="20" y="60">Line 1<tspan x="20" dy="16">Line 2</tspan></text>'
        '<g transform="translate(170, 0)"><text x="0" y="30">Shifted out</text></g>'
        "</svg>"
    )
    found = svg_findings(svg, "t")
    assert [f"{f.kind}:{f.text}" for f in found] == ["CLIP:Shifted out"]


def test_dominant_baseline_middle_avoids_false_top_clip():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 40" font-size="12">'
        '<text x="60" y="8" text-anchor="middle" dominant-baseline="middle">Top</text>'
        "</svg>"
    )
    assert svg_findings(svg, "mid") == []


def test_cli_enforces_diagram_clipping_waivers_and_stale_waivers(tmp_path, capsys):
    profile = tmp_path / "clip.toml"
    profile.write_text(
        'name = "Clip"\nfeatures = ["setup_diagrams"]\n'
        'enforce = ["setup_diagrams", "diagram_clipping"]\n',
        encoding="utf-8",
    )
    bad_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60" font-size="14">'
        '<text x="70" y="30">Clipped label</text></svg>'
    )
    (tmp_path / "setup.svg").write_text(bad_svg, encoding="utf-8")
    plan = tmp_path / "plan.toml"
    out = tmp_path / "traveler.html"
    plan.write_text(PLAN_TEMPLATE.format(waivers=""), encoding="utf-8")

    # Unwaived clipping refuses before writing output.
    assert (
        main(["traveler", str(plan), "--profile", str(profile), "--out", str(out)]) == 2
    )
    err = capsys.readouterr().err
    assert "diagram_clipping:" in err
    assert "CLIP |" in err
    assert "--disable-check diagram_clipping" in err
    assert not out.exists()

    # --disable-check opts out cleanly.
    assert (
        main(
            [
                "traveler",
                str(plan),
                "--profile",
                str(profile),
                "--disable-check",
                "diagram_clipping",
                "--out",
                str(out),
            ]
        )
        == 0
    )
    assert out.exists()
    out.unlink()

    # Explicit per-diagram waiver admits the known finding.
    plan.write_text(
        PLAN_TEMPLATE.format(waivers=', clip_waivers = ["CLIP | Clipped label"]'),
        encoding="utf-8",
    )
    assert (
        main(["traveler", str(plan), "--profile", str(profile), "--out", str(out)]) == 0
    )
    assert out.exists()
    assert "clip_waivers" not in out.read_text(encoding="utf-8")
    out.unlink()

    # Fixing the SVG turns the waiver stale and refuses until removed.
    good_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 60" font-size="12">'
        '<text x="10" y="30">Clipped label</text></svg>'
    )
    (tmp_path / "setup.svg").write_text(good_svg, encoding="utf-8")
    assert (
        main(["traveler", str(plan), "--profile", str(profile), "--out", str(out)]) == 2
    )
    err = capsys.readouterr().err
    assert "stale clip_waivers entry" in err
    assert not out.exists()


def test_direct_checks_run_renders_when_html_omitted(tmp_path):
    (tmp_path / "setup.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40" font-size="14">'
        '<text x="50" y="25">Too wide</text></svg>',
        encoding="utf-8",
    )
    plan = tmp_path / "plan.toml"
    plan.write_text(PLAN_TEMPLATE.format(waivers=""), encoding="utf-8")
    with pytest.raises(CheckError, match="diagram_clipping:.*Too wide"):
        checks.run("diagram_clipping", load_plan(plan))


def test_nested_svg_rotated_text_and_arc_leader():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 120" font-size="12">'
        '<svg x="180" y="20" width="40" height="40" viewBox="0 0 40 40">'
        '<text x="10" y="20">Nested clip</text></svg>'
        '<g transform="rotate(90, 100, 60)"><text x="100" y="60">Vertical</text></g>'
        '<path class="leader" d="M 60 60 A 40 40 0 0 1 140 60"/>'
        "</svg>"
    )
    found = svg_findings(svg, "complex")
    assert any(item.kind == "CLIP" and item.text == "Nested clip" for item in found)


def test_clip_waivers_validation_and_pro_profile_skips_diagrams(tmp_path):
    bad_plan = tmp_path / "bad.toml"
    bad_plan.write_text(
        PLAN_TEMPLATE.format(waivers=", clip_waivers = [123]"), encoding="utf-8"
    )
    with pytest.raises(PlanError, match="clip_waivers: expected an array of nonempty"):
        load_plan(bad_plan)

    # Duplicate identical findings require matching waiver multiplicity.
    (tmp_path / "setup.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60" font-size="12">'
        '<text x="80" y="20">Dup</text>'
        '<text x="80" y="45">Dup</text></svg>',
        encoding="utf-8",
    )
    one_waiver = tmp_path / "one.toml"
    one_waiver.write_text(
        PLAN_TEMPLATE.format(waivers=', clip_waivers = ["CLIP | Dup"]'),
        encoding="utf-8",
    )
    with pytest.raises(CheckError, match="CLIP.*Dup"):
        checks.run("diagram_clipping", load_plan(one_waiver))

    two_waivers = tmp_path / "two.toml"
    two_waivers.write_text(
        PLAN_TEMPLATE.format(waivers=', clip_waivers = ["CLIP | Dup", "CLIP | Dup"]'),
        encoding="utf-8",
    )
    checks.run("diagram_clipping", load_plan(two_waivers))

    # A profile without setup_diagrams never runs diagram_clipping.
    profile = tmp_path / "pro_like.toml"
    profile.write_text(
        'name = "ProLike"\nfeatures = []\nenforce = ["op_references"]\n',
        encoding="utf-8",
    )
    out = tmp_path / "out.html"
    assert (
        main(
            ["traveler", str(one_waiver), "--profile", str(profile), "--out", str(out)]
        )
        == 0
    )
    assert out.exists()


def test_relative_font_sizes_percent_and_em_resolve_against_inherited():
    # 85% of 12px = 10.2px fits inside 120px width (would clip if parsed as 85px).
    pct_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 40" font-size="12">'
        '<text x="10" y="24" font-size="85%">Fits nicely</text></svg>'
    )
    assert svg_findings(pct_svg, "pct") == []

    # 2.5em of 12px = 30px clips past 100px width (would pass if parsed as 2.5px).
    em_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50" font-size="12">'
        '<text x="10" y="36" font-size="2.5em">Wide em text</text></svg>'
    )
    found = svg_findings(em_svg, "em")
    assert any(item.kind == "CLIP" and item.text == "Wide em text" for item in found)

    # Unsupported units fall back to inherited default size.
    fallback_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 40" font-size="12">'
        '<text x="10" y="24" font-size="10vw">Fallback</text></svg>'
    )
    assert svg_findings(fallback_svg, "vw") == []


def test_picture_key_alt_prefix_and_utf8_bom_svg_are_handled(tmp_path):
    profile = tmp_path / "clip.toml"
    profile.write_text(
        'name = "Clip"\nfeatures = ["setup_diagrams"]\n'
        'enforce = ["setup_diagrams", "diagram_clipping"]\n',
        encoding="utf-8",
    )
    # Setup diagram uses a palette role (triggering <figure class="picture-key">
    # legend emission) while its own alt starts with "Picture key".
    keyway_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 60" '
        'width="200" height="60" font-family="Arial" font-size="12">'
        '<rect class="part-kept" x="10" y="10" width="40" height="20"/>'
        '<text x="60" y="24">Keyway</text></svg>'
    )
    (tmp_path / "keyway.svg").write_text(keyway_svg, encoding="utf-8")
    # Operation diagram has a UTF-8 BOM, explicit font-family, and no palette
    # roles so traveler.py embeds the raw BOM-prefixed bytes verbatim.
    bare_bom = (
        '\ufeff<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 60" '
        'width="200" height="60" font-family="Arial" font-size="12">'
        '<text x="10" y="24">Plain BOM</text></svg>'
    )
    (tmp_path / "bom.svg").write_bytes(bare_bom.encode("utf-8"))
    plan = tmp_path / "plan.toml"
    plan.write_text(
        'title = "Keyway"\npart = "DEMO"\nrevision = "A"\n'
        'material = "Al"\nstock = "Bar"\n'
        '[[tools]]\nid = "em"\ndescription = "End mill"\n'
        '[[setups]]\ntitle = "Keyway"\nmachine = "Mill"\n'
        'diagram = { file = "keyway.svg", alt = "Picture keyway cut in Setup 1." }\n'
        '[[setups.operations]]\ntool = "em"\ninstruction = "Cut keyway."\n'
        'diagram = { file = "bom.svg", alt = "Picture key dimensions." }\n',
        encoding="utf-8",
    )
    out = tmp_path / "traveler.html"
    assert (
        main(["traveler", str(plan), "--profile", str(profile), "--out", str(out)]) == 0
    )
    assert out.exists()


def test_curved_and_polyline_leaders_emit_one_finding_per_label(tmp_path):
    curved = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" font-size="12">'
        '<text x="60" y="50">Curved</text>'
        '<g class="leader"><path d="M 40 20 Q 85 50 130 80"/></g></svg>'
    )
    found = svg_findings(curved, "curved")
    assert len(found) == 1
    assert found[0].kind == "LEADER"
    assert found[0].text == "Curved"

    # A multi-segment polyline zig-zagging across one label emits one finding.
    poly = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" font-size="12">'
        '<text x="60" y="50">Zigzag</text>'
        '<polyline class="leader" points="70,20 75,80 85,20 90,80"/></svg>'
    )
    poly_found = svg_findings(poly, "poly")
    assert len(poly_found) == 1
    assert poly_found[0].kind == "LEADER"

    # A single clip_waivers entry waives the curved leader cleanly.
    (tmp_path / "setup.svg").write_text(curved, encoding="utf-8")
    plan = tmp_path / "plan.toml"
    plan.write_text(
        PLAN_TEMPLATE.format(waivers=', clip_waivers = ["LEADER | Curved"]'),
        encoding="utf-8",
    )
    checks.run("diagram_clipping", load_plan(plan))


def test_hidden_tspan_and_multiline_xml_whitespace():
    # Hidden <tspan> must not contribute text or width, while tail text still renders.
    hidden_tspan = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 40" font-size="12">'
        '<text x="10" y="24">Hi <tspan display="none">'
        "very long hidden text that would clip right</tspan>there</text></svg>"
    )
    assert svg_findings(hidden_tspan, "hidden_tspan") == []

    # Trailing XML indentation inside <text> must not clip right-tight start text
    # or shift left-tight end-anchored text past x=0.
    start_tight = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 42 40" font-size="12">'
        '<text x="10" y="24">\n  Label\n    </text></svg>'
    )
    assert svg_findings(start_tight, "start_tight") == []

    end_tight = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 42 40" font-size="12">'
        '<text x="32" y="24" text-anchor="end">\n  Label\n    </text></svg>'
    )
    assert svg_findings(end_tight, "end_tight") == []


def test_absolute_svg_extent_units_and_root_rem_and_css_style():
    # Non-px absolute CSS units (in, mm, pt) are accepted as picture extents.
    in_ok = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="3in" height="1in" font-size="12">'
        '<text x="10" y="24">Fits inside 288px</text></svg>'
    )
    assert svg_findings(in_ok, "in_ok") == []

    in_clip = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1in" height="1in" font-size="12">'
        '<text x="70" y="24">Past 96px</text></svg>'
    )
    assert any(f.kind == "CLIP" for f in svg_findings(in_clip, "in_clip"))

    mm_ok = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="50mm" height="20mm" font-size="12">'
        '<text x="10" y="24">Fits mm</text></svg>'
    )
    assert svg_findings(mm_ok, "mm_ok") == []

    # rem resolves against the root <svg> font-size rather than the default 13px size.
    big_root = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40" font-size="24">'
        '<g font-size="8"><text x="10" y="30" font-size="1rem">Big rem</text></g></svg>'
    )
    assert any(f.kind == "CLIP" for f in svg_findings(big_root, "big_root"))

    small_root = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40" font-size="6">'
        '<g font-size="24"><text x="10" y="20" font-size="1rem">Small rem</text></g></svg>'
    )
    assert svg_findings(small_root, "small_root") == []

    # Relative root font-size (%) is applied once, not doubled on the root visit.
    root_pct = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 95 40" font-size="150%">'
        '<text x="10" y="26">Root pct</text></svg>'
    )
    assert svg_findings(root_pct, "root_pct") == []

    # Inline style= honors case-insensitivity, last-wins, and !important.
    last_wins_visible = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40" font-size="12">'
        '<text x="60" y="24" style="display:none; DISPLAY:block">Visible now</text></svg>'
    )
    assert any(f.kind == "CLIP" for f in svg_findings(last_wins_visible, "last_wins"))

    important_hidden = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40" font-size="12">'
        '<text x="60" y="24" style="display:none !important; display:block">Hidden</text></svg>'
    )
    assert svg_findings(important_hidden, "imp_hidden") == []

    important_size = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40">'
        '<text x="10" y="30" style="font-size: 8px; FONT-SIZE: 28px !important">Huge label</text></svg>'
    )
    assert any(f.kind == "CLIP" for f in svg_findings(important_size, "imp_size"))


def test_malformed_arc_flags_do_not_crash():
    for path_d in (
        "M 0 0 A 10 10 0 -1 0 20 20",
        "M 0 0 A 10 10 0 .5 0 20 20",
        "M 0 0 A 10 10 0 2 0 20 20",
        "M 0 0 A 10 10 0 0 1e2 20 20",
        "M 0 0 A 10 10 0 0 1. 20 20",
        "M 0 0 A 10 10 0 1e2 0 20 20",
        "M 0 0 A 10 10 0 1. 0 20 20",
    ):
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60" font-size="12">'
            f'<path class="leader" d="{path_d}"/>'
            '<text x="10" y="30">Safe</text></svg>'
        )
        assert svg_findings(svg, "bad_arc") == []


def test_text_anchor_dx_and_y_only_tspan_continuation():
    # Leading dx shifts the anchor point rather than cancelling on end/middle anchor.
    dx_end = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 110 40" font-size="12">'
        '<text x="90" y="24" dx="30" text-anchor="end">Label</text></svg>'
    )
    assert any(
        f.kind == "CLIP" and f.text == "Label" for f in svg_findings(dx_end, "dx_end")
    )

    dx_mid = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 110 40" font-size="12">'
        '<text x="90" y="24" dx="30" text-anchor="middle">Label</text></svg>'
    )
    assert any(
        f.kind == "CLIP" and f.text == "Label" for f in svg_findings(dx_mid, "dx_mid")
    )

    # A y-only <tspan> under text-anchor="end"/"middle" continues from the
    # aligned end of the preceding chunk rather than unshifted x + W.
    y_only_end = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 110 50" font-size="12">'
        '<text x="100" y="20" text-anchor="end">'
        '<tspan>Long first line</tspan><tspan y="36">Second</tspan></text></svg>'
    )
    assert svg_findings(y_only_end, "y_only_end") == []

    y_only_mid = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 50" font-size="12">'
        '<text x="60" y="20" text-anchor="middle">'
        '<tspan>First</tspan><tspan y="36">Second</tspan></text></svg>'
    )
    assert svg_findings(y_only_mid, "y_only_mid") == []


def test_non_utf8_xml_encoded_svg_passes_and_clips_without_decode_error(tmp_path):
    profile = tmp_path / "clip.toml"
    profile.write_text(
        'name = "Clip"\nfeatures = ["setup_diagrams"]\n'
        'enforce = ["setup_diagrams", "diagram_clipping"]\n',
        encoding="utf-8",
    )
    # Latin-1 encoded SVG with explicit font-family and no palette roles so
    # traveler.py embeds raw latin-1 bytes verbatim.
    latin1_ok = (
        '<?xml version="1.0" encoding="latin-1"?>'
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 60" '
        'width="200" height="60" font-family="Arial" font-size="12">'
        '<text x="10" y="24">\xd812 bore</text></svg>'
    ).encode("latin-1")
    (tmp_path / "setup.svg").write_bytes(latin1_ok)
    plan = tmp_path / "plan.toml"
    plan.write_text(PLAN_TEMPLATE.format(waivers=""), encoding="utf-8")
    out = tmp_path / "traveler.html"
    assert (
        main(["traveler", str(plan), "--profile", str(profile), "--out", str(out)]) == 0
    )

    latin1_clip = (
        '<?xml version="1.0" encoding="latin-1"?>'
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 60 40" '
        'width="60" height="40" font-family="Arial" font-size="14">'
        '<text x="40" y="24">\xd812 too wide</text></svg>'
    ).encode("latin-1")
    (tmp_path / "setup.svg").write_bytes(latin1_clip)
    with pytest.raises(CheckError, match="Ø12 too wide"):
        checks.run("diagram_clipping", load_plan(plan))
