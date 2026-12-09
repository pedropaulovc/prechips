import re

import pytest

from prechips.checks import CheckError
from prechips.cli import main
from prechips.shop import fact, record
from prechips.traveler import PlanError, load_plan, load_standing, render_traveler

PLAN = """\
shop = "shop.toml"
material_key = "1018"
title = "Test part"
part = "T1"
revision = "A"
material = "Printed material is not an identity"
stock = "Authored blank"

[[tools]]
id = "blade"
ref = "shaft-blade"

[[setups]]
title = "Relief"
machine = "Manual lathe"

[[setups.operations]]
tool = "blade"
settings = "relief-1018"
instruction = "Cut the relief."
"""

SHOP = """\
[tools.shaft-blade]
name = "Blade"
description = "Authored parting blade"

[settings.relief-1018]
tool = "shaft-blade"
material = "1018"
rpm = 1200
feed = "0.02 mm/rev"
"""


def prepare(tmp_path, plan_text=PLAN, shop_text=SHOP):
    plan = tmp_path / "plan.toml"
    plan.write_text(plan_text, encoding="utf-8")
    shop = tmp_path / "shop.toml"
    shop.write_text(shop_text, encoding="utf-8")
    profile = tmp_path / "rendering.toml"
    profile.write_text('name = "Rendering only"\nfeatures = []\nenforce = []\n')
    return plan, shop, profile


def operation(loaded):
    return loaded.data["setups"][0]["operations"][0]


def test_two_consumers_follow_shared_file_edits(tmp_path):
    plan, shop, _ = prepare(tmp_path)
    other = tmp_path / "second.toml"
    other.write_text(PLAN.replace('part = "T1"', 'part = "T2"'), encoding="utf-8")
    for path in (plan, other):
        loaded = load_plan(path)
        assert loaded.shop == shop.resolve()
        assert loaded.cad is None
        assert loaded.data["tools"][0]["description"] == "Authored parting blade"
        assert operation(loaded)["rpm"] == 1200
        assert operation(loaded)["feed"] == "0.02 mm/rev"
    shop.write_text(
        SHOP.replace("Authored parting blade", "Replacement blade")
        .replace("1200", "950")
        .replace("0.02 mm/rev", "Hand plunge"),
        encoding="utf-8",
    )
    for path in (plan, other):
        loaded = load_plan(path)
        assert loaded.data["tools"][0]["description"] == "Replacement blade"
        assert operation(loaded)["rpm"] == 950
        assert operation(loaded)["feed"] == "Hand plunge"
        assert "Replacement blade" in render_traveler(loaded)
        assert "shop" not in loaded.data
        # Kept: setups and operations resolve their material key against it.
        assert loaded.data["material_key"] == "1018"
        assert "ref" not in loaded.data["tools"][0]
        assert "settings" not in operation(loaded)


@pytest.mark.parametrize(
    ("tool_override", "operation_override", "name", "description", "rpm", "feed"),
    [
        (
            'name = "Local blade"',
            "rpm = 800",
            "Local blade",
            "Authored parting blade",
            800,
            "0.02 mm/rev",
        ),
        (
            'description = "Local description"',
            'feed = "Hand"',
            "Blade",
            "Local description",
            1200,
            "Hand",
        ),
    ],
)
def test_field_overrides_are_independent(
    tmp_path, tool_override, operation_override, name, description, rpm, feed
):
    text = PLAN.replace('ref = "shaft-blade"', f'ref = "shaft-blade"\n{tool_override}')
    text += f"\n{operation_override}\n"
    plan, _, _ = prepare(tmp_path, text)
    loaded = load_plan(plan)
    assert loaded.data["tools"][0]["name"] == name
    assert loaded.data["tools"][0]["description"] == description
    assert operation(loaded)["rpm"] == rpm
    assert operation(loaded)["feed"] == feed


def test_bind_only_plan_owned_strings(tmp_path):
    text = (
        PLAN.replace(
            'ref = "shaft-blade"',
            'ref = "shaft-blade"\nname = "Blade for {{process.quantity}} blanks"',
        )
        + "\n[parameters]\nquantity = 2\n"
    )
    shared = SHOP.replace("Authored parting blade", "{{cad.not_a_feature}}")
    shared = shared.replace("0.02 mm/rev", "{{process.quantity}} literal feed")
    plan, _, _ = prepare(tmp_path, text, shared)
    loaded = load_plan(plan)
    assert loaded.data["tools"][0]["name"] == "Blade for 2 blanks"
    assert loaded.data["tools"][0]["description"] == "{{cad.not_a_feature}}"
    assert operation(loaded)["feed"] == "{{process.quantity}} literal feed"
    assert "{{cad.not_a_feature}}" in render_traveler(loaded)


@pytest.mark.parametrize(
    ("plan_text", "shop_text", "message"),
    [
        (PLAN.replace('shop = "shop.toml"\n', ""), SHOP, "requires plan.shop"),
        (PLAN.replace("shop.toml", "missing.toml"), SHOP, "missing.toml"),
        (
            PLAN.replace('ref = "shaft-blade"', 'ref = "missing"'),
            SHOP,
            "unknown shared tools reference",
        ),
        (
            PLAN.replace('settings = "relief-1018"', 'settings = "missing"'),
            SHOP,
            "unknown shared settings reference",
        ),
        (PLAN.replace('material_key = "1018"\n', ""), SHOP, "requires material_key"),
        (
            PLAN.replace('material_key = "1018"', 'material_key = "steel"'),
            SHOP,
            "requires material_key",
        ),
        (PLAN.replace('tool = "blade"\n', ""), SHOP, "requires tool ref"),
        (
            PLAN.replace('ref = "shaft-blade"', 'description = "Inline blade"'),
            SHOP,
            "requires tool ref",
        ),
        (
            PLAN,
            SHOP.replace('tool = "shaft-blade"', 'tool = "other"'),
            "requires tool ref",
        ),
        (PLAN, SHOP.replace("rpm = 1200", "rpm = true"), "positive integer"),
        (PLAN, SHOP.replace("rpm = 1200", "rpm = 0"), "positive integer"),
        (PLAN, SHOP.replace("rpm = 1200", "rpm = 1.5"), "positive integer"),
        (
            PLAN,
            SHOP.replace('feed = "0.02 mm/rev"', 'feed = " "'),
            "nonempty string",
        ),
        (
            PLAN,
            SHOP.replace('rpm = 1200\nfeed = "0.02 mm/rev"\n', ""),
            "expected rpm or feed",
        ),
        (
            PLAN,
            SHOP.replace('material = "1018"', 'material = ""'),
            "nonempty string",
        ),
        (
            PLAN,
            SHOP.replace('description = "Authored parting blade"', "description = 1"),
            "nonempty string",
        ),
        (PLAN, SHOP + "unknown = 1\n", "unknown field"),
        (
            PLAN,
            SHOP.replace("[tools.shaft-blade]", "[tools.shaft-blade]\nunknown = 1"),
            "unknown field",
        ),
        (PLAN, "tools = 1\n", "expected a table"),
        (PLAN, "tools = {shaft-blade = 1}\n", "expected a table"),
        (PLAN, "[broken", "shop.toml"),
        (
            PLAN + '\nrpm = 800\nfeed = "Local"\n',
            SHOP.replace('tool = "shaft-blade"', 'tool = "other"'),
            "requires tool ref",
        ),
        (
            PLAN + '\nrpm = 800\nfeed = "Local"\n',
            SHOP.replace("rpm = 1200", "rpm = -1"),
            "positive integer",
        ),
    ],
)
def test_selected_input_errors_leave_output_untouched(
    tmp_path, capsys, plan_text, shop_text, message
):
    plan, _, profile = prepare(tmp_path, plan_text, shop_text)
    out = tmp_path / "traveler.html"
    out.write_text("Previous output", encoding="utf-8")
    assert (
        main(["traveler", str(plan), "--out", str(out), "--profile", str(profile)]) == 2
    )
    assert message in capsys.readouterr().err
    assert out.read_text(encoding="utf-8") == "Previous output"


def test_unreferenced_records_are_not_validated(tmp_path):
    plan, _, _ = prepare(
        tmp_path,
        shop_text=SHOP
        + "\n[tools.unused]\nunknown = 1\n[settings.unused]\nrpm = false\n",
    )
    assert operation(load_plan(plan))["rpm"] == 1200


def test_inline_only_plan_needs_no_shop_or_identity(tmp_path):
    text = PLAN.replace('shop = "shop.toml"\nmaterial_key = "1018"\n', "")
    text = text.replace('ref = "shaft-blade"', 'description = "Inline blade"')
    text = text.replace('settings = "relief-1018"', 'rpm = 700\nfeed = "Hand"')
    plan, shop, _ = prepare(tmp_path, text)
    shop.unlink()
    loaded = load_plan(plan)
    assert loaded.shop is None
    assert operation(loaded)["rpm"] == 700
    assert operation(loaded)["feed"] == "Hand"


def test_tool_only_reference_needs_no_material_identity(tmp_path):
    text = PLAN.replace('material_key = "1018"\n', "")
    text = text.replace('settings = "relief-1018"\n', "")
    plan, _, _ = prepare(tmp_path, text)
    loaded = load_plan(plan)
    assert loaded.data["tools"][0]["description"] == "Authored parting blade"
    assert "rpm" not in operation(loaded)
    assert "feed" not in operation(loaded)


@pytest.mark.parametrize("omitted", ["rpm = 1200\n", 'feed = "0.02 mm/rev"\n'])
def test_setting_can_supply_only_one_field(tmp_path, omitted):
    plan, _, _ = prepare(tmp_path, shop_text=SHOP.replace(omitted, ""))
    resolved = operation(load_plan(plan))
    if omitted.startswith("rpm"):
        assert "rpm" not in resolved
        assert resolved["feed"] == "0.02 mm/rev"
    else:
        assert resolved["rpm"] == 1200
        assert "feed" not in resolved


@pytest.mark.parametrize("alias", ["direct", "hardlink", "symlink"])
def test_cli_protects_shared_input_aliases(tmp_path, capsys, alias):
    plan, shop, profile = prepare(tmp_path)
    out = shop
    if alias != "direct":
        out = tmp_path / "alias.html"
        if alias == "hardlink":
            out.hardlink_to(shop)
        else:
            try:
                out.symlink_to(shop)
            except OSError as error:
                pytest.skip(f"Symlinks unavailable: {error}")
    before = shop.read_bytes()
    assert (
        main(["traveler", str(plan), "--out", str(out), "--profile", str(profile)]) == 2
    )
    assert "output must not overwrite" in capsys.readouterr().err
    assert shop.read_bytes() == before
    assert out.read_bytes() == before


def test_setup_machine_reference_must_name_a_shop_machine(tmp_path, capsys):
    text = PLAN.replace(
        'machine = "Manual lathe"', 'machine = "Manual lathe"\nmachine_ref = "lathe"'
    )
    plan, _, profile = prepare(tmp_path, text)
    out = tmp_path / "traveler.html"
    args = ["traveler", str(plan), "--out", str(out), "--profile", str(profile)]
    assert main(args) == 2
    assert "machine_ref: unknown shared machines reference 'lathe'" in (
        capsys.readouterr().err
    )
    shop = SHOP + '\n[machines.lathe]\nkind = "lathe"\n'
    plan, _, profile = prepare(tmp_path, text, shop)
    assert main(args) == 0


def test_referenced_shop_records_refuse_unusable_fields():
    data = {
        "machines": {
            "good": {"kind": "lathe", "rpm_ranges": [[70, 380], [380, 2000]]},
            "typo": {"kind": "lathe", "rpm_range": [[70, 2000]]},
            "gap": {"rpm_ranges": [[380, 2000], [70, 380]]},
        }
    }
    good = record(data, "machines", "good", "setup 1")
    assert fact(good, "rpm_ranges") == [(70.0, 380.0), (380.0, 2000.0)]
    for key, message in (
        ("typo", "shop.machines.typo: unknown field(s): rpm_range"),
        ("gap", "shop.machines.gap.rpm_ranges: expected ascending ranges"),
        ("absent", "setup 1: unknown shop machines reference 'absent'"),
    ):
        with pytest.raises(CheckError, match=re.escape(message)):
            record(data, "machines", key, "setup 1")
    with pytest.raises(CheckError, match="shop.machines.good.travel_mm: required"):
        fact(good, "travel_mm")


def test_gauge_records_validate_kinds_units_and_discrete_sizes():
    data = {
        "gauges": {
            "linear": {"range_mm": [0, 25], "resolution_mm": 0.002},
            "angular": {
                "kind": "angular",
                "range_deg": [0, 180],
                "resolution_deg": 0.5,
            },
            "radius": {"kind": "radius", "sizes_mm": [1.524, 2.032]},
            "blocks": {"kind": "angular", "sizes_deg": [15, 30, 45]},
            "plug": {"kind": "go_nogo"},
            "pin-pair": {"kind": "go_nogo", "sizes_mm": [7.9629, 7.9756]},
            "mixed-unit": {"range_mm": [0, 10], "resolution_deg": 1.0},
            "mixed-linear": {"range_mm": [0, 10], "sizes_mm": [5.0]},
            "mixed-angular": {"range_deg": [0, 90], "sizes_deg": [45.0]},
            "bad-kind-deg": {"kind": "radius", "range_deg": [0, 90]},
            "bad-kind-mm": {"kind": "angular", "range_mm": [0, 25]},
            "bad-go-nogo": {
                "kind": "go_nogo",
                "range_mm": [0, 10],
                "resolution_mm": 0.01,
            },
            "deg-over": {"range_deg": [0, 400], "resolution_deg": 1.0},
            "res-deg-over": {"range_deg": [0, 180], "resolution_deg": 500},
            "size-deg-over": {"sizes_deg": [45, 361]},
            "bad-kind": {"kind": "optical"},
            "huge": {"range_mm": [0, 10**400]},
        }
    }
    assert record(data, "gauges", "linear", "op 10")["range_mm"] == (0.0, 25.0)
    assert record(data, "gauges", "angular", "op 10")["range_deg"] == (0.0, 180.0)
    assert record(data, "gauges", "radius", "op 10")["sizes_mm"] == [1.524, 2.032]
    assert record(data, "gauges", "blocks", "op 10")["sizes_deg"] == [15.0, 30.0, 45.0]
    assert record(data, "gauges", "plug", "op 10")["kind"] == "go_nogo"
    assert record(data, "gauges", "pin-pair", "op 10")["sizes_mm"] == [7.9629, 7.9756]
    for key, message in (
        ("mixed-unit", "cannot mix mm and deg fields"),
        ("mixed-linear", "declare sizes_mm or range_mm/resolution_mm, not both"),
        ("mixed-angular", "declare sizes_deg or range_deg/resolution_deg, not both"),
        ("bad-kind-deg", 'kind "radius" cannot declare deg fields'),
        ("bad-kind-mm", 'kind "angular" cannot declare mm fields'),
        ("bad-go-nogo", 'kind "go_nogo" cannot declare range or resolution'),
        ("deg-over", "expected 0 <= low <= high <= 360"),
        ("res-deg-over", "expected an angle up to 360 deg"),
        ("size-deg-over", "expected an angle up to 360 deg"),
        ("bad-kind", "expected linear or angular or radius or go_nogo"),
        ("huge", "expected two finite numbers"),
    ):
        with pytest.raises(CheckError, match=re.escape(message)):
            record(data, "gauges", key, "op 10")


def test_lathe_bore_chuck_jaws_and_through_bore_record_validation():
    data = {
        "machines": {
            "lathe": {"kind": "lathe", "spindle_bore_mm": 38.1},
            "mill_bore": {"kind": "mill", "spindle_bore_mm": 38.1},
            "bad_bore": {"kind": "lathe", "spindle_bore_mm": 0},
        },
        "workholding": {
            "four_jaw": {
                "kind": "chuck",
                "jaws": "four_independent",
                "through_bore_mm": 44.45,
            },
            "collet": {"kind": "collet", "through_bore_mm": 20.0},
            "collet_jaws": {"kind": "collet", "jaws": "four_independent"},
            "vise_jaws": {"kind": "vise", "jaws": "three_scroll"},
            "vise_bore": {"kind": "vise", "through_bore_mm": 20.0},
            "bad_jaws": {"kind": "chuck", "jaws": "six_jaw"},
            "bad_bore": {"kind": "chuck", "through_bore_mm": -1.0},
        },
    }
    assert fact(record(data, "machines", "lathe", "s1"), "spindle_bore_mm") == 38.1
    four_jaw = record(data, "workholding", "four_jaw", "s1")
    assert fact(four_jaw, "jaws") == "four_independent"
    assert fact(four_jaw, "through_bore_mm") == 44.45
    assert fact(record(data, "workholding", "collet", "s1"), "through_bore_mm") == 20.0
    for section, key, message in (
        ("machines", "mill_bore", 'spindle_bore_mm: requires kind = "lathe"'),
        ("machines", "bad_bore", "spindle_bore_mm: expected a positive number"),
        ("workholding", "collet_jaws", 'jaws: requires kind = "chuck"'),
        ("workholding", "vise_jaws", 'jaws: requires kind = "chuck"'),
        (
            "workholding",
            "vise_bore",
            'through_bore_mm: requires kind = "chuck" or "collet"',
        ),
        (
            "workholding",
            "bad_jaws",
            "jaws: expected three_scroll or four_scroll or four_independent",
        ),
        ("workholding", "bad_bore", "through_bore_mm: expected a positive number"),
    ):
        with pytest.raises(CheckError, match=re.escape(message)):
            record(data, section, key, "s1")


def test_status_and_stock_refs_mark_what_is_not_on_hand(tmp_path):
    text = PLAN.replace(
        'stock = "Authored blank"',
        'stock = "Authored blank"\nstock_refs = ["bar", "rod", "plate"]',
    )
    shop_text = (
        SHOP.replace('name = "Blade"', 'name = "Blade"\nstatus = "to_order"')
        + '\n[stock.bar]\ndescription = "Flat bar"\nstatus = "on_hand"\n'
        + '[stock.rod]\nname = "Rod"\ndescription = "Round rod"\n'
        + 'status = "not_received"\n'
        + '[stock.plate]\ndescription = "Fixture plate"\nstatus = "to_make"\n'
    )
    plan, _, _ = prepare(tmp_path, text, shop_text)
    sheet = render_traveler(load_plan(plan))
    assert "Authored parting blade <strong>(to order)</strong>" in sheet
    assert (
        "Authored blank <strong>(not received: Rod)</strong> "
        "<strong>(to make: Fixture plate)</strong></p>"
    ) in sheet
    on_hand = shop_text
    for status in ("to_order", "not_received", "to_make"):
        on_hand = on_hand.replace(status, "on_hand")
    plan, _, _ = prepare(tmp_path, text, on_hand)
    assert "<strong>(" not in render_traveler(load_plan(plan))
    local = text.replace(
        'ref = "shaft-blade"', 'ref = "shaft-blade"\nstatus = "on_hand"'
    )
    plan, _, _ = prepare(tmp_path, local, shop_text)
    assert "blade <strong>(to order)" not in render_traveler(load_plan(plan))
    for plan_text, shared, message in (
        (text.replace('"rod"', '"tube"'), shop_text, "unknown shared stock"),
        (text.replace('"rod"', '"bar"'), shop_text, "duplicate stock reference"),
        (
            text.replace('shop = "shop.toml"\n', "").replace(
                'material_key = "1018"\n', ""
            ),
            shop_text,
            "stock_refs: requires plan.shop",
        ),
        (text, shop_text.replace('"not_received"', '"ordered"'), "stock.rod.status"),
        (text, shop_text.replace('"to_order"', '"ordered"'), "shaft-blade.status"),
    ):
        plan, _, _ = prepare(tmp_path, plan_text, shared)
        with pytest.raises(PlanError, match=message):
            load_plan(plan)
    gauges = {"gauges": {"pins": {"range_mm": [0, 12], "status": "lost"}}}
    with pytest.raises(CheckError, match="shop.gauges.pins.status"):
        record(gauges, "gauges", "pins", "op 10")


def test_split_shop_directory_merges_sections_and_refuses_repeats(tmp_path, capsys):
    tools, settings = SHOP.split("\n\n")
    plan, shop, profile = prepare(tmp_path, PLAN.replace('"shop.toml"', '"shop"'))
    shop.unlink()
    split = tmp_path / "shop"
    split.mkdir()
    (split / "tools.toml").write_text("stray = 1\n" + tools, encoding="utf-8")
    (split / "settings.toml").write_text(settings, encoding="utf-8")
    (split / "notes.txt").write_text("not read", encoding="utf-8")
    (split / "._tools.toml").write_bytes(b"\x00\x05\x16\x07 resource fork")
    (split / ".tools.toml").write_text(tools, encoding="utf-8")
    loaded = load_plan(plan)
    assert loaded.shop == split.resolve()
    split = split.resolve()
    assert loaded.shop_files == [split / "settings.toml", split / "tools.toml"]
    assert loaded.data["tools"][0]["description"] == "Authored parting blade"
    assert operation(loaded)["rpm"] == 1200
    assert loaded.shop_data["stray"] == 1
    out = split / "traveler.toml"
    args = ["traveler", str(plan), "--out", str(out), "--profile", str(profile)]
    assert main(args) == 2
    assert ".toml file in the shop directory" in capsys.readouterr().err
    assert not out.exists()
    for more, message in (
        (tools, "shop.tools.shaft-blade: defined in both more.toml and tools.toml"),
        ("[limits]\na = 1\n", None),
        ("stray = 2\n", "shop.stray: defined in both more.toml and tools.toml"),
        ("[stray]\nb = 1\n", "shop.stray: defined in both more.toml and tools.toml"),
    ):
        (split / "more.toml").write_text(more, encoding="utf-8")
        if message is None:
            load_plan(plan)
            continue
        with pytest.raises(PlanError, match=re.escape(message)):
            load_plan(plan)
    (split / "settings.toml").write_text(settings + "\n[limits]\na = 2\n", "utf-8")
    (split / "more.toml").write_text("[limits]\na = 1\n", encoding="utf-8")
    with pytest.raises(PlanError, match="shop.limits.a: defined in both"):
        load_plan(plan)


def test_head_notes_print_titled_blocks_and_shared_standing_rules(tmp_path):
    notes = (
        'notes = [{ title = "This job", rows = [["Parts", "Two <halves>"]] },'
        ' { title = "STOP: the rod", kind = "stop", items = ["Rod **back**"] },'
        ' { ref = "mill" }]'
    )
    text = PLAN.replace(
        'stock = "Authored blank"', f'stock = "Authored blank"\n{notes}'
    )
    shop_text = SHOP + (
        '\n[notes.mill]\ntitle = "Standing rules"\n'
        'rows = [["Feed Hold", "Reset with the axes stopped"]]\n'
    )
    plan, shop, _ = prepare(tmp_path, text, shop_text)
    sheet = render_traveler(load_plan(plan))
    job = sheet.index("<h3>This job</h3>")
    stop = sheet.index('<div class="note-block note-stop"><h3>STOP: the rod</h3>')
    rules = sheet.index("<h3>Standing rules</h3>")
    assert job < stop < rules < sheet.index('<table class="tools">')
    assert '<th scope="row">Parts</th><td>Two &lt;halves&gt;</td>' in sheet
    assert "<li>Rod <strong>back</strong></li>" in sheet
    assert '<th scope="row">Feed Hold</th><td>Reset with the axes stopped</td>' in sheet
    # The shared block is one source: editing the shop edits every sheet.
    shop.write_text(shop_text.replace("axes stopped", "axes at rest"), "utf-8")
    assert "Reset with the axes at rest" in render_traveler(load_plan(plan))
    # A sheet without notes keeps its exact styles.
    plan, _, _ = prepare(tmp_path)
    assert ".note-block" not in render_traveler(load_plan(plan))
    for plan_text, shared, message in (
        (
            text.replace('{ ref = "mill" }', '{ ref = "lathe" }'),
            shop_text,
            "unknown shared notes reference 'lathe'",
        ),
        (
            text.replace('{ ref = "mill" }', '{ ref = "mill" }, { ref = "mill" }'),
            shop_text,
            "duplicate notes reference",
        ),
        (
            text.replace('kind = "stop"', 'kind = "warn"'),
            shop_text,
            r"notes\[2\].kind: expected stop",
        ),
        (
            text.replace(
                'rows = [["Parts", "Two <halves>"]]',
                'rows = [["Parts"]], items = ["x"]',
            ),
            shop_text,
            "declare items or rows, not both or neither",
        ),
        (
            text.replace('rows = [["Parts", "Two <halves>"]]', 'rows = [["Parts"]]'),
            shop_text,
            r"notes\[1\].rows: expected a nonempty array of \[label, text\]",
        ),
        (
            text,
            shop_text.replace('title = "Standing rules"', 'title = ""'),
            "shop.notes.mill.title: expected a nonempty string",
        ),
    ):
        plan, _, _ = prepare(tmp_path, plan_text, shared)
        with pytest.raises(PlanError, match=message):
            load_plan(plan)


STANDING = """
[sheet]
project = 'The "Harmonic" Analyzer'

[standing]
title = "Shop standing instructions"
intro = "Common sense in this shop."
pointer = "Standing instructions apply (standing.pdf)."
legend = true
notes = ["every"]

[notes.every]
title = "Every traveler"
rows = [["Units", "Inches unless mm"]]
"""


def test_the_standing_page_prints_once_and_each_sheet_points_to_it(tmp_path):
    text = PLAN.replace(
        'stock = "Authored blank"', 'stock = "Authored blank"\nstanding = true'
    )
    plan, shop, _ = prepare(tmp_path, text, SHOP + STANDING)
    sheet = render_traveler(load_plan(plan))
    pointer = "<strong>Standing instructions apply (standing.pdf).</strong>"
    assert sheet.index(pointer) < sheet.index('<table class="tools">')
    assert "Inches unless mm" not in sheet
    out = tmp_path / "standing.html"
    assert main(["standing", str(shop), "--out", str(out)]) == 0
    page = out.read_text(encoding="utf-8")
    assert "<h1>Shop standing instructions</h1>" in page
    assert '<th scope="row">Units</th><td>Inches unless mm</td>' in page
    assert 'class="picture-key"' in page and pointer not in page
    # The page's blocks sit closer than a traveler's head notes, so a full
    # page of rows plus the key stays one sheet; travelers keep their spacing.
    assert ".note-block { margin: 0.03in 0; }" in page
    assert ".note-block { margin: 0.03in 0; }" not in sheet
    # Every printed page of both carries the project, what the page is and
    # SHEET n OF N in its margin; the plan's part and revision without CAD.
    for html, right in ((sheet, "T1 · REV A"), (page, "Shop standing instructions")):
        assert '@top-left { content: "The \\"Harmonic\\" Analyzer";' in html
        assert f'@top-right {{ content: "{right}";' in html
        assert 'content: "SHEET " counter(page) " OF " counter(pages);' in html
    assert '@bottom-left { content: "Test part · traveler, prechips ' in sheet
    # The caller's identifier and revision follow the title, as a traveler's
    # part and revision; a blank one is refused before anything is written.
    assert (
        main(
            [
                "standing",
                str(shop),
                "--out",
                str(out),
                "--identifier",
                "STD-1",
                "--revision",
                "v7",
            ]
        )
        == 0
    )
    assert (
        '@top-right { content: "Shop standing instructions · STD-1 · REV v7";'
        in out.read_text(encoding="utf-8")
    )
    out.unlink()
    assert main(["standing", str(shop), "--out", str(out), "--revision", " "]) == 2
    assert not out.exists()
    # Without a [sheet] table the header still names the part and the page.
    plan, _, _ = prepare(tmp_path)
    bare = render_traveler(load_plan(plan))
    assert "@top-left" not in bare and '@top-right { content: "T1 · REV A";' in bare
    for plan_text, shared, message in (
        (text, SHOP, "plan.standing: the shop has no \\[standing\\] table"),
        (
            text.replace("standing = true", "standing = 1"),
            SHOP + STANDING,
            "expected true",
        ),
        (
            text,
            SHOP + STANDING.replace('notes = ["every"]', 'notes = ["every", "every"]'),
            "shop.standing.notes: expected a nonempty array of distinct keys",
        ),
        (
            text,
            SHOP + STANDING.replace('notes = ["every"]', 'notes = ["lathe"]'),
            "unknown",
        ),
    ):
        plan, _, _ = prepare(tmp_path, plan_text, shared)
        with pytest.raises(PlanError, match=message):
            load_plan(plan)
    plan, shop, _ = prepare(
        tmp_path, text, SHOP + STANDING.replace("[sheet]", "[sheet]\nx = 1")
    )
    with pytest.raises(PlanError, match="shop.sheet"):
        load_plan(plan)


def test_running_text_cannot_close_the_style_element(tmp_path):
    # Codjiflo, prechips#604: page-margin text sits in a CSS string inside
    # <style>, a raw-text element any "</style" closes. "<" prints from the
    # escape "\3c " (its own space ends it), so the space after "< " stays.
    shared = SHOP + STANDING.replace(
        "project = 'The \"Harmonic\" Analyzer'",
        "project = 'A </style><script>x()</script> < b'",
    )
    plan, shop, _ = prepare(tmp_path, PLAN, shared)
    out = tmp_path / "standing.html"
    assert main(["standing", str(shop), "--out", str(out)]) == 0
    for html in (render_traveler(load_plan(plan)), out.read_text(encoding="utf-8")):
        assert html.count("</style>") == 1 and "<script>" not in html
        assert '"A \\3c /style>\\3c script>x()\\3c /script> \\3c  b"' in html


def test_standing_output_never_overwrites_or_joins_the_shop(tmp_path):
    folder = tmp_path / "shop"
    folder.mkdir()
    (folder / "shop.toml").write_text(SHOP + STANDING, encoding="utf-8")
    for out in (folder / "shop.toml", folder / "page.toml"):
        assert main(["standing", str(folder), "--out", str(out)]) == 2
    assert (folder / "shop.toml").read_text(encoding="utf-8") == SHOP + STANDING
    assert not (folder / "page.toml").exists()
    assert main(["standing", str(folder), "--out", str(folder / "page.html")]) == 0
    # Codjiflo, prechips#605: a .toml link in the shop pointing at a non-.toml
    # file is refused as named, not only by its target.
    link = folder / "link.toml"
    try:
        link.symlink_to(tmp_path / "elsewhere.html")
    except OSError:
        pytest.skip("this account cannot create symlinks")
    assert main(["standing", str(folder), "--out", str(link)]) == 2
    assert not (tmp_path / "elsewhere.html").exists()


@pytest.mark.parametrize(
    ("notes", "message"),
    [
        ('unproven_note = "starting values"', "unproven_note: explains the ✓"),
        ('all_unproven_note = "starting values"', "needs unproven_note"),
        (
            'unproven_note = "✓ proven"\nall_unproven_note = "no ✓ here"',
            "does not mention the mark",
        ),
    ],
)
def test_the_standing_page_checks_the_sheet_notes(tmp_path, notes, message):
    # The standing page reads no inventory, but the notes' text is the same
    # contract it is on a sheet.
    _, shop, _ = prepare(
        tmp_path, PLAN, SHOP + STANDING.replace("[sheet]", f"[sheet]\n{notes}")
    )
    with pytest.raises(PlanError, match=message):
        load_standing(shop)


def test_bond_records_validate_strengths_basis_and_thickness():
    data = {
        "bonds": {
            "blue-tape-ca": {
                "name": "Blue tape + CA",
                "description": "Painter's tape on both faces with CA glue between",
                "shear_mpa": 0.6,
                "tensile_mpa": 0.6,
                "accepted_by": "the shop",
                "thickness_mm": 0.28,
                "thickness_min_mm": 0.23,
                "thickness_max_mm": 0.33,
                "status": "on_hand",
            },
            "minimal-accepted": {
                "shear_mpa": 0.5,
                "tensile_mpa": 0.4,
                "accepted_by": "shop lead",
            },
            "vhb-derated": {
                "shear_mpa": 0.69,
                "tensile_mpa": 0.69,
                "derating": 0.25,
                "thickness_mm": 0.15,
            },
            "zero-film": {
                "shear_mpa": 1.0,
                "tensile_mpa": 1.0,
                "derating": 1.0,
                "thickness_mm": 0,
            },
            "missing-shear": {"tensile_mpa": 0.6, "accepted_by": "the shop"},
            "missing-tensile": {"shear_mpa": 0.6, "accepted_by": "the shop"},
            "zero-shear": {
                "shear_mpa": 0,
                "tensile_mpa": 0.6,
                "accepted_by": "the shop",
            },
            "neg-tensile": {
                "shear_mpa": 0.6,
                "tensile_mpa": -0.1,
                "accepted_by": "the shop",
            },
            "bool-shear": {
                "shear_mpa": True,
                "tensile_mpa": 0.6,
                "accepted_by": "the shop",
            },
            "huge-shear": {
                "shear_mpa": 10**400,
                "tensile_mpa": 0.6,
                "accepted_by": "the shop",
            },
            "no-basis": {"shear_mpa": 0.6, "tensile_mpa": 0.6},
            "both-bases": {
                "shear_mpa": 0.6,
                "tensile_mpa": 0.6,
                "accepted_by": "the shop",
                "derating": 0.25,
            },
            "blank-accepted": {
                "shear_mpa": 0.6,
                "tensile_mpa": 0.6,
                "accepted_by": "   ",
            },
            "zero-derating": {
                "shear_mpa": 0.6,
                "tensile_mpa": 0.6,
                "derating": 0,
            },
            "over-derating": {
                "shear_mpa": 0.6,
                "tensile_mpa": 0.6,
                "derating": 1.5,
            },
            "neg-thickness": {
                "shear_mpa": 0.6,
                "tensile_mpa": 0.6,
                "accepted_by": "the shop",
                "thickness_mm": -0.01,
            },
            "reversed-band": {
                "shear_mpa": 0.6,
                "tensile_mpa": 0.6,
                "accepted_by": "the shop",
                "thickness_min_mm": 0.35,
                "thickness_max_mm": 0.30,
            },
            "nom-below-min": {
                "shear_mpa": 0.6,
                "tensile_mpa": 0.6,
                "accepted_by": "the shop",
                "thickness_min_mm": 0.30,
                "thickness_mm": 0.28,
            },
            "nom-above-max": {
                "shear_mpa": 0.6,
                "tensile_mpa": 0.6,
                "accepted_by": "the shop",
                "thickness_mm": 0.35,
                "thickness_max_mm": 0.33,
            },
            "bad-status": {
                "shear_mpa": 0.6,
                "tensile_mpa": 0.6,
                "accepted_by": "the shop",
                "status": "lost",
            },
            "extra-field": {
                "shear_mpa": 0.6,
                "tensile_mpa": 0.6,
                "accepted_by": "the shop",
                "cure_min": 20,
            },
            "not-a-table": "invalid",
        }
    }
    accepted = record(data, "bonds", "blue-tape-ca", "setup 1")
    assert fact(accepted, "shear_mpa") == 0.6
    assert fact(accepted, "tensile_mpa") == 0.6
    assert fact(accepted, "accepted_by") == "the shop"
    assert fact(accepted, "thickness_mm") == 0.28
    assert fact(accepted, "thickness_min_mm") == 0.23
    assert fact(accepted, "thickness_max_mm") == 0.33
    assert record(data, "bonds", "minimal-accepted", "setup 1")["shear_mpa"] == 0.5
    derated = record(data, "bonds", "vhb-derated", "setup 1")
    assert derated["derating"] == 0.25 and derated["thickness_mm"] == 0.15
    assert record(data, "bonds", "zero-film", "setup 1")["thickness_mm"] == 0.0
    for key, message in (
        ("missing-shear", "shop.bonds.missing-shear: missing shear_mpa"),
        ("missing-tensile", "shop.bonds.missing-tensile: missing tensile_mpa"),
        ("zero-shear", "shop.bonds.zero-shear.shear_mpa: expected a positive number"),
        (
            "neg-tensile",
            "shop.bonds.neg-tensile.tensile_mpa: expected a positive number",
        ),
        ("bool-shear", "shop.bonds.bool-shear.shear_mpa: expected a positive number"),
        ("huge-shear", "shop.bonds.huge-shear.shear_mpa: expected a positive number"),
        ("no-basis", "declare derating (data-sheet strengths) or accepted_by"),
        ("both-bases", "declare derating (data-sheet strengths) or accepted_by"),
        (
            "blank-accepted",
            "shop.bonds.blank-accepted.accepted_by: expected nonempty text",
        ),
        (
            "zero-derating",
            "shop.bonds.zero-derating.derating: expected a fraction above 0, at most 1",
        ),
        (
            "over-derating",
            "shop.bonds.over-derating.derating: expected a fraction above 0, at most 1",
        ),
        (
            "neg-thickness",
            "shop.bonds.neg-thickness.thickness_mm: expected a nonnegative number",
        ),
        ("reversed-band", "thickness_min_mm (0.35) exceeds thickness_max_mm (0.3)"),
        ("nom-below-min", "thickness_min_mm (0.3) exceeds thickness_mm (0.28)"),
        ("nom-above-max", "thickness_mm (0.35) exceeds thickness_max_mm (0.33)"),
        ("bad-status", "shop.bonds.bad-status.status: expected"),
        ("extra-field", "shop.bonds.extra-field: unknown field(s): cure_min"),
        ("not-a-table", "shop.bonds.not-a-table: expected a table"),
        ("absent", "setup 1: unknown shop bonds reference 'absent'"),
    ):
        with pytest.raises(CheckError, match=re.escape(message)):
            record(data, "bonds", key, "setup 1")
    with pytest.raises(CheckError, match="shop.bonds: expected a table"):
        record({"bonds": "invalid"}, "bonds", "x", "setup 1")
