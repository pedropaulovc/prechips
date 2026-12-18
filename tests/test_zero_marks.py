"""The generated vise and plate pictures (clamp-half, hex-block, plate-strap,
turned-shaft vise) mark the X, Y and Z zeros their hold sets, as datum
labels naming the feature each is set on, and keep them in the picture."""

import re
import tomllib
from pathlib import Path
from xml.etree import ElementTree

import pytest

from prechips._font_metrics import text_width
from prechips.cad import load_cad
from prechips.cad_diagrams import SVG_NS, render_cad_svg
from prechips.clamp_diagrams import _SPLIT

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
SVG = f"{{{SVG_NS}}}"
# The tap's guide, which the demo's sheet (drilling only) does not state.
TAP = {"tap_guide_dia_mm": 12.7, "tap_guide_point_dia_mm": 4.7625}


def _plan(plan: str, part: str | None = None) -> tuple[dict, dict]:
    """The plan's (or its named member's) CAD entry and parameters."""
    data = tomllib.loads((EXAMPLES / plan).read_text(encoding="utf-8"))
    parameters = dict(data.get("parameters", {}))
    if part is None:
        return data["cad"], parameters
    cad = next(member for member in data["parts"] if member["id"] == part)
    return cad, parameters | cad.get("parameters", {})


def _load(plan: str, part: str | None = None, **extra) -> tuple:
    cad, parameters = _plan(plan, part)
    parameters |= extra
    return load_cad(EXAMPLES / cad["file"], parameters, cad["adapter"], cad["part"]), (
        parameters
    )


def _template(plan: str, picture: str | dict) -> bytes:
    """A demo picture's template file, or a ``clamp-half`` template from its
    ``data-*`` attributes."""
    if isinstance(picture, str):
        return (EXAMPLES / "diagrams" / Path(plan).stem / picture).read_bytes()
    extra = "".join(f' data-{key}="{value}"' for key, value in picture.items())
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" data-cad-template="clamp-half"'
        f"{extra}/>"
    ).encode()


def _supports(plan: str, picture: str, parameters: dict) -> tuple:
    """The supports the setup drawn by ``picture`` declares under its beam."""
    data = tomllib.loads((EXAMPLES / plan).read_text(encoding="utf-8"))
    setup = next(
        s
        for s in data["setups"]
        if s.get("diagram", {}).get("file", "").endswith(picture)
    )

    def bound(value):
        name = re.fullmatch(r"\{\{process\.(\w+)\}\}", str(value))
        return parameters[name[1]] if name else value

    return tuple(
        (s["kind"], bound(s["station_mm"]), s["rests_on"])
        for s in setup["beam"].get("supports", [])
    )


def _labels(svg: bytes) -> list[str]:
    root = ElementTree.fromstring(svg)
    return [
        text.text or ""
        for text in root.iter(f"{SVG}text")
        if text.get("class") == "datum-label"
    ]


LYING = ["X0 (near side) Y0", "Z0 (parallels)"]
CLAMP = [
    *(
        (name, part, expected)
        for part in ("front", "back")
        for name, expected in (
            ("first-end.svg", ["X0 Y0 (axis)", "Z0 (faced end)"]),
            ("length.svg", ["X0 Y0 (axis)", "Z0 (parallels)"]),
            ("bottom.svg", ["Y0 (fixed jaw)", *LYING]),
            ("height.svg", ["Y0 (fixed jaw)", *LYING]),
            ("mating.svg", ["Y0 (BOTTOM)", *LYING]),
            ("outside.svg", ["Y0 (BOTTOM)", *LYING]),
            ("drill.svg", ["Y0 (BOTTOM)", *LYING]),
        )
    ),
    ("face-off.svg", "back", ["Y0 (BOTTOM)", "X0 (near side) Y0", "Z0 (MATING face)"]),
    (
        {"step": "half", "up": "outside", "work": "tap"},
        "back",
        ["Y0 (BOTTOM)", *LYING],
    ),
    ("pair.svg", "back", ["X0: near sides", "Y0: split line", "Z0: parallels"]),
]


@pytest.mark.parametrize(
    "plan, picture, part, expected",
    [
        *(("demo-clamp-pair.toml", *case) for case in CLAMP),
        *(
            ("demo-hex-block.toml", name, None, expected)
            for name, expected in (
                ("bottom-drill.svg", ["X0 Y0: hex axis", "Z0: faced end"]),
                ("bottom-tap.svg", ["X0 Y0: hex axis", "Z0: faced end"]),
                ("top-drill.svg", ["X0 Y0: hex axis", "Z0: parallels"]),
                ("top-tap.svg", ["X0 Y0: hex axis", "Z0: parallels"]),
                ("cross.svg", ["X0: bottom end", "Y0: hex axis", "Z0: top corner"]),
            )
        ),
        *(
            (
                "demo-arc-strap.toml",
                name,
                None,
                ["X0: end stop", "Y0: fence face", "Z0: plate top"],
            )
            for name in ("rough.svg", "finish.svg", "hub.svg", "outline.svg")
        ),
        (
            "demo-turned-shaft.toml",
            "flats.svg",
            None,
            ["X0 datum end", "Y0 axis", "Z0 top of O.D."],
        ),
    ],
)
def test_each_hold_names_every_zero_it_sets(plan, picture, part, expected):
    cad, parameters = _load(plan, part, **TAP)
    supports = (
        _supports(plan, picture, parameters) if plan == "demo-arc-strap.toml" else ()
    )
    svg = render_cad_svg(_template(plan, picture), cad, parameters, supports=supports)
    labels = _labels(svg)
    assert sorted(labels) == sorted(expected)
    assert {a for label in labels for a in re.findall(r"\b([XYZ])0\b", label)} == {
        "X",
        "Y",
        "Z",
    }


def test_both_halves_picture_names_the_zeros_for_each():
    parts = {part: _load("demo-clamp-pair.toml", part) for part in ("front", "back")}
    template = _template(
        "demo-clamp-pair.toml",
        {"halves": "both", "step": "half", "up": "mating", "work": "face"},
    )
    labels = _labels(render_cad_svg(template, *parts["front"], parts=parts))
    assert sorted(labels) == sorted(
        ["Y0 (BOTTOM)", "Z0 (parallels)", "X0 (near side) Y0", "X0 (near side) Y0"]
    )


@pytest.mark.parametrize("section_in", [0.75, 1.0, 1.5])
@pytest.mark.parametrize("picture", ["first-end.svg", "bottom.svg", "height.svg"])
def test_a_wider_bar_keeps_the_view_along_the_jaws_left_of_the_plan(
    section_in, picture
):
    # The side view and its labels on the bar's section (lying bottom or top
    # up, or upright) stay in the left column whatever the bar.
    cad, parameters = _load("demo-clamp-pair.toml", "back", blank_section_in=section_in)
    root = ElementTree.fromstring(
        render_cad_svg(_template("demo-clamp-pair.toml", picture), cad, parameters)
    )
    names = {"Y0 (fixed jaw)", "Z0 (parallels)", "Z0 (faced end)"}
    names |= {"BOTTOM face up", "TOP face up", "sawn END up"}
    spans = []
    for text in root.iter(f"{SVG}text"):
        if text.text not in names:
            continue
        width = text_width(text.text, 14, bold=text.get("class") == "datum-label")
        x = float(text.get("x"))
        start = x - width if text.get("text-anchor") == "end" else x
        spans.append((start, start + width))
    assert len(spans) >= 2
    assert all(9.9 <= start and end <= _SPLIT for start, end in spans), spans


SHAFT = EXAMPLES / "cad/turned-shaft-v51.toml"
SHAFT_PARAMETERS = {
    "stock_dia_in": 0.25,
    "blank_length_in": 7.125,
    "as_supplied_outer": 1,
    "end_stickout_in": 0.5,
    "vise_jaw_from_x0_mm": 5.0,
    "vise_jaw_to_x0_mm": 163.6738,
    "flat_mill_dia_mm": 3.175,
}
LONG_FLAT = (
    '"span" = [50.8, 60.325]',
    '"span" = [50.8, 160.0]',
    '"length" = [8.763, 10.287]\n"length_nominal" = 9.525\n"station" = [47.371',
    '"length" = [109.0, 109.4]\n"length_nominal" = 109.2\n"station" = [47.371',
)


def _z0_anchor(svg: bytes) -> float:
    """Where the Z0 callout's leader lands, page x."""
    root = ElementTree.fromstring(svg)
    label = next(
        text for text in root.iter(f"{SVG}text") if text.text == "Z0 top of O.D."
    )
    for line in root.iter(f"{SVG}polyline"):
        numbers = [float(n) for n in line.get("points").split()]
        if abs(numbers[0] - float(label.get("x"))) < 0.01:
            return numbers[-2]
    raise AssertionError("no leader for Z0")


@pytest.mark.parametrize(
    "edits, attrs",
    [
        (LONG_FLAT, ' data-flats="flat_a flat_b"'),
        ((), ' data-flats="flat_a" data-flats-done="flat_b"'),
        (LONG_FLAT, ' data-flats="flat_a" data-flats-done="flat_b"'),
    ],
)
def test_the_shafts_z0_lands_on_the_uncut_od(tmp_path, edits, attrs):
    # A long flat, or one milled before, never takes the Z0 leader: it lands
    # on the full O.D., outside every flat drawn (milled now or before).
    text = SHAFT.read_text(encoding="utf-8")
    for old, new in zip(edits[::2], edits[1::2], strict=True):
        assert text.count(old) == 1
        text = text.replace(old, new)
    source = tmp_path / "cad.toml"
    source.write_text(text, encoding="utf-8")
    cad = load_cad(source, SHAFT_PARAMETERS, "turned_shaft", "demo-turned-shaft")
    template = (
        '<svg xmlns="http://www.w3.org/2000/svg" data-cad-template="turned-shaft"'
        f' data-hold="vise" data-work="flat"{attrs}/>'
    ).encode()
    svg = render_cad_svg(template, cad, SHAFT_PARAMETERS)
    x = _z0_anchor(svg)
    root = ElementTree.fromstring(svg)
    flats = [
        (float(rect.get("x")), float(rect.get("x")) + float(rect.get("width")))
        for group in root.iter(f"{SVG}g")
        if group.get("class") in ("part-removed", "part-kept")
        for rect in group.iter(f"{SVG}rect")
    ]
    assert len(flats) == 2
    assert all(not a - 4 < x < b + 4 for a, b in flats), (x, flats)
