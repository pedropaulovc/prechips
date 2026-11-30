"""Turning tools: hand, holder and insert on the sheet; turning_inserts refusals."""

from pathlib import Path

import pytest

from prechips import checks
from prechips.checks import CheckError
from prechips.traveler import PlanError, load_plan, render_traveler
from prechips.turning import load_config

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PLUG = EXAMPLES / "demo-turned-plug.toml"
CONFIG = load_config(None)


def _copy(tmp_path: Path, shop_edit=None, plan_edit=None) -> Path:
    """The turned-plug demo with its shop beside it, edited as text."""
    shop = (EXAMPLES / "shop.toml").read_text(encoding="utf-8")
    plan = PLUG.read_text(encoding="utf-8")
    if shop_edit:
        assert shop_edit[0] in shop
        shop = shop.replace(*shop_edit, 1)
    if plan_edit:
        assert plan_edit[0] in plan
        plan = plan.replace(*plan_edit, 1)
    (tmp_path / "shop.toml").write_text(shop, encoding="utf-8")
    plan = plan.replace('file = "cad/', f'file = "{EXAMPLES.as_posix()}/cad/')
    plan = plan.replace('file = "diagrams/', f'file = "{EXAMPLES.as_posix()}/diagrams/')
    out = tmp_path / PLUG.name
    out.write_text(plan, encoding="utf-8")
    return out


def test_the_tool_cell_is_short_and_the_list_names_hand_holder_and_insert():
    html = render_traveler(load_plan(PLUG))
    # One hand on the sheet: the cells need no hand, holder or insert.
    assert '<div class="text tool">turning tool</div>' in html
    assert '<div class="text tool">Blade</div>' in html
    assert "tool-insert" not in html
    # The tooling list says it once: the tool, then hand, holder and insert.
    assert (
        "AR carbide turning/facing tool: RH · AR · TCMT110208, uncoated (TCMT-21.52)"
        in html
    )
    assert " holder " not in html and "for steel" not in html
    checks.run("turning_inserts", load_plan(PLUG), CONFIG)


def test_an_insert_for_another_material_refuses(tmp_path):
    plan = _copy(
        tmp_path,
        shop_edit=(
            'materials = ["steel_1018", "steel_o1", "brass"]',
            'materials = ["aluminum", "brass"]',
        ),
    )
    with pytest.raises(CheckError, match="is for aluminum, brass, not steel_1018"):
        checks.run("turning_inserts", load_plan(plan), CONFIG)


def test_an_insert_the_holder_cannot_clamp_refuses(tmp_path):
    plan = _copy(
        tmp_path, shop_edit=('inserts = ["TCMT1102"]', 'inserts = ["CCMT09T3"]')
    )
    with pytest.raises(CheckError, match="does not fit holder 'demo-ar-holder'"):
        checks.run("turning_inserts", load_plan(plan), CONFIG)


def test_an_unconfigured_insert_material_refuses(tmp_path):
    plan = _copy(tmp_path, shop_edit=('"steel_o1", "brass"]', '"steel_o1", "Brass"]'))
    with pytest.raises(CheckError, match="'Brass' is not a configured material"):
        checks.run("turning_inserts", load_plan(plan), CONFIG)


def test_an_insert_tool_needs_the_turning_material(tmp_path):
    plan = _copy(tmp_path, plan_edit=('turning_material = "steel_1018"\n', ""))
    with pytest.raises(CheckError, match="declares turning_material"):
        checks.run("turning_inserts", load_plan(plan), CONFIG)


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (('insert = "demo-tcmt-21-52"\n', ""), "a holder and its insert go together"),
        (
            (
                'insert = "demo-tcmt-21-52"\n',
                'insert = "demo-tcmt-21-52"\nhand = "left"\n',
            ),
            "an insert tool takes its holder's hand",
        ),
        (('hand = "right"\n', 'hand = "up"\n'), "expected left or neutral or right"),
        (('hand = "right"\n', ""), r"demo-ar-holder\.hand: expected left or neutral"),
        (('inserts = ["TCMT1102"]\n', ""), r"demo-ar-holder\.inserts: expected"),
        (
            ('materials = ["steel_1018", "steel_o1", "brass"]\n', ""),
            r"demo-tcmt-21-52\.materials: expected",
        ),
        (('coating = "uncoated"\n', ""), "coating: expected a nonempty string"),
    ],
)
def test_malformed_turning_records_refuse(tmp_path, edit, message):
    with pytest.raises(PlanError, match=message):
        load_plan(_copy(tmp_path, shop_edit=edit))


def test_a_broken_shared_turning_field_refuses_though_the_plan_overrides_it(tmp_path):
    plan = _copy(
        tmp_path,
        shop_edit=('hand = "neutral"\n', 'hand = "up"\n'),
        plan_edit=('ref = "shaft-blade"\n', 'ref = "shaft-blade"\nhand = "neutral"\n'),
    )
    with pytest.raises(PlanError, match=r"shop\.tools\.shaft-blade\.hand"):
        load_plan(plan)


def test_status_marks_print_in_the_tooling_list_only(tmp_path):
    """An owned holder with an insert to order: the list marks the insert
    alone; the operation cell prints no mark."""
    plan = _copy(
        tmp_path,
        shop_edit=(
            'coating = "uncoated"\n',
            'coating = "uncoated"\nname = "T-52"\nstatus = "to_order"\n',
        ),
    )
    html = render_traveler(load_plan(plan))
    assert (
        "AR carbide turning/facing tool: RH · AR · TCMT110208, uncoated"
        " (T-52, TCMT-21.52) <strong>(to order)</strong>"
    ) in html
    assert "tool <strong>" not in html and "AR <strong>" not in html


def test_a_holder_not_on_hand_is_marked_after_its_own_label(tmp_path):
    plan = _copy(
        tmp_path,
        shop_edit=(
            'inserts = ["TCMT1102"]\n',
            'inserts = ["TCMT1102"]\nstatus = "not_received"\n',
        ),
    )
    html = render_traveler(load_plan(plan))
    assert (
        "AR carbide turning/facing tool: RH · AR <strong>(not received)</strong>"
        " · TCMT110208, uncoated (TCMT-21.52)</td>"
    ) in html


def test_both_hands_on_the_sheet_name_each_turning_tool_s_hand(tmp_path):
    plan = _copy(tmp_path, shop_edit=('hand = "neutral"', 'hand = "left"'))
    html = render_traveler(load_plan(plan))
    assert '<div class="text tool">RH turning tool</div>' in html
    assert '<div class="text tool">Blade · LH</div>' in html


def test_two_derived_labels_alike_keep_the_full_form(tmp_path):
    plan = _copy(tmp_path, plan_edit=('name = "Blade"', 'name = "turning tool"'))
    html = render_traveler(load_plan(plan))
    assert '<div class="text tool-insert">RH · AR · TCMT110208, uncoated</div>' in html
    assert '<div class="text tool">turning tool · neutral</div>' in html


def test_an_authored_short_shared_with_another_tool_refuses(tmp_path):
    plan = _copy(tmp_path, plan_edit=('name = "Blade"', 'name = "Blade"\nshort = "AR"'))
    load_plan(plan)  # "AR" is no other tool's cell label: the AR prints "turning tool"
    (tmp_path / "again").mkdir()
    plan = _copy(
        tmp_path / "again",
        plan_edit=('name = "Blade"', 'name = "Blade"\nshort = "Turning  tool"'),
    )
    with pytest.raises(PlanError, match="would print the same label"):
        load_plan(plan)
