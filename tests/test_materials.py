"""Material fields per setup and operation: an operation's replaces its
setup's, which replaces the plan's, for every reader."""

import base64
import re
from pathlib import Path

import pytest

from prechips import checks
from prechips.checks import CheckError
from prechips.profiles import HOBBY
from prechips.traveler import PlanError, load_plan, render_traveler
from prechips.turning import TurningError, check_turning_deflection, load_config

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PLUG = EXAMPLES / "demo-turned-plug.toml"
HEX = EXAMPLES / "demo-hex-block.toml"
CONFIG = load_config(None)
STEEL = "shaft-1018-cold-finished"
BRASS = "hex-block-brass"

# Each material its own fluid, and brass settings for the plug's Setup 2
# tools (the steel rows' numbers).
SHOP = """
[fluids.steel-oil]
name = "Steel oil"

[fluids.brass-oil]
name = "Brass oil"

[cutting_fluids.steel]
materials = ["shaft-1018-cold-finished"]
drill = "steel-oil"
turn = "dry"

[cutting_fluids.brass]
materials = ["hex-block-brass"]
drill = "brass-oil"
turn = "brass-oil"

[settings.face-brass]
tool = "shaft-ar"
material = "hex-block-brass"
sfm = 300
feed_mm_rev = 0.08
fluid = "turn"

[settings.centre-brass]
tool = "shaft-centre"
material = "hex-block-brass"
sfm = 110
feed = "Hand quill, 0.038 mm/rev"

[settings.drill-brass]
tool = "bush-drill-25"
material = "hex-block-brass"
sfm = 80
feed = "Hand quill, pecking"
"""

SETUP_2 = 'datum = "Z0 the head end, faced in this setup."\n'
FACE_2 = (
    '{{cad.length_max_in:.3dot}}."\nsettings = "shaft-face-carbide-1018"\n',
    '{{cad.length_max_in:.3dot}}."\nsettings = "face-brass"\n',
)
CENTRE_2 = ('settings = "shaft-centre-drill-1018"', 'settings = "centre-brass"')
DRILL_2 = (
    'settings = "bush-drill-25-1018"',
    'settings = "drill-brass"\nfluid = "drill"',
)
# Setup 2 in brass, printed and keyed, its three settings brass rows, and a
# fluid token in its holding and the plan's note.
BRASS_2 = [
    (
        SETUP_2,
        f'{SETUP_2}material_key = "{BRASS}"\nmaterial = "Brass, the head end"\n',
    ),
    FACE_2,
    CENTRE_2,
    DRILL_2,
    (
        "the shoulder against the jaws.",
        "the shoulder against the jaws; {{fluid.drill}}.",
    ),
    ("Cutting oil on steel.", "{{fluid.drill}} on steel."),
]


# Every item the plug uses, on hand (fluids added per test).
INVENTORY = "".join(
    f'[{section}.{key}]\nstatus = "on_hand"\n'
    for section, keys in (
        (
            "tools",
            (
                "demo-ar-holder",
                "demo-tcmt-21-52",
                "shaft-centre",
                "shaft-blade",
                "bush-drill-25",
                "bush-tap-10-24-plug",
                "bush-tap-10-24-bottoming",
            ),
        ),
        ("gauges", ("micrometers", "calipers")),
    )
    for key in keys
)


def _plug(tmp_path: Path, *edits, inventory: str | None = None) -> Path:
    shop = (EXAMPLES / "shop.toml").read_text(encoding="utf-8") + SHOP
    if inventory is not None:
        shop = f'[sheet]\ninventory = "inventory.toml"\n\n{shop}'
        (tmp_path / "inventory.toml").write_text(inventory, encoding="utf-8")
    plan = PLUG.read_text(encoding="utf-8")
    for old, new in edits:
        assert plan.count(old) == 1, old
        plan = plan.replace(old, new)
    plan = plan.replace('file = "cad/', f'file = "{EXAMPLES.as_posix()}/cad/')
    plan = plan.replace('file = "diagrams/', f'file = "{EXAMPLES.as_posix()}/diagrams/')
    (tmp_path / "shop.toml").write_text(shop, encoding="utf-8")
    (tmp_path / "fluid.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="20">'
        '<text y="15">{{fluid.drill}}</text></svg>',
        encoding="utf-8",
    )
    out = tmp_path / PLUG.name
    out.write_text(plan, encoding="utf-8")
    return out


def test_a_setup_material_key_replaces_the_plan_s_for_settings_and_fluids(tmp_path):
    loaded = load_plan(_plug(tmp_path, *BRASS_2))
    plan = loaded.data
    face, centre, drill = plan["setups"][1]["operations"][:3]
    # The settings rows' material matched the setup's key; their numbers print.
    assert face["rpm"] and centre["rpm"] and drill["rpm"]
    # The setting's fluid, the operation's own and the setup's text tokens
    # all resolve in brass; the plan's note in steel.
    assert face["fluid"] == "Brass oil"
    assert drill["fluid"] == "Brass oil"
    assert plan["setups"][1]["holding"].endswith("; Brass oil.")
    assert plan["note"].endswith(" Steel oil on steel.")
    html = render_traveler(loaded)
    # The setup names its material first in its facts, the only such line.
    assert "<dl>\n<dt>Material:</dt><dd>Brass, the head end</dd>\n<dt>Holding:" in html
    assert html.count("<dt>Material:") == 1


def test_an_operation_material_key_replaces_its_setup_s(tmp_path):
    edits = [edit for edit in BRASS_2 if edit is not FACE_2]
    edits.append(
        (
            'instruction = "Face the head end to length',
            (
                f'material_key = "{STEEL}"\n'
                'instruction = "{{fluid.drill}}: face the head end to length'
            ),
        )
    )
    loaded = load_plan(_plug(tmp_path, *edits))
    face, _, drill = loaded.data["setups"][1]["operations"][:3]
    # The steel setting is accepted on the steel operation alone.
    assert face["rpm"] and face["instruction"].startswith("Steel oil: face")
    assert drill["fluid"] == "Brass oil"


def test_the_plan_material_key_applies_where_no_setup_or_operation_sets_one(tmp_path):
    with pytest.raises(
        PlanError,
        match=r"setups\[2\]\.operations\[1\]\.settings: 'face-brass' requires "
        r"material_key 'hex-block-brass'",
    ):
        load_plan(_plug(tmp_path, FACE_2))


def test_a_setting_for_another_material_than_the_resolved_one_refuses(tmp_path):
    edits = [edit for edit in BRASS_2 if edit is not CENTRE_2]
    with pytest.raises(
        PlanError,
        match=r"setups\[2\]\.operations\[2\]\.settings: 'shaft-centre-drill-1018' "
        r"requires material_key 'shaft-1018-cold-finished'",
    ):
        load_plan(_plug(tmp_path, *edits))
    # An operation's own key is held to its setting as well.
    edits = [
        *BRASS_2,
        ('instruction = "Centre-drill', f'material_key = "{STEEL}"\ninstruction = "C'),
    ]
    with pytest.raises(PlanError, match=r"'centre-brass' requires material_key 'hex"):
        load_plan(_plug(tmp_path, *edits))


def test_a_setup_cut_in_another_material_must_print_it(tmp_path):
    edits = [
        (SETUP_2, f'{SETUP_2}material_key = "{BRASS}"\n'),
        *[edit for edit in BRASS_2[1:]],
    ]
    with pytest.raises(
        PlanError,
        match=r"setups\[2\]\.material: expected the material this setup cuts, "
        r"printed with it: setups\[2\]\.material_key 'hex-block-brass' replaces "
        r"'shaft-1018-cold-finished'",
    ):
        load_plan(_plug(tmp_path, *edits))
    # An operation's differing turning_material asks the same of its setup.
    part_off = (
        'instruction = "Part off',
        'turning_material = "brass"\ninstruction = "Part off',
    )
    with pytest.raises(
        PlanError,
        match=r"setups\[1\]\.material: .* setups\[1\]\.operations\[5\]\."
        r"turning_material 'brass' replaces 'steel_1018'",
    ):
        load_plan(_plug(tmp_path, part_off))
    # With no plan value, two values in the plan each need their setup's text.
    with pytest.raises(
        PlanError,
        match=r"setups\[1\]\.material: .* setups\[1\]\.operations\[5\]\."
        r"turning_material 'brass' is one of several the plan cuts, and the "
        r"plan sets none",
    ):
        load_plan(
            _plug(
                tmp_path,
                ('turning_material = "steel_1018"\n', ""),
                part_off,
                (SETUP_2, f'{SETUP_2}turning_material = "steel_1018"\n'),
            )
        )


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (
            (SETUP_2, f'{SETUP_2}material_keys = "{BRASS}"\n'),
            r"setups\[2\]: unknown field\(s\): material_keys",
        ),
        (
            (SETUP_2, f"{SETUP_2}material_key = 3\n"),
            r"setups\[2\]\.material_key: expected a nonempty string",
        ),
        (
            (SETUP_2, f'{SETUP_2}turning_material = ""\n'),
            r"setups\[2\]\.turning_material: expected a nonempty string",
        ),
        (
            (
                'instruction = "Start',
                'material_key = "nope"\nfluid = "drill"\ninstruction = "Start',
            ),
            (
                r"operations\[4\]\.fluid: fluid 'drill': material 'nope' is in no "
                "cutting_fluids group"
            ),
        ),
    ],
)
def test_an_unknown_or_malformed_material_refuses(tmp_path, edit, message):
    edits = [edit]
    if "nope" in edit[1]:
        edits.append((SETUP_2, f'{SETUP_2}material = "Unknown"\n'))
    with pytest.raises(PlanError, match=message):
        load_plan(_plug(tmp_path, *edits))


@pytest.mark.parametrize(
    ("own", "printed"),
    [("", "Brass oil"), (f'material_key = "{STEEL}"\n', "Steel oil")],
)
def test_picture_fluid_tokens_bind_in_their_setup_s_or_operation_s_material(
    tmp_path, own, printed
):
    # The picture is the last operation's: in the setup's brass, or its own.
    edits = [
        *BRASS_2,
        ("diagrams/demo-turned-plug/inspect.svg", "fluid.svg"),
        ('instruction = "Finish with', f'{own}instruction = "Finish with'),
    ]
    html = render_traveler(load_plan(_plug(tmp_path, *edits)), profile=HOBBY)
    pictures = [
        base64.b64decode(data).decode("utf-8")
        for data in re.findall(r"data:image/svg\+xml;base64,([^\"]+)", html)
    ]
    assert [picture for picture in pictures if " oil" in picture] == [
        next(picture for picture in pictures if printed in picture)
    ]


def test_each_fluid_is_an_item_of_the_setups_that_cut_its_material(tmp_path):
    inventory = INVENTORY + (
        '[fluids.steel-oil]\nstatus = "on_hand"\n[fluids.brass-oil]\nstatus = "to_order"\n'
    )
    plan = load_plan(_plug(tmp_path, *BRASS_2, inventory=inventory)).data
    (block,) = [block for block in plan["notes"] if block["title"] == "This job"]
    # The head note's steel oil counts toward Setup 1 and is on hand.
    assert dict(block["rows"]) == {"To buy": "Setup 2: Brass oil."}


def test_turning_checks_read_the_resolved_turning_material():
    loaded = load_plan(PLUG)
    setup = loaded.data["setups"][0]
    turn = setup["operations"][2]
    # The setup's material replaces the plan's: the deflection screen and
    # the insert check both read it.
    setup["turning_material"] = "nope"
    with pytest.raises(TurningError, match=r"Op 30: turning_material 'nope' must"):
        check_turning_deflection(loaded, CONFIG)
    setup["turning_material"] = "aluminum"
    with pytest.raises(CheckError, match=r"Op 20: insert .* not aluminum"):
        checks.run("turning_inserts", loaded, CONFIG)
    # An operation's replaces its setup's.
    turn["turning_material"] = "nope"
    setup["turning_material"] = "steel_1018"
    with pytest.raises(TurningError, match=r"Op 30: turning_material 'nope' must"):
        check_turning_deflection(loaded, CONFIG)
    turn["turning_material"] = "aluminum"
    with pytest.raises(CheckError, match=r"Op 30: insert .* not aluminum"):
        checks.run("turning_inserts", loaded, CONFIG)
    for operation in setup["operations"]:
        operation["turning_material"] = "steel_1018"
    setup["turning_material"] = "nope"
    check_turning_deflection(loaded, CONFIG)
    checks.run("turning_inserts", loaded, CONFIG)


def test_milling_deflection_reads_the_resolved_milling_material():
    loaded = load_plan(HEX)
    plan = loaded.data
    setup = plan["setups"][1]
    first = next(op for op in setup["operations"] if "milling_cuts" in op)
    # The cuts name no material: with none on the plan, setups give it, and
    # an operation's replaces its setup's.
    del plan["milling_material"]
    with pytest.raises(CheckError, match=r"missing material \(or a milling_mat"):
        checks.run("milling_deflection", loaded, CONFIG)
    for each in plan["setups"]:
        each["milling_material"] = "brass"
    checks.run("milling_deflection", loaded, CONFIG)
    del setup["milling_material"]
    for operation in setup["operations"]:
        operation["milling_material"] = "brass"
    checks.run("milling_deflection", loaded, CONFIG)
    del first["milling_material"]
    with pytest.raises(CheckError, match=r"missing material \(or a milling_mat"):
        checks.run("milling_deflection", loaded, CONFIG)
    # Every level's value is a configured material, used or not.
    first["milling_material"] = "brass"
    setup["milling_material"] = "nope"
    with pytest.raises(
        CheckError,
        match=r"setup 2 \(.*\): milling_material 'nope' must select a configured",
    ):
        checks.run("milling_deflection", loaded, CONFIG)
