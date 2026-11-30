"""Cutting fluids: named per operation from the shop's material table."""

import base64
import json
import re
from pathlib import Path

import pytest

from prechips.cli import main
from prechips.profiles import HOBBY
from prechips.traveler import PlanError, load_plan, render_traveler

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PLUG = EXAMPLES / "demo-turned-plug.toml"

FLUIDS = """
[fluids.demo-cutting-oil]
name = "Demo cutting oil"

[fluids.demo-tap-fluid]
name = "Demo tap & die fluid"

[cutting_fluids.steel]
materials = ["shaft-1018-cold-finished"]
turn = "dry"
drill = "demo-cutting-oil"
tap = "demo-tap-fluid"

[cutting_fluids.brass]
materials = ["hex-block-brass"]
drill = "dry"
"""

INVENTORY = """\
[tools.demo-ar-holder]
status = "on_hand"
[tools.demo-tcmt-21-52]
status = "on_hand"
[tools.shaft-centre]
status = "on_hand"
[tools.shaft-blade]
status = "on_hand"
[tools.bush-drill-25]
status = "on_hand"
[tools.bush-tap-10-24-plug]
status = "on_hand"
[tools.bush-tap-10-24-bottoming]
status = "on_hand"
[gauges.micrometers]
status = "on_hand"
[gauges.calipers]
status = "on_hand"
[fluids.demo-cutting-oil]
status = "on_hand"
[fluids.demo-tap-fluid]
status = "to_order"
"""

# The plug with every way to name a fluid: the facing setting's (inherited by
# its operations), an operation's own, a qualified group, a spanning
# operation's, and tokens in the head note, an instruction and a picture.
EDITS = [
    ("Cutting oil on steel.", "{{fluid.drill}} on steel."),
    (
        'instruction = "Measure the mating',
        'fluid = "turn"\ninstruction = "Measure the mating',
    ),
    (
        'settings = "shaft-centre-drill-1018"\n',
        'settings = "shaft-centre-drill-1018"\nfluid = "brass.drill"\n',
    ),
    (
        'settings = "bush-drill-25-1018"\n',
        'settings = "bush-drill-25-1018"\nfluid = "drill"\n',
    ),
    ("with the plug tap,", "with the plug tap and {{fluid.tap}},"),
    ("diagrams/demo-turned-plug/inspect.svg", "fluid.svg"),
]


def _plug(tmp_path: Path, shop_edit=None, plan_edit=None) -> Path:
    shop = (EXAMPLES / "shop.toml").read_text(encoding="utf-8")
    shop = f'[sheet]\ninventory = "inventory.toml"\n\n{shop}{FLUIDS}'
    shop = shop.replace(
        "[settings.shaft-face-carbide-1018]\n",
        '[settings.shaft-face-carbide-1018]\nfluid = "turn"\n',
    )
    for old, new in [shop_edit] if shop_edit else []:
        assert old in shop
        shop = shop.replace(old, new, 1)
    plan = PLUG.read_text(encoding="utf-8")
    for old, new in [*EDITS, *([plan_edit] if plan_edit else [])]:
        assert old in plan
        plan = plan.replace(old, new, 1)
    plan = plan.replace('file = "cad/', f'file = "{EXAMPLES.as_posix()}/cad/')
    plan = plan.replace('file = "diagrams/', f'file = "{EXAMPLES.as_posix()}/diagrams/')
    (tmp_path / "shop.toml").write_text(shop, encoding="utf-8")
    (tmp_path / "inventory.toml").write_text(INVENTORY, encoding="utf-8")
    (tmp_path / "fluid.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="20">'
        '<text y="15">{{fluid.tap}}</text></svg>',
        encoding="utf-8",
    )
    out = tmp_path / PLUG.name
    out.write_text(plan, encoding="utf-8")
    return out


def test_fluids_print_in_text_cells_and_pictures(tmp_path):
    loaded = load_plan(_plug(tmp_path))
    assert loaded.data["note"].endswith(" Demo cutting oil on steel.")
    html = render_traveler(loaded)
    cell = '<div class="text setting-value fluid">{}</div>'
    # The facing setting's "turn" is dry; the operation's "drill" is oil.
    assert html.count(cell.format("Dry")) == 5  # four on the setting, the centre
    assert html.count(cell.format("Demo cutting oil")) == 1
    # An operation with no tool and no speed prints it at the cell's top right.
    assert '<div class="text setting-value op-feed">Dry</div>' in html
    assert "with the plug tap and Demo tap &amp; die fluid," in html
    pictures = re.findall(
        r"data:image/svg\+xml;base64,([^\"]+)", render_traveler(loaded, profile=HOBBY)
    )
    drawn = [base64.b64decode(picture).decode() for picture in pictures]
    assert any('<text y="15">Demo tap &amp; die fluid</text>' in svg for svg in drawn)


def test_non_dry_fluids_are_setup_items(tmp_path, capsys):
    plan = _plug(tmp_path)
    notes = load_plan(plan).data["notes"]
    (block,) = [block for block in notes if block["title"] == "This job"]
    assert dict(block["rows"]) == {"To buy": "Setup 2: Demo tap & die fluid."}
    assert main(["availability", str(plan)]) == 0
    items = {item["key"]: item for item in json.loads(capsys.readouterr().out)["items"]}
    assert items["demo-cutting-oil"] == {
        "key": "demo-cutting-oil",
        "kind": "fluid",
        "label": "Demo cutting oil",
        "status": "on_hand",
        "setups": [1, 2],  # the head note's token counts toward Setup 1
    }


def test_a_material_in_two_groups_refuses(tmp_path):
    plan = _plug(
        tmp_path,
        shop_edit=(
            '["hex-block-brass"]',
            '["hex-block-brass", "shaft-1018-cold-finished"]',
        ),
    )
    with pytest.raises(
        PlanError, match=r"'shaft-1018-cold-finished' is also in cutting_fluids\.steel"
    ):
        load_plan(plan)


def test_an_unknown_operation_refuses(tmp_path):
    plan = _plug(tmp_path, plan_edit=('fluid = "drill"', 'fluid = "ream"'))
    with pytest.raises(
        PlanError,
        match=r"operations\[3\]\.fluid: fluid 'ream': cutting_fluids\.steel has no operation 'ream'",
    ):
        load_plan(plan)
