"""Every vise or plate hold's generated picture marks the X, Y and Z zeros
its hold sets, as datum labels."""

import re
import tomllib
from pathlib import Path
from xml.etree import ElementTree

import pytest

from prechips.cad import load_cad
from prechips.cad_diagrams import SVG_NS, render_cad_svg

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _zeros(plan: str, picture: str, part: str | None = None) -> set[str]:
    """The axes the plan's picture labels as datums, for the plan's part or
    the named member."""
    data = tomllib.loads((EXAMPLES / plan).read_text(encoding="utf-8"))
    parameters = dict(data.get("parameters", {}))
    if part is None:
        cad = data["cad"]
    else:
        cad = next(member for member in data["parts"] if member["id"] == part)
        parameters |= cad.get("parameters", {})
    loaded = load_cad(EXAMPLES / cad["file"], parameters, cad["adapter"], cad["part"])
    template = (EXAMPLES / "diagrams" / Path(plan).stem / picture).read_bytes()
    root = ElementTree.fromstring(render_cad_svg(template, loaded, parameters))
    return {
        axis
        for text in root.iter(f"{{{SVG_NS}}}text")
        if text.get("class") == "datum-label"
        for axis in re.findall(r"\b([XYZ])0\b", text.text or "")
    }


@pytest.mark.parametrize(
    "plan, picture, part",
    [
        *(
            ("demo-clamp-pair.toml", name, part)
            for name in (
                "first-end.svg",
                "length.svg",
                "bottom.svg",
                "height.svg",
                "mating.svg",
                "outside.svg",
                "drill.svg",
            )
            for part in ("front", "back")
        ),
        ("demo-clamp-pair.toml", "face-off.svg", "back"),
        ("demo-clamp-pair.toml", "pair.svg", "back"),
        *(
            ("demo-hex-block.toml", name, None)
            for name in (
                "bottom-drill.svg",
                "bottom-tap.svg",
                "cross.svg",
                "top-drill.svg",
                "top-tap.svg",
            )
        ),
        *(
            ("demo-arc-strap.toml", name, None)
            for name in ("rough.svg", "finish.svg", "hub.svg", "outline.svg")
        ),
        ("demo-turned-shaft.toml", "flats.svg", None),
    ],
)
def test_each_hold_marks_every_zero_it_sets(plan, picture, part):
    assert _zeros(plan, picture, part) == {"X", "Y", "Z"}
