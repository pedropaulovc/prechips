"""Availability: statuses from the shop's inventory, rows derived per setup."""

import json
from pathlib import Path

import pytest

from prechips import availability, checks
from prechips.checks import CheckError
from prechips.cli import main
from prechips.traveler import PlanError, load_plan, render_traveler

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PLUG = EXAMPLES / "demo-turned-plug.toml"
TITLE = 'title = "Bar: spigot end out, turn the head and spigot, part off"\n'

# The plug's tools, all on hand but the AR's insert (to buy) and the
# bottoming tap (bought, not received); the micrometers and calipers are owned.
INVENTORY = """\
[tools.demo-ar-holder]
status = "on_hand"
[tools.demo-tcmt-21-52]
status = "to_order"
[tools.shaft-centre]
status = "on_hand"
[tools.shaft-blade]
status = "on_hand"
[tools.bush-drill-25]
status = "on_hand"
[tools.bush-tap-10-24-plug]
status = "on_hand"
[tools.bush-tap-10-24-bottoming]
status = "not_received"
[gauges.micrometers]
status = "on_hand"
[gauges.calipers]
status = "on_hand"
"""


def _plug(tmp_path: Path, inventory=INVENTORY, shop_edit=None, plan_edit=None) -> Path:
    """The turned-plug demo, its shop naming ``inventory/`` beside it."""
    shop = (EXAMPLES / "shop.toml").read_text(encoding="utf-8")
    shop = f'[sheet]\ninventory = "inventory"\n\n{shop}'
    for old, new in [shop_edit] if shop_edit else []:
        assert old in shop
        shop = shop.replace(old, new, 1)
    plan = PLUG.read_text(encoding="utf-8")
    for old, new in [plan_edit] if plan_edit else []:
        assert old in plan
        plan = plan.replace(old, new, 1)
    plan = plan.replace('file = "cad/', f'file = "{EXAMPLES.as_posix()}/cad/')
    plan = plan.replace('file = "diagrams/', f'file = "{EXAMPLES.as_posix()}/diagrams/')
    (tmp_path / "shop.toml").write_text(shop, encoding="utf-8")
    folder = tmp_path / "inventory"
    folder.mkdir()
    (folder / "tools.toml").write_text(inventory, encoding="utf-8")
    out = tmp_path / PLUG.name
    out.write_text(plan, encoding="utf-8")
    return out


def _rows(plan_path: Path) -> dict[str, str]:
    notes = load_plan(plan_path).data["notes"]
    (block,) = [block for block in notes if block["title"] == "This job"]
    return dict(block["rows"])


def test_the_rows_name_each_missing_item_under_the_setups_using_it(tmp_path):
    # The AR cuts in both setups; the owned holder prints no row.
    assert _rows(_plug(tmp_path)) == {
        "To buy": "Setups 1 and 2: AR's insert (TCMT110208).",
        "Bought, not received": "Setup 2: 10-24 bottoming tap.",
    }


def test_the_tools_list_marks_from_the_inventory(tmp_path):
    html = render_traveler(load_plan(_plug(tmp_path)))
    assert (
        "AR carbide turning/facing tool: RH · AR · TCMT110208, uncoated (TCMT-21.52)"
        " <strong>(to order)</strong>"
    ) in html
    assert "(not received)</strong>" in html


def test_nothing_missing_prints_no_rows(tmp_path):
    owned = INVENTORY.replace('"to_order"', '"on_hand"').replace(
        '"not_received"', '"on_hand"'
    )
    notes = load_plan(_plug(tmp_path, inventory=owned)).data.get("notes", [])
    assert not any(block["title"] == "This job" for block in notes)


def test_stock_waits_in_the_first_setup(tmp_path):
    plan = _plug(
        tmp_path,
        inventory=INVENTORY + '[stock.plug-bar]\nstatus = "to_order"\n',
        shop_edit=(
            "[tools.shaft-ar]",
            '[stock.plug-bar]\ndescription = "Brass bar, 5/8 in"\n\n[tools.shaft-ar]',
        ),
        plan_edit=(
            'shop = "shop.toml"\n',
            'shop = "shop.toml"\nstock_refs = ["plug-bar"]\n',
        ),
    )
    assert _rows(plan)["To buy"].startswith("Setup 1: Brass bar, 5/8 in; ")
    assert "(to order: Brass bar, 5/8 in)" in render_traveler(load_plan(plan))


def test_uses_puts_a_tool_in_a_setup_its_operations_do_not_name(tmp_path):
    plan = _plug(
        tmp_path,
        plan_edit=(
            TITLE,
            f'{TITLE}uses = ["tap-bottoming"]\n',
        ),
    )
    assert _rows(plan)["Bought, not received"].startswith("Setups 1 and 2: ")


@pytest.mark.parametrize(
    ("uses", "message"),
    [('["nope"]', "unknown tool 'nope'"), ('"ar"', "expected an array of tool ids")],
)
def test_bad_uses_refuse(tmp_path, uses, message):
    plan = _plug(
        tmp_path,
        plan_edit=(
            TITLE,
            f"{TITLE}uses = {uses}\n",
        ),
    )
    with pytest.raises(PlanError, match=message):
        load_plan(plan)


def test_a_status_outside_the_inventory_refuses(tmp_path):
    with pytest.raises(PlanError, match=r"shop\.tools\.demo-ar-holder\.status"):
        load_plan(
            _plug(
                tmp_path,
                shop_edit=('name = "AR"\n', 'name = "AR"\nstatus = "on_hand"\n'),
            )
        )
    other = tmp_path / "other"
    other.mkdir()
    plan = _plug(
        other,
        plan_edit=(
            'ref = "shaft-blade"\n',
            'ref = "shaft-blade"\nstatus = "on_hand"\n',
        ),
    )
    with pytest.raises(PlanError, match=r"tools\[3\]\.status: the shop's inventory"):
        load_plan(plan)


def test_an_authored_availability_row_refuses(tmp_path):
    plan = _plug(
        tmp_path,
        plan_edit=(
            "[[tools]]\n",
            '[[notes]]\ntitle = "This job"\nrows = [["To buy", "the insert"]]\n\n[[tools]]\n',
        ),
    )
    with pytest.raises(PlanError, match="'To buy' is derived from the inventory"):
        load_plan(plan)


def test_a_key_twice_in_the_inventory_refuses(tmp_path):
    plan = _plug(tmp_path)
    (tmp_path / "inventory" / "more.toml").write_text(
        '[tools.shaft-blade]\nstatus = "on_hand"\n', encoding="utf-8"
    )
    with pytest.raises(PlanError, match="in both more.toml and tools.toml"):
        load_plan(plan)
    other = tmp_path / "two-sections"
    other.mkdir()
    plan = _plug(
        other, inventory=INVENTORY + '[holders.shaft-blade]\nstatus = "on_hand"\n'
    )
    with pytest.raises(PlanError, match="'shaft-blade' is in both tools and holders"):
        load_plan(plan)


def test_the_check_refuses_an_unrecorded_item_and_an_unused_tool(tmp_path):
    plan = _plug(
        tmp_path,
        inventory=INVENTORY.replace('[tools.shaft-centre]\nstatus = "on_hand"\n', ""),
    )
    with pytest.raises(CheckError, match="'shaft-centre' .Setup 2. has no status"):
        checks.run("availability", load_plan(plan))
    other = tmp_path / "unused"
    other.mkdir()
    plan = _plug(
        other,
        plan_edit=(
            "[[setups]]\n",
            '[[tools]]\nid = "spare"\nref = "shaft-hss"\n\n[[setups]]\n',
        ),
        inventory=INVENTORY + '[tools.shaft-hss]\nstatus = "on_hand"\n',
    )
    with pytest.raises(CheckError, match="tool 'spare' is used by no setup"):
        checks.run("availability", load_plan(plan))


def test_the_check_passes_a_fully_recorded_plan(tmp_path):
    checks.run("availability", load_plan(_plug(tmp_path)))


def test_without_an_inventory_nothing_is_derived():
    plan = load_plan(PLUG)
    assert "availability" not in plan.data
    checks.run("availability", plan)


@pytest.mark.parametrize(
    ("numbers", "phrase"),
    [
        ({3}, "Setup 3"),
        ({2, 3}, "Setups 2 and 3"),
        ({2, 3, 4, 5}, "Setups 2–5"),
        ({2, 3, 6, 7}, "Setups 2, 3, 6 and 7"),
        ({1, 3, 4, 5, 8}, "Setups 1, 3–5 and 8"),
    ],
)
def test_setups_phrase(numbers, phrase):
    assert availability.setups_phrase(numbers) == phrase


def test_the_cli_prints_each_item(tmp_path, capsys):
    assert main(["availability", str(_plug(tmp_path))]) == 0
    listed = {
        item["key"]: item for item in json.loads(capsys.readouterr().out)["items"]
    }
    assert listed["demo-tcmt-21-52"]["status"] == "to_order"
    assert listed["demo-tcmt-21-52"]["setups"] == [1, 2]
    assert listed["micrometers"]["kind"] == "gauge"


def test_a_stock_key_and_a_tool_key_alike_stay_apart(tmp_path):
    # [stock.K] and [tools.K] are separate inventory sections: both items stay.
    plan = _plug(
        tmp_path,
        inventory=INVENTORY + '[stock.shaft-blade]\nstatus = "to_order"\n',
        shop_edit=(
            "[tools.shaft-ar]",
            '[stock.shaft-blade]\ndescription = "Brass bar"\n\n[tools.shaft-ar]',
        ),
        plan_edit=(
            'shop = "shop.toml"\n',
            'shop = "shop.toml"\nstock_refs = ["shaft-blade"]\n',
        ),
    )
    derived = load_plan(plan).data["availability"]
    kinds = {(item.kind, item.key): item.status for item in derived["items"]}
    assert kinds[("stock", "shaft-blade")] == "to_order"
    assert kinds[("tool", "shaft-blade")] == "on_hand"


def test_a_record_that_is_not_a_table_refuses(tmp_path):
    plan = _plug(tmp_path, inventory=INVENTORY + '[gauges]\nradius = "on_hand"\n')
    plan.write_text(
        plan.read_text(encoding="utf-8").replace(
            'gauge = "calipers"', 'gauge = "radius"', 1
        ),
        encoding="utf-8",
    )
    with pytest.raises(PlanError, match=r"gauges\.radius: expected a table"):
        load_plan(plan)


def test_two_tools_sharing_a_holder_name_it_plainly(tmp_path):
    plan = _plug(
        tmp_path,
        inventory=INVENTORY.replace(
            '[tools.demo-ar-holder]\nstatus = "on_hand"',
            '[tools.demo-ar-holder]\nstatus = "to_order"',
        ),
        plan_edit=(
            '[[tools]]\nid = "centre"\n',
            (
                '[[tools]]\nid = "ar-2"\nname = "AR again"\nref = "shaft-ar"\n\n'
                '[[tools]]\nid = "centre"\n'
            ),
        ),
    )
    text = plan.read_text(encoding="utf-8")
    plan.write_text(text.replace('tool = "ar"', 'tool = "ar-2"', 1), encoding="utf-8")
    to_buy = _rows(plan)["To buy"]
    assert to_buy.startswith("Setups 1 and 2: ") and "'s holder" not in to_buy, to_buy


def test_the_output_may_not_join_the_inventory(tmp_path):
    plan = _plug(tmp_path)
    out = tmp_path / "inventory" / "sheet.toml"
    assert main(["traveler", str(plan), "--out", str(out)]) == 2
    assert not out.exists()


def test_a_this_job_block_of_items_refuses(tmp_path):
    plan = _plug(
        tmp_path,
        plan_edit=(
            "[[tools]]\n",
            '[[notes]]\ntitle = "This job"\nitems = ["One plug."]\n\n[[tools]]\n',
        ),
    )
    with pytest.raises(PlanError, match='"This job" block takes the derived'):
        load_plan(plan)


def test_an_empty_sheet_table_refuses(tmp_path):
    plan = _plug(tmp_path, shop_edit=('inventory = "inventory"\n', ""))
    with pytest.raises(PlanError, match="shop.sheet: expected project, inventory"):
        load_plan(plan)


def test_a_gauge_stays_a_gauge_whichever_field_names_it_first(tmp_path):
    plan = _plug(
        tmp_path,
        inventory=INVENTORY + '[tools.shaft-micrometers]\nstatus = "on_hand"\n',
        plan_edit=(TITLE, f'{TITLE}uses = ["mics"]\n'),
    )
    text = plan.read_text(encoding="utf-8").replace(
        "[[setups]]\n", '[[tools]]\nid = "mics"\nref = "micrometers"\n\n[[setups]]\n', 1
    )
    plan.write_text(text, encoding="utf-8")
    shop = tmp_path / "shop.toml"
    shop.write_text(
        shop.read_text(encoding="utf-8")
        + '\n[tools.micrometers]\ndescription = "Micrometers"\n',
        encoding="utf-8",
    )
    kinds = {
        item.key: item.kind for item in load_plan(plan).data["availability"]["items"]
    }
    assert kinds["micrometers"] == "gauge"


# A measured setting: the inventory's measured_cuts names it, the shop's sheet
# explains the mark.
MEASURED = '[measured_cuts.shaft-face-carbide-1018]\nnote = "any fields"\n'
NOTE = 'unproven_note = "Feeds and speeds without ✓ are starting values."\n'
SHEET = ('inventory = "inventory"\n', f'inventory = "inventory"\n{NOTE}')


def test_a_measured_setting_marks_its_cells_and_the_sheet_footnotes_the_rest(
    tmp_path,
):
    plan = _plug(tmp_path, inventory=INVENTORY + MEASURED, shop_edit=SHEET)
    html = render_traveler(load_plan(plan))
    # Four operations take the measured face setting; parting, centre drill
    # and drill do not, so the sheet carries the footnote once.
    assert html.count('class="proven"') == 4
    assert html.count('<p class="text unproven">') == 1
    assert "Feeds and speeds without ✓ are starting values." in html


ALL = 'all_unproven_note = "Feeds and speeds are starting values."\n'


def test_a_sheet_with_no_proven_cell_prints_the_all_unproven_note(tmp_path):
    sheet = (SHEET[0], SHEET[1] + ALL)
    # No measured cut: no ✓ prints, so the note does not explain one.
    html = render_traveler(load_plan(_plug(tmp_path, shop_edit=sheet)))
    assert 'class="proven"' not in html and "✓" not in html
    assert html.count('<p class="text unproven">') == 1
    assert "Feeds and speeds are starting values." in html
    # A proven cell prints: the note that explains the mark.
    (tmp_path / "marked").mkdir()
    plan = _plug(tmp_path / "marked", inventory=INVENTORY + MEASURED, shop_edit=sheet)
    html = render_traveler(load_plan(plan))
    assert html.count('class="proven"') == 4
    assert "Feeds and speeds without ✓ are starting values." in html
    assert "Feeds and speeds are starting values." not in html


def test_an_empty_all_unproven_note_prints_nothing_without_a_proven_cell(tmp_path):
    sheet = (SHEET[0], SHEET[1] + 'all_unproven_note = ""\n')
    html = render_traveler(load_plan(_plug(tmp_path, shop_edit=sheet)))
    assert "✓" not in html and 'class="text unproven"' not in html
    # A proven cell still prints the note that explains it.
    (tmp_path / "marked").mkdir()
    plan = _plug(tmp_path / "marked", inventory=INVENTORY + MEASURED, shop_edit=sheet)
    html = render_traveler(load_plan(plan))
    assert html.count('<p class="text unproven">') == 1
    assert "Feeds and speeds without ✓ are starting values." in html
    # Whitespace is not empty: refused as before.
    (tmp_path / "blank").mkdir()
    blank = (SHEET[0], SHEET[1] + 'all_unproven_note = " "\n')
    with pytest.raises(PlanError, match="all_unproven_note: expected a nonempty"):
        load_plan(_plug(tmp_path / "blank", shop_edit=blank))


@pytest.mark.parametrize(
    ("sheet", "message"),
    [
        (
            ('inventory = "inventory"\n', f'inventory = "inventory"\n{ALL}'),
            "needs unproven_note",
        ),
        (
            (
                SHEET[0],
                SHEET[1] + 'all_unproven_note = "Without ✓: starting values."\n',
            ),
            "does not mention the mark",
        ),
    ],
)
def test_the_all_unproven_note_needs_the_note_and_no_mark(tmp_path, sheet, message):
    with pytest.raises(PlanError, match=message):
        load_plan(_plug(tmp_path, shop_edit=sheet))


def test_an_authored_speed_is_not_the_measured_one(tmp_path):
    plan = _plug(
        tmp_path,
        inventory=INVENTORY + MEASURED,
        shop_edit=SHEET,
        plan_edit=(
            'settings = "shaft-face-carbide-1018"\n',
            'settings = "shaft-face-carbide-1018"\nrpm = 600\n',
        ),
    )
    html = render_traveler(load_plan(plan))
    assert html.count('class="proven"') == 3


def test_without_measured_cuts_nothing_is_marked(tmp_path):
    html = render_traveler(load_plan(_plug(tmp_path)))
    assert 'class="proven"' not in html and "unproven" not in html


def test_measured_cuts_need_a_setting_and_the_note_its_mark(tmp_path):
    other = '[measured_cuts.no-such-setting]\nnote = "x"\n'
    plan = _plug(tmp_path, inventory=INVENTORY + other, shop_edit=SHEET)
    with pytest.raises(PlanError, match="measured_cuts.no-such-setting: names no"):
        load_plan(plan)
    (tmp_path / "bare").mkdir()
    no_mark = (
        'inventory = "inventory"\n',
        'inventory = "inventory"\nunproven_note = "x"\n',
    )
    plan = _plug(tmp_path / "bare", inventory=INVENTORY + MEASURED, shop_edit=no_mark)
    with pytest.raises(PlanError, match="unproven_note: explains the ✓ mark"):
        load_plan(plan)


def test_without_the_note_measured_cuts_mark_nothing(tmp_path):
    # The note opts in: a shop whose inventory records measured cuts but
    # prints no footnote keeps its sheets as they were.
    html = render_traveler(load_plan(_plug(tmp_path, inventory=INVENTORY + MEASURED)))
    assert 'class="proven"' not in html and "unproven" not in html


@pytest.mark.parametrize(
    ("inventory", "message"),
    [
        ("[measured_cuts]\nshaft-face-carbide-1018 = false\n", "expected a table"),
        ('[measured_cuts.shaft-ar]\nnote = "x"\n', "names no shop setting"),
    ],
)
def test_a_measured_cut_is_a_table_naming_a_setting(tmp_path, inventory, message):
    plan = _plug(tmp_path, inventory=INVENTORY + inventory, shop_edit=SHEET)
    with pytest.raises(PlanError, match=message):
        load_plan(plan)


def test_a_measured_cut_is_never_an_item_status():
    # A measured_cuts record keyed like a tool and carrying a status: the
    # tool's status still comes from its own record, and no key clash.
    inventory = {
        "tools": {"k": {"status": "on_hand"}},
        "measured_cuts": {"k": {"status": "x"}},
    }
    assert availability.status(inventory, "k") == "on_hand"


BOND_SHOP = """\
[bonds.blue-tape-ca]
name = "Blue painter's tape + CA"
shear_mpa = 0.6
tensile_mpa = 0.6
accepted_by = "the shop"
thickness_mm = 0.28

[tools.em]
description = "1/8 in carbide end mill"
"""

BOND_PLAN = """\
title = "Bonded part"
part = "DEMO"
revision = "v1"
material = "1018 steel"
stock = "Flat blank"
shop = "shop.toml"

[[tools]]
id = "em"
ref = "em"

[[setups]]
machine_kind = "other"
title = "Outline"
machine = "PM-30MV"
beam = { axis = "x", hold = "plate", extent_mm = [0, 100], seat = "plate", seat_mm = [0, 100], bond = { ref = "blue-tape-ca", pieces = [{ name = "part", kind = "part", area_mm2 = 2000.0, width_mm = 20.0 }] } }

[[setups.operations]]
tool = "em"
instruction = "Cut outline."
"""


def _bond_case(
    tmp_path: Path,
    *,
    shop_text: str = BOND_SHOP,
    plan_text: str = BOND_PLAN,
    inventory_text: str | None = None,
) -> Path:
    if inventory_text is not None:
        shop_text = '[sheet]\ninventory = "inventory.toml"\n\n' + shop_text
        (tmp_path / "inventory.toml").write_text(inventory_text, encoding="utf-8")
    (tmp_path / "shop.toml").write_text(shop_text, encoding="utf-8")
    plan = tmp_path / "plan.toml"
    plan.write_text(plan_text, encoding="utf-8")
    return plan


def test_availability_verifies_shop_bond_refs_without_inventory(tmp_path):
    # Valid shop bond passes availability even when the shop declares no inventory.
    checks.run("availability", load_plan(_bond_case(tmp_path)))

    # Missing shop bond ref refuses in availability even if milling_deflection is off.
    missing_dir = tmp_path / "missing"
    missing_dir.mkdir()
    missing = _bond_case(
        missing_dir,
        plan_text=BOND_PLAN.replace('ref = "blue-tape-ca"', 'ref = "unknown-bond"'),
    )
    with pytest.raises(
        CheckError,
        match=r"setup 1 \(Outline\)\.beam\.bond\.ref: unknown shop bonds reference 'unknown-bond'",
    ):
        checks.run("availability", load_plan(missing))

    # Operation-level missing bond ref is caught too.
    op_dir = tmp_path / "op-missing"
    op_dir.mkdir()
    op_plan = BOND_PLAN.replace(
        'instruction = "Cut outline."',
        'instruction = "Cut outline."\n'
        'beam = { axis = "x", hold = "plate", extent_mm = [0, 100], seat = "plate", '
        'seat_mm = [0, 100], bond = { ref = "op-missing", pieces = [{ name = "p", '
        'kind = "part", area_mm2 = 1000.0, width_mm = 20.0 }] } }',
    )
    with pytest.raises(
        CheckError,
        match=r"Op 10\.beam\.bond\.ref: unknown shop bonds reference 'op-missing'",
    ):
        checks.run("availability", load_plan(_bond_case(op_dir, plan_text=op_plan)))

    # Invalid shop bond record refuses when referenced.
    bad_dir = tmp_path / "bad-bond"
    bad_dir.mkdir()
    bad_shop = BOND_SHOP.replace("shear_mpa = 0.6\n", "shear_mpa = -1\n")
    with pytest.raises(
        CheckError, match=r"shop\.bonds\.blue-tape-ca\.shear_mpa: expected a positive"
    ):
        checks.run("availability", load_plan(_bond_case(bad_dir, shop_text=bad_shop)))

    # Inline bond (no ref) needs no shop.bonds entry.
    inline_dir = tmp_path / "inline"
    inline_dir.mkdir()
    inline_plan = BOND_PLAN.replace(
        'ref = "blue-tape-ca"',
        'shear_mpa = 0.6, tensile_mpa = 0.6, accepted_by = "the shop"',
    )
    checks.run(
        "availability",
        load_plan(
            _bond_case(
                inline_dir,
                shop_text='[tools.em]\ndescription = "1/8 in carbide end mill"\n',
                plan_text=inline_plan,
            )
        ),
    )


def test_availability_tracks_shop_bonds_in_inventory_and_cli(tmp_path, capsys):
    inv_on_hand = '[tools.em]\nstatus = "on_hand"\n[consumables.blue-tape-ca]\nstatus = "on_hand"\n'
    plan = _bond_case(tmp_path, inventory_text=inv_on_hand)
    loaded = load_plan(plan)
    checks.run("availability", loaded)
    assert not any(
        block["title"] == "This job" for block in loaded.data.get("notes", [])
    )
    assert main(["availability", str(plan)]) == 0
    items = {item["key"]: item for item in json.loads(capsys.readouterr().out)["items"]}
    assert items["blue-tape-ca"] == {
        "key": "blue-tape-ca",
        "kind": "bond",
        "label": "Blue painter's tape + CA",
        "status": "on_hand",
        "setups": [1],
    }

    # A bond to order prints in "This job" under its shop name (or description fallback).
    buy_dir = tmp_path / "buy"
    buy_dir.mkdir()
    inv_to_order = (
        '[tools.em]\nstatus = "on_hand"\n[bonds.blue-tape-ca]\nstatus = "to_order"\n'
    )
    buy_plan = _bond_case(
        buy_dir,
        shop_text=BOND_SHOP.replace(
            'name = "Blue painter\'s tape + CA"\n',
            'description = "Painter\'s tape + CA stack"\n',
        ),
        inventory_text=inv_to_order,
    )
    assert _rows(buy_plan) == {"To buy": "Setup 1: Painter's tape + CA stack."}
    checks.run("availability", load_plan(buy_plan))

    # A bond not on hand with neither name nor description refuses so the sheet can name it.
    unnamed_dir = tmp_path / "unnamed"
    unnamed_dir.mkdir()
    unnamed = _bond_case(
        unnamed_dir,
        shop_text=BOND_SHOP.replace('name = "Blue painter\'s tape + CA"\n', ""),
        inventory_text=inv_to_order,
    )
    with pytest.raises(
        CheckError,
        match=r"bond 'blue-tape-ca' \(Setup 1\) is to order: set name or description on shop\.bonds\.blue-tape-ca",
    ):
        checks.run("availability", load_plan(unnamed))

    # A bond missing from the inventory refuses.
    unrec_dir = tmp_path / "unrecorded"
    unrec_dir.mkdir()
    unrec = _bond_case(unrec_dir, inventory_text='[tools.em]\nstatus = "on_hand"\n')
    with pytest.raises(
        CheckError,
        match=r"bond 'blue-tape-ca' \(Setup 1\) has no status in the inventory",
    ):
        checks.run("availability", load_plan(unrec))

    # A bond key present in the inventory but missing from shop.bonds still refuses.
    ghost_dir = tmp_path / "ghost"
    ghost_dir.mkdir()
    ghost = _bond_case(
        ghost_dir,
        shop_text='[tools.em]\ndescription = "1/8 in carbide end mill"\n',
        inventory_text=inv_on_hand,
    )
    with pytest.raises(
        CheckError, match=r"unknown shop bonds reference 'blue-tape-ca'"
    ):
        checks.run("availability", load_plan(ghost))

    # A status on shop.bonds.<key> refuses when an inventory owns every status.
    dup_status_dir = tmp_path / "dup-status"
    dup_status_dir.mkdir()
    dup_status = _bond_case(
        dup_status_dir,
        shop_text=BOND_SHOP.replace(
            "thickness_mm = 0.28\n", 'thickness_mm = 0.28\nstatus = "on_hand"\n'
        ),
        inventory_text=inv_on_hand,
    )
    with pytest.raises(PlanError, match=r"shop\.bonds\.blue-tape-ca\.status"):
        load_plan(dup_status)

    # Key collision between a bond and a gauge refuses cleanly.
    clash_dir = tmp_path / "clash"
    clash_dir.mkdir()
    clash_plan = _bond_case(
        clash_dir,
        plan_text=BOND_PLAN
        + 'gauge_checks = [{ gauge = "blue-tape-ca", band_mm = [0.2, 0.4] }]\n',
        inventory_text=inv_on_hand,
    )
    with pytest.raises(
        PlanError, match=r"'blue-tape-ca' is the key of both a gauge and a bond"
    ):
        load_plan(clash_plan)

    # A bond explicitly listed in [[tools]] (by_ref) uses the tool's label and
    # counts that tool as used.
    by_ref_dir = tmp_path / "by-ref"
    by_ref_dir.mkdir()
    by_ref_plan = _bond_case(
        by_ref_dir,
        shop_text=BOND_SHOP
        + '\n[tools.blue-tape-ca]\ndescription = "Blue painter\'s tape kit"\n',
        plan_text=BOND_PLAN.replace(
            "[[setups]]\n",
            '[[tools]]\nid = "tape"\nname = "Tape kit"\nref = "blue-tape-ca"\n\n[[setups]]\n',
        ),
        inventory_text=inv_to_order,
    )
    assert _rows(by_ref_plan) == {"To buy": "Setup 1: Tape kit."}
    checks.run("availability", load_plan(by_ref_plan))


@pytest.mark.parametrize("bond_first", [False, True])
def test_availability_refuses_bond_colliding_with_indexable_holder_or_insert(
    tmp_path, bond_first
):
    shop_text = (
        BOND_SHOP + "\n[tools.lathe-turn]\n"
        'description = "Indexable turning tool"\n'
        'holder = "shared-holder"\n'
        'insert = "shared-insert"\n'
        "[tools.shared-holder]\n"
        'description = "RH holder"\n'
        'hand = "right"\n'
        'inserts = ["TCMT1102"]\n'
        "[tools.shared-insert]\n"
        'description = "Carbide insert"\n'
        'iso = "TCMT110208"\n'
        'coating = "uncoated"\n'
        'materials = ["steel_1018"]\n'
        "[bonds.shared-holder]\n"
        'name = "Bond colliding with holder"\n'
        "shear_mpa = 0.6\n"
        "tensile_mpa = 0.6\n"
        'accepted_by = "the shop"\n'
        "[bonds.shared-insert]\n"
        'name = "Bond colliding with insert"\n'
        "shear_mpa = 0.6\n"
        "tensile_mpa = 0.6\n"
        'accepted_by = "the shop"\n'
    )
    inventory_text = (
        '[tools.em]\nstatus = "on_hand"\n'
        '[tools.shared-holder]\nstatus = "on_hand"\n'
        '[tools.shared-insert]\nstatus = "on_hand"\n'
    )
    bond_key = "shared-insert" if bond_first else "shared-holder"
    expected_role = "insert" if bond_first else "holder"
    bond_setup = (
        "[[setups]]\n"
        'machine_kind = "other"\n'
        'title = "Outline"\n'
        'machine = "Mill"\n'
        f'beam = {{ axis = "x", hold = "plate", extent_mm = [0, 100], seat = "plate", '
        f'seat_mm = [0, 100], bond = {{ ref = "{bond_key}", pieces = [{{ name = "p", '
        'kind = "part", area_mm2 = 2000.0, width_mm = 20.0 }] } }\n'
        "[[setups.operations]]\n"
        'tool = "em"\n'
        'instruction = "Cut."\n'
    )
    turn_setup = (
        "[[setups]]\n"
        'machine_kind = "lathe"\n'
        'title = "Turn"\n'
        'machine = "Lathe"\n'
        "[[setups.operations]]\n"
        'tool = "turn"\n'
        'instruction = "Face."\n'
    )
    setups = (
        f"{bond_setup}\n{turn_setup}" if bond_first else f"{turn_setup}\n{bond_setup}"
    )
    plan_text = (
        'title = "Collision"\npart = "DEMO"\nrevision = "v1"\n'
        'material = "1018"\nstock = "Bar"\nshop = "shop.toml"\n'
        '[[tools]]\nid = "em"\nref = "em"\n'
        '[[tools]]\nid = "turn"\nref = "lathe-turn"\n' + setups
    )
    plan = _bond_case(
        tmp_path,
        shop_text=shop_text,
        plan_text=plan_text,
        inventory_text=inventory_text,
    )
    with pytest.raises(
        PlanError,
        match=rf"'{bond_key}' is the key of both a turning {expected_role} and a bond",
    ):
        load_plan(plan)
