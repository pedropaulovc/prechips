import base64
import re
import subprocess
from html.parser import HTMLParser
from xml.etree import ElementTree

import pytest

from prechips import palette, traveler
from prechips.checks import CHECKS

# Minimal fixtures for the older checks declare no data for the v0.8 checks.
OLDER_CHECKS_ONLY = [arg for name in CHECKS for arg in ("--disable-check", name)]

PLAN = """\
title = "Bracket <trial>"
part = "B&1"
revision = "A"
material = "Aluminium"
stock = "20 × 10 × 40 mm"
note = "Use the drawing's limits."

[[tools]]
id = "internal-mill-id"
description = "6 mm end mill"

[[setups]]
title = "Face stock"
machine = "Manual mill"
machine_kind = "other"
holding = "Vise on parallels"
datum = "Top face; left end"
inspection = ["Check thickness & squareness."]

[[setups.operations]]
tool = "internal-mill-id"
instruction = "Face to thickness.\\nKeep < 0.2 mm finishing allowance."
rpm = 1200
feed = "Hand feed, about 50 mm/min"
inspection = "Measure at both ends."
"""

SECOND_SETUP = """
[[setups]]
title = "Drill pattern"
machine = "Manual mill"
machine_kind = "other"

[[setups.operations]]
instruction = "Locate the pattern."

[setups.operations.table]
columns = ["Feature", "X", "Y"]
rows = [["Hole <A>", "12.50", "-3.25"], ["Hole B", "25.00", "0.00\\n4.00"]]
"""


class OperatorText(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.in_body = False
        self.parts = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.in_body = True

    def handle_endtag(self, tag):
        if tag == "body":
            self.in_body = False

    def handle_data(self, data):
        if self.in_body and data.strip():
            self.parts.append(data.strip())


def run_cli(tmp_path, text, *options):
    plan = tmp_path / "plan.toml"
    out = tmp_path / "out" / "traveler.html"
    plan.write_text(text, encoding="utf-8")
    result = subprocess.run(
        ["prechips", "traveler", str(plan), "--out", str(out), *options],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    return result, out


def stock_free_profile(tmp_path, *, diagrams=False):
    """Keep literal-plan rendering tests independent of optional enforcement."""
    profile = tmp_path / "rendering.toml"
    names = '["setup_diagrams"]' if diagrams else "[]"
    profile.write_text(
        f'name = "Rendering only"\nfeatures = {names}\nenforce = {names}\n',
        encoding="utf-8",
    )
    return str(profile)


def test_real_cli_renders_escaped_operator_content(tmp_path):
    result, out = run_cli(tmp_path, PLAN, "--profile", stock_free_profile(tmp_path))
    assert result.returncode == 0, result.stderr
    html = out.read_text(encoding="utf-8")
    assert "Bracket &lt;trial&gt;" in html
    assert "B&amp;1" in html
    assert "Face to thickness.\nKeep &lt; 0.2 mm" in html
    assert "6 mm end mill" in html
    assert "internal-mill-id" not in html
    assert "1200" in html
    assert "Hand feed, about 50 mm/min" in html
    assert "Measure at both ends." in html
    assert "Check thickness &amp; squareness." in html


def test_numbered_setups_operations_and_authored_table_content(tmp_path):
    text = (
        PLAN.replace(
            'description = "6 mm end mill"',
            'name = "End mill <6>"\ndescription = "6 mm end mill"',
        )
        + SECOND_SETUP
    )
    result, out = run_cli(tmp_path, text, "--profile", stock_free_profile(tmp_path))
    assert result.returncode == 0, result.stderr
    parts = OperatorText(out.read_text(encoding="utf-8")).parts
    assert "Setup 1 — Face stock" in parts
    assert "Setup 2 — Drill pattern" in parts
    assert parts.index("10") < parts.index("20")
    assert "End mill <6>" in parts
    assert "Locate the pattern." in parts
    assert "6 mm end mill" in parts
    assert "Feature" in parts
    assert "Hole <A>" in parts
    assert "12.50" in parts
    assert "-3.25" in parts
    assert "25.00" in parts
    assert "0.00\n4.00" in parts
    assert "Measure at both ends." in parts
    assert "Check thickness & squareness." in parts
    assert "internal-mill-id" not in parts


STEPS = """
steps = [
  { kind = "action", text = "Load <T1>." },
  { kind = "check", text = "Probe out." },
  { kind = "stop", text = "Probe in: no spindle." },
]
steps_detailed = [{ kind = "stop", text = "Detailed **stop** line." }]
"""


@pytest.mark.parametrize("detailed", [False, True])
def test_operation_steps_render_by_kind_and_profile(tmp_path, detailed):
    text = PLAN.replace(
        'instruction = "Face to thickness.\\nKeep < 0.2 mm finishing allowance."',
        STEPS,
    )
    profile = tmp_path / "steps.toml"
    features = '["detailed_instructions"]' if detailed else "[]"
    profile.write_text(
        f'name = "Steps"\nfeatures = {features}\nenforce = []\n', encoding="utf-8"
    )
    result, out = run_cli(tmp_path, text, "--profile", str(profile))
    assert result.returncode == 0, result.stderr
    html = out.read_text(encoding="utf-8")
    if detailed:
        # A lone step is not a sequence: it prints with no number.
        assert '<ul class="steps steps-spaced steps-one"><li class="step-stop">' in html
        assert "<strong>Stop:</strong> Detailed <strong>stop</strong> line." in html
        assert "Load" not in html
    else:
        assert (
            '<ol class="steps"><li>Load &lt;T1&gt;.</li>'
            '<li class="step-check"><strong>Check:</strong> Probe out.</li>'
            '<li class="step-stop"><strong>Stop:</strong> Probe in: no spindle.</li>'
            "</ol>"
        ) in html
        assert "Detailed" not in html
    assert ".step-stop {" in html


@pytest.mark.parametrize(
    "work,message",
    [
        ('instruction = "A"\nsteps = [{ kind = "action", text = "B" }]', "not both"),
        (
            (
                'instruction = "A"\ninstruction_detailed = "B"\n'
                'steps_detailed = [{ kind = "action", text = "C" }]'
            ),
            "not both",
        ),
        ('tool = "internal-mill-id"', "expected instruction or steps"),
        ('steps = [{ kind = "note", text = "A" }]', "expected action or check or stop"),
        ('steps = [{ kind = ["stop"], text = "A" }]', "kind: expected action or"),
        ('steps = [{ kind = { a = 1 }, text = "A" }]', "kind: expected action or"),
        ('steps = [{ text = "A" }]', "kind: required"),
        ("steps = []", "expected a nonempty array of tables"),
    ],
)
def test_operation_declares_instruction_or_steps(tmp_path, work, message):
    text = PLAN.split("[[setups.operations]]")[0] + f"[[setups.operations]]\n{work}\n"
    result, out = run_cli(tmp_path, text, "--profile", stock_free_profile(tmp_path))
    assert result.returncode == 2
    assert message in result.stderr
    assert not out.exists()


def test_instruction_markdown_is_applied_after_escaping(tmp_path):
    instruction = (
        "<b>Raw</b> **bold** *em* `<code>` 2 * 3\\n1. One\\n2. Two\\n* Dash\\nTail"
    )
    text = PLAN.replace(
        'instruction = "Face to thickness.\\nKeep < 0.2 mm finishing allowance."',
        f'instruction = "{instruction}"',
    )
    result, out = run_cli(tmp_path, text, "--profile", stock_free_profile(tmp_path))
    assert result.returncode == 0, result.stderr
    html = out.read_text(encoding="utf-8")
    assert (
        '<div class="text">&lt;b&gt;Raw&lt;/b&gt; <strong>bold</strong> <em>em</em> '
        "<code>&lt;code&gt;</code> 2 * 3<ol><li>One</li><li>Two</li></ol>"
        "<ul><li>Dash</li></ul>Tail</div>"
    ) in html
    assert "<b>" not in html
    # Plain text keeps its exact bytes, with no added style rules.
    result, out = run_cli(tmp_path, PLAN, "--profile", stock_free_profile(tmp_path))
    html = out.read_text(encoding="utf-8")
    assert "Face to thickness.\nKeep &lt; 0.2 mm" in html
    assert ".steps {" not in html


def test_code_spans_print_in_every_text_field(tmp_path):
    """Backticks mark G-code and console commands wherever the sheet prints
    plan text, escaped first; the code style comes only with a code span."""
    marked = {
        'note = "Use the drawing\'s limits."': 'note = "Home first (`$H`)."',
        'stock = "20 × 10 × 40 mm"': 'stock = "`<20>` × 10 × 40 mm"',
        'description = "6 mm end mill"': 'description = "6 mm end mill, `T1`"',
        'title = "Face stock"': 'title = "Face stock at `G54`"',
        'holding = "Vise on parallels"': 'holding = "Vise, `G54` X0 left"',
        'datum = "Top face; left end"': 'datum = "`G10 L20 P1 Z0` on top"',
        'inspection = ["Check thickness & squareness."]': (
            'inspection = ["After `M5`, check."]'
        ),
        'feed = "Hand feed, about 50 mm/min"': 'feed = "`F2.0`"',
        'inspection = "Measure at both ends."': 'inspection = "At `M0`, measure."',
    }
    text = PLAN
    for plain, code in marked.items():
        text = text.replace(plain, code)
    text += SECOND_SETUP.replace('"Hole B"', '"`G0 X1 Y2`"')
    result, out = run_cli(tmp_path, text, "--profile", stock_free_profile(tmp_path))
    assert result.returncode == 0, result.stderr
    html = out.read_text(encoding="utf-8")
    for code in (
        "$H",
        "&lt;20&gt;",
        "T1",
        "G54",
        "G10 L20 P1 Z0",
        "M5",
        "F2.0",
        "M0",
        "G0 X1 Y2",
    ):
        assert f"<code>{code}</code>" in html
    assert "`" not in html.split("</style>", 1)[1]
    # The heading is a flex row: a marked-up title stays one item.
    assert "<h2><span>Setup 1 — Face stock at <code>G54</code></span><span" in html
    assert "code { font-family: " in html
    assert "print-color-adjust: exact" in html
    # A sheet without a code span keeps its exact bytes, with no code style.
    result, out = run_cli(tmp_path, PLAN, "--profile", stock_free_profile(tmp_path))
    assert "code {" not in out.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "value,html",
    [
        # Footnote marks stay literal, even after an unmatched "*word";
        # emphasis may end in other punctuation.
        ("Ream (*) then gauge (*)", "Ream (*) then gauge (*)"),
        ("*Note: see (*)", "*Note: see (*)"),
        ("Drill *2 holes then gauge (*)", "Drill *2 holes then gauge (*)"),
        ("*Note:* gauge", "<em>Note:</em> gauge"),
        # "- " never makes a list: every tolerance line prints as typed,
        # stacked negative limits included.
        ("Ø.376 +.001\n- .000", "Ø.376 +.001\n- .000"),
        ("Ø8 +0.05\n- 0.02 mm", "Ø8 +0.05\n- 0.02 mm"),
        ("Ø8 f7\n- 0.013\n- 0.028", "Ø8 f7\n- 0.013\n- 0.028"),
        ("- Spot\n- Bore Ø8 +0.05\n- 0.02 mm", "- Spot\n- Bore Ø8 +0.05\n- 0.02 mm"),
        # Bullets are "* " lines; a blank line between them splits the list.
        ("* A\n* B", "<ul><li>A</li><li>B</li></ul>"),
        (
            "Steps:\n* Face\n\n* Drill",
            (
                'Steps:<ul><li>Face</li></ul><div class="gap"></div>'
                "<ul><li>Drill</li></ul>"
            ),
        ),
        # Numbers that jump ahead print as written; repeated ones count on.
        (
            "10. Face\n20. Drill\n21. Ream",
            '<ol start="10"><li>Face</li><li value="20">Drill</li><li>Ream</li></ol>',
        ),
        ("1. A\n1. B\n1. C", "<ol><li>A</li><li>B</li><li>C</li></ol>"),
        # Blank lines beside a list print as gaps, except at either end.
        (
            "\nIntro\n\n1. A\n\n2. B\nTail\n",
            (
                'Intro<div class="gap"></div><ol><li>A</li></ol>'
                '<div class="gap"></div><ol start="2"><li>B</li></ol>Tail'
            ),
        ),
    ],
)
def test_markup_leaves_ordinary_text_and_keeps_blank_lines(value, html):
    assert traveler._rich(value) == html


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('title = "unterminated', "Unterminated string"),
        (PLAN.replace('tool = "internal-mill-id"', 'tool = "missing"'), "unknown tool"),
        (PLAN.replace("rpm = 1200", "rpm = true"), "expected a positive integer"),
        (PLAN.replace('title = "Bracket <trial>"', ""), "plan.title"),
        (
            PLAN.replace(
                'description = "6 mm end mill"',
                'name = ""\ndescription = "6 mm end mill"',
            ),
            "tools[1].name",
        ),
        (
            PLAN
            + SECOND_SETUP.replace(
                '"Hole <A>", "12.50", "-3.25"', '"Hole <A>", "12.50"'
            ),
            "rows matching the columns",
        ),
        (
            PLAN
            + SECOND_SETUP.replace('columns = ["Feature", "X", "Y"]', "columns = []"),
            "column names",
        ),
    ],
)
def test_bad_input_has_useful_error_without_output(tmp_path, text, message):
    result, out = run_cli(tmp_path, text)
    assert result.returncode == 2
    assert message in result.stderr
    assert "Traceback" not in result.stderr
    assert not out.exists()


def test_setup_zero_prints_one_row_per_axis_in_xyz_order(tmp_path):
    text = PLAN.replace(
        'datum = "Top face; left end"',
        'zero = { z = "the top <face>", offset = "G54", x = "the left end" }\n'
        'datum = "Top face; left end"',
    )
    result, out = run_cli(tmp_path, text, "--profile", stock_free_profile(tmp_path))
    assert result.returncode == 0, result.stderr
    parts = OperatorText(out.read_text(encoding="utf-8")).parts
    zero = parts[parts.index("Zero:") : parts.index("Datum:")]
    assert zero == [
        "Zero:",
        "G54",
        "Zero at",
        "X0",
        "the left end",
        "Z0",
        "the top <face>",
    ]
    assert ".zero {" in out.read_text(encoding="utf-8")


def test_setup_zero_defaults_its_heading_and_binds_markup(tmp_path):
    text = (
        PLAN.replace(
            'datum = "Top face; left end"',
            'zero = { y = "the fixed jaw, `{{process.lift_mm}}` up" }',
        )
        + "\n[parameters]\nlift_mm = 2.5\n"
    )
    result, out = run_cli(tmp_path, text, "--profile", stock_free_profile(tmp_path))
    assert result.returncode == 0, result.stderr
    html = out.read_text(encoding="utf-8")
    assert '<th scope="col">Axis</th>' in html
    assert "<td>Y0</td><td>the fixed jaw, <code>2.5</code> up</td>" in html
    assert "code {" in html
    assert "Datum:" not in html


def test_sheet_without_zero_carries_no_zero_style(tmp_path):
    result, out = run_cli(tmp_path, PLAN, "--profile", stock_free_profile(tmp_path))
    assert result.returncode == 0, result.stderr
    assert ".zero" not in out.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("zero", "message"),
    [
        ('zero = { offset = "G54" }', "expected at least one of x, y, z"),
        ('zero = { x = "" }', "zero.x: expected a nonempty string"),
        ('zero = { a = "end" }', "zero: unknown field"),
        ('zero = "the left end"', "zero: expected a table"),
    ],
)
def test_setup_zero_refuses_malformed_tables(tmp_path, zero, message):
    text = PLAN.replace('datum = "Top face; left end"', zero)
    result, out = run_cli(tmp_path, text, "--profile", stock_free_profile(tmp_path))
    assert result.returncode == 2
    assert message in result.stderr
    assert not out.exists()


@pytest.mark.parametrize("quantity", ["0", "-1", "1.5", "2.0", "true"])
def test_pro_rejects_invalid_quantity(tmp_path, quantity):
    text = PLAN + f"\n[parameters]\nquantity = {quantity}\n"
    result, out = run_cli(tmp_path, text, "--profile", "pro")
    assert result.returncode == 2
    assert "parameters.quantity: expected a positive integer" in result.stderr
    assert "Traceback" not in result.stderr
    assert not out.exists()


def test_literal_plan_accepts_positive_integer_quantity(tmp_path):
    text = (
        PLAN.replace(
            'stock = "20 × 10 × 40 mm"',
            'stock = "{{process.quantity}} blanks, 20 × 10 × 40 mm"',
        )
        + "\n[parameters]\nquantity = 2\n"
    )
    result, out = run_cli(tmp_path, text, "--profile", stock_free_profile(tmp_path))
    assert result.returncode == 0, result.stderr
    assert "2 blanks, 20 × 10 × 40 mm" in out.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "parameter",
    [
        "blank_length_in",
        "blank_width_in",
        "blank_thickness_in",
    ],
)
@pytest.mark.parametrize("value", ["0", "-1"])
def test_pro_rejects_nonpositive_dimensions(tmp_path, parameter, value):
    text = PLAN + f"\n[parameters]\n{parameter} = {value}\n"
    result, out = run_cli(tmp_path, text, "--profile", "pro")
    assert result.returncode == 2
    assert f"parameters.{parameter}: expected a positive number" in result.stderr
    assert "Traceback" not in result.stderr
    assert not out.exists()


@pytest.mark.parametrize("output_kind", ["input", "hardlink"])
def test_output_cannot_replace_input_plan(tmp_path, output_kind):
    plan = tmp_path / "plan.toml"
    plan.write_text(PLAN, encoding="utf-8")
    out = plan
    if output_kind == "hardlink":
        out = tmp_path / "alias.html"
        out.hardlink_to(plan)
    result = subprocess.run(
        ["prechips", "traveler", str(plan), "--out", str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "output must not overwrite the input plan" in result.stderr
    assert plan.read_text(encoding="utf-8") == PLAN
    assert out.read_text(encoding="utf-8") == PLAN


def with_diagram(text, file="diagrams/setup.svg", alt="Vise & stock <side view>"):
    return text.replace(
        'machine = "Manual mill"',
        f'machine = "Manual mill"\ndiagram = {{ file = "{file}", alt = "{alt}" }}',
    )


def test_stock_free_unillustrated_profile_does_not_read_unused_diagram(tmp_path):
    result, out = run_cli(
        tmp_path,
        with_diagram(PLAN, file="missing.svg"),
        "--profile",
        stock_free_profile(tmp_path),
    )
    assert result.returncode == 0, result.stderr
    assert "<img " not in out.read_text(encoding="utf-8")


def test_required_diagrams_embed_each_setup_before_operations(tmp_path):
    diagrams = tmp_path / "diagrams"
    diagrams.mkdir()
    # Each names its font, so it embeds byte for byte (one that names none is
    # given the sheet's: the next test).
    first = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="100%" font-family="Arial">'
        b"<text>First</text></svg>"
    )
    second = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100" font-family="Arial">'
        b"<text>Second</text></svg>"
    )
    (diagrams / "setup.svg").write_bytes(first)
    (diagrams / "drill.svg").write_bytes(second)
    text = with_diagram(PLAN) + with_diagram(
        SECOND_SETUP, file="diagrams/drill.svg", alt="Drill pattern"
    )
    result, out = run_cli(
        tmp_path, text, "--profile", stock_free_profile(tmp_path, diagrams=True)
    )
    assert result.returncode == 0, result.stderr
    html = out.read_text(encoding="utf-8")
    first_image = "data:image/svg+xml;base64," + base64.b64encode(first).decode("ascii")
    second_image = "data:image/svg+xml;base64," + base64.b64encode(second).decode(
        "ascii"
    )
    assert html.count("<img ") == 2
    assert html.index(first_image) < html.index("Face to thickness.")
    assert html.index("Setup 2 — Drill pattern") < html.index(second_image)
    assert html.index(second_image) < html.index("Locate the pattern.")
    assert 'alt="Vise &amp; stock &lt;side view&gt;"' in html
    assert "<svg" not in html
    # A setup picture stands beside the setup's facts, inside the heading,
    # and a page break may fall between it and the operations table.
    top = html.index('<div class="setup-heading pictured">')
    assert top < html.index("<dt>Holding:</dt>") < html.index(first_image)
    assert html.index(first_image) < html.index('<table class="operations">')
    # Codjiflo, prechips#604: a picture with no absolute width and height of
    # its own (a viewBox only, or "100%") has no natural size to stand beside
    # the facts at, so it spans the column below them; a sized one keeps its
    # own size.
    assert f'<figure class="setup-diagram" data-wide><img src="{first_image}"' in html
    assert f'<figure class="setup-diagram"><img src="{second_image}"' in html
    # An operation with no tool and no speed spans the Tool / settings column.
    assert '<td colspan="2"><div class="text">Locate the pattern.' in html
    assert '<td><div class="text">Face to thickness.' in html


def test_a_plain_picture_naming_no_real_font_prints_in_the_sheet_font(tmp_path):
    # No palette role, so only the font makes the picture be re-serialised.
    plain = '<svg xmlns="http://www.w3.org/2000/svg"{}><text>a</text></svg>'
    (tmp_path / "setup.svg").write_text(plain.format(""), encoding="utf-8")
    (tmp_path / "drill.svg").write_text(
        plain.format(' font-family="sans-serif"'), encoding="utf-8"
    )
    text = with_diagram(PLAN, file="setup.svg") + with_diagram(
        SECOND_SETUP, file="drill.svg", alt="Drill pattern"
    )
    result, out = run_cli(
        tmp_path, text, "--profile", stock_free_profile(tmp_path, diagrams=True)
    )
    assert result.returncode == 0, result.stderr
    pictures = re.findall(
        r'src="data:image/svg\+xml;base64,([^"]+)"', out.read_text(encoding="utf-8")
    )
    fonts = [
        ElementTree.fromstring(base64.b64decode(picture)).get("font-family")
        for picture in pictures
    ]
    assert fonts == [palette.FONT_FAMILY] * 2


def with_operation_diagram(text, file="op.svg"):
    return text.replace(
        'tool = "internal-mill-id"',
        f'tool = "internal-mill-id"\ndiagram = {{ file = "{file}", alt = "Op <view>" }}',
        1,
    )


def test_operation_diagram_prints_before_its_row_and_is_optional(tmp_path):
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><rect class="holes"/></svg>'
    (tmp_path / "setup.svg").write_text(svg.replace("holes", "x"), encoding="utf-8")
    (tmp_path / "op.svg").write_text(svg, encoding="utf-8")
    required = stock_free_profile(tmp_path, diagrams=True)
    text = with_operation_diagram(with_diagram(PLAN, file="setup.svg"))
    result, out = run_cli(tmp_path, text, "--profile", required)
    assert result.returncode == 0, result.stderr
    html = out.read_text(encoding="utf-8")
    setup_figure = html.index('alt="Vise &amp; stock &lt;side view&gt;"')
    group = html.index(
        '<tbody class="op-group"><tr class="op-diagram"><td colspan="3">'
        '<figure class="setup-diagram op-picture">'
    )
    group_end = html.index("</tbody>", group)
    # The picture and its operation's row cannot print apart.
    assert (
        setup_figure < group < html.index('<td class="op-number">10</td>') < group_end
    )
    assert ".op-group" in html[html.index("<style>") : html.index("</style>")]
    # Setup pictures still count apart from operation pictures.
    assert html.count('class="setup-diagram"') == 1
    assert 'alt="Op &lt;view&gt;"' in html
    assert "Picture key: hole" in html  # The operation picture's roles count.
    # No empty row group sits between the header and a first-op group, or
    # after a last-op group.
    empty = re.compile(r"<tbody[^>]*>\s*</tbody>")
    assert not empty.search(html)
    assert '</thead>\n<tbody class="op-group">' in html
    # Between plain rows, the group closes the plain tbody and reopens one.
    middle = PLAN.replace(
        "[[setups.operations]]",
        '[[setups.operations]]\ninstruction = "Before."\n\n[[setups.operations]]',
        1,
    )
    middle += '\n[[setups.operations]]\ninstruction = "After."\n'
    middle = with_operation_diagram(with_diagram(middle, file="setup.svg"))
    result, out = run_cli(tmp_path, middle, "--profile", required)
    assert result.returncode == 0, result.stderr
    html = out.read_text(encoding="utf-8")
    assert not empty.search(html)
    assert '</td></tr>\n</tbody><tbody class="op-group">' in html
    assert '</tbody>\n<tbody><tr><td class="op-number">30</td>' in html
    # The profile requires the setup picture only; an operation picture
    # cannot stand in for it.
    result, out = run_cli(tmp_path, with_operation_diagram(PLAN), "--profile", required)
    assert result.returncode == 2
    assert "'Face stock'.diagram: required" in result.stderr
    # A broken operation picture is refused by its op; pro never opens it.
    missing = with_operation_diagram(with_diagram(PLAN, file="setup.svg"), "no.svg")
    result, out = run_cli(tmp_path, missing, "--profile", required)
    assert result.returncode == 2
    assert "setup 1 (Face stock), Op 10 diagram: cannot use SVG" in result.stderr
    result, out = run_cli(tmp_path, missing, "--profile", stock_free_profile(tmp_path))
    assert result.returncode == 0, result.stderr
    assert "<img " not in out.read_text(encoding="utf-8")


def test_authored_diagram_keeps_its_own_classes_and_markers(tmp_path):
    diagrams = tmp_path / "diagrams"
    diagrams.mkdir()
    (diagrams / "setup.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<defs><marker id="arr"><path d="M0 0L4 2L0 4z"/></marker>'
        '<marker id="prechips-arr"><path d="M0 0L5 2L0 4z"/></marker>'
        '<g id="cut"/></defs>'
        '<rect class="st0" width="4" height="4"/>'
        '<rect class="st0 clamp" width="4" height="4"/>'
        '<rect class="part-removed" width="4" height="4"/></svg>',
        encoding="utf-8",
    )
    result, out = run_cli(
        tmp_path,
        with_diagram(PLAN),
        "--profile",
        stock_free_profile(tmp_path, diagrams=True),
    )
    assert result.returncode == 0, result.stderr
    html = out.read_text(encoding="utf-8")
    images = re.findall(r'src="data:image/svg\+xml;base64,([^"]+)"', html)
    picture = next(
        ElementTree.fromstring(base64.b64decode(image))
        for image in images
        if b"st0" in base64.b64decode(image)
    )
    svg = "{http://www.w3.org/2000/svg}"
    rects = {rect.get("class"): rect for rect in picture.iter(f"{svg}rect")}
    assert rects["st0"].get("fill") is None
    assert rects["st0 clamp"].get("fill") is not None
    # The author's own ids stay theirs; the palette's paint servers sit beside,
    # and one the picture already carries is not added again.
    ids = [element.get("id") for element in picture.iter() if element.get("id")]
    assert len(ids) == len(set(ids))
    by_id = {element.get("id"): element for element in picture.iter()}
    assert by_id["arr"].find(f"{svg}path").get("d") == "M0 0L4 2L0 4z"
    assert by_id["prechips-arr"].find(f"{svg}path").get("d") == "M0 0L5 2L0 4z"
    assert by_id["cut"].tag == f"{svg}g"
    fill = rects["part-removed"].get("fill")
    assert by_id[fill[5:-1]].tag == f"{svg}pattern"


@pytest.mark.parametrize("asset", [None, "missing.svg", "invalid.svg"])
def test_required_diagrams_need_usable_asset_for_named_setup(tmp_path, asset):
    (tmp_path / "invalid.svg").write_text("<html/>", encoding="utf-8")
    text = PLAN if asset is None else with_diagram(PLAN, file=asset)
    result, out = run_cli(
        tmp_path, text, "--profile", stock_free_profile(tmp_path, diagrams=True)
    )
    assert result.returncode == 2
    assert "Face stock" in result.stderr
    assert "diagram" in result.stderr
    assert "Traceback" not in result.stderr
    assert not out.exists()


def test_custom_optional_diagrams_and_plan_relative_paths(tmp_path):
    profile = tmp_path / "optional.toml"
    profile.write_text(
        'name = "Optional pictures"\nfeatures = ["setup_diagrams"]\nenforce = []\n',
        encoding="utf-8",
    )
    result, out = run_cli(tmp_path, PLAN, "--profile", str(profile))
    assert result.returncode == 0, result.stderr
    assert "<img " not in out.read_text(encoding="utf-8")
    diagrams = tmp_path / "diagrams"
    diagrams.mkdir()
    (diagrams / "setup.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8"
    )
    result, out = run_cli(tmp_path, with_diagram(PLAN), "--profile", str(profile))
    assert result.returncode == 0, result.stderr
    assert "<img " in out.read_text(encoding="utf-8")
    out.unlink()
    result, out = run_cli(
        tmp_path, with_diagram(PLAN, file="missing.svg"), "--profile", str(profile)
    )
    assert result.returncode == 2
    assert "Face stock" in result.stderr
    assert not out.exists()


@pytest.mark.parametrize("input_kind", ["profile", "diagram", "op-diagram"])
@pytest.mark.parametrize("output_kind", ["input", "hardlink"])
def test_output_cannot_replace_profile_or_used_diagram(
    tmp_path, input_kind, output_kind
):
    profile = stock_free_profile(tmp_path, diagrams=True)
    diagram = tmp_path / "setup.svg"
    diagram.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")
    (tmp_path / "op.svg").write_bytes(diagram.read_bytes())
    plan = tmp_path / "plan.toml"
    plan.write_text(
        with_operation_diagram(with_diagram(PLAN, file="setup.svg")), encoding="utf-8"
    )
    source = {
        "profile": tmp_path / "rendering.toml",
        "diagram": diagram,
        "op-diagram": tmp_path / "op.svg",
    }[input_kind]
    before = source.read_bytes()
    out = source
    if output_kind == "hardlink":
        out = tmp_path / "alias.html"
        out.hardlink_to(source)
    result = subprocess.run(
        [
            "prechips",
            "traveler",
            str(plan),
            "--out",
            str(out),
            "--profile",
            profile,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "output must not overwrite" in result.stderr
    assert source.read_bytes() == before
    assert out.read_bytes() == before


TURNING_PLAN = (
    PLAN.replace(
        'material = "Aluminium"', 'material = "Steel"\nturning_material = "steel_1018"'
    )
    .replace('machine_kind = "other"', 'machine_kind = "lathe"')
    .replace(
        'holding = "Vise on parallels"',
        'turning_support = { kind = "chuck_only", chuck_z_mm = 0.0 }',
    )
    .replace(
        'tool = "internal-mill-id"',
        'cut_kind = "longitudinal_turning"\ntool = "internal-mill-id"',
    )
    + """
[[setups.operations.turning_cuts]]
name = "Body finish"
phase = "finish"
start_z_mm = 1.0
end_z_mm = 2.0
kept_start_z_mm = 1.0
kept_end_z_mm = 2.0
start_diameter_mm = 20.1
end_diameter_mm = 20.0
max_radial_doc_mm = 0.05
feed_mm_rev = 0.05
minimum_diameter_mm = 20.0
"""
)


@pytest.fixture
def run_turning_cli(capsys):
    from prechips.cli import main

    def invoke(tmp_path, text, *options):
        plan = tmp_path / "plan.toml"
        out = tmp_path / "out" / "traveler.html"
        plan.write_text(text, encoding="utf-8")
        args = ["traveler", str(plan), "--out", str(out), *options]
        returncode = main(args)
        captured = capsys.readouterr()
        return (
            subprocess.CompletedProcess(args, returncode, captured.out, captured.err),
            out,
        )

    return invoke


@pytest.mark.parametrize("profile", ["pro", "hobby"])
def test_builtin_profiles_enforce_turning_before_output(tmp_path, profile):
    text = TURNING_PLAN + "max_deflection_mm = 1e-20\n"
    result, out = run_cli(
        tmp_path,
        text,
        "--profile",
        profile,
        "--disable-check",
        "stock_fit",
        "--disable-check",
        "setup_diagrams",
    )
    assert result.returncode == 2
    assert "turning_deflection" in result.stderr
    assert "Body finish" in result.stderr
    assert "--disable-check turning_deflection" in result.stderr
    assert "Traceback" not in result.stderr
    assert not out.parent.exists()


@pytest.mark.parametrize("profile", ["pro", "hobby"])
def test_repeatable_disable_check_includes_existing_checks_without_sheet_warnings(
    tmp_path, profile, run_turning_cli
):
    # No CAD, diagrams or machine classification: every opt-out must take effect.
    text = PLAN.replace('machine_kind = "other"\n', "")
    result, out = run_turning_cli(
        tmp_path,
        text,
        "--profile",
        profile,
        "--disable-check",
        "stock_fit",
        "--disable-check",
        "setup_diagrams",
        "--disable-check",
        "turning_deflection",
        *OLDER_CHECKS_ONLY,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    html = out.read_text(encoding="utf-8").lower()
    for internal in ("turning_deflection", "disabled", "warning", "certificate"):
        assert internal not in html


def turning_profile(tmp_path):
    directory = tmp_path / "profiles"
    directory.mkdir()
    config = directory / "limits.toml"
    config.write_text("[limits]\nfinish_mm = 1e-20\n", encoding="utf-8")
    profile = directory / "turning.toml"
    profile.write_text(
        'name = "Turning"\nfeatures = []\nenforce = ["turning_deflection"]\n'
        'turning_config = "limits.toml"\n',
        encoding="utf-8",
    )
    return profile, config


def test_profile_relative_partial_turning_config_and_cli_override(
    tmp_path, run_turning_cli
):
    profile, _ = turning_profile(tmp_path)
    result, out = run_turning_cli(tmp_path, TURNING_PLAN, "--profile", str(profile))
    assert result.returncode == 2
    assert "turning_deflection" in result.stderr
    assert not out.exists()
    override = tmp_path / "override.toml"
    override.write_text("[limits]\nfinish_mm = 0.005\n", encoding="utf-8")
    result, out = run_turning_cli(
        tmp_path,
        TURNING_PLAN,
        "--profile",
        str(profile),
        "--turning-config",
        str(override),
    )
    assert result.returncode == 0, result.stderr
    html = out.read_text(encoding="utf-8")
    assert "turning_deflection" not in html
    assert "Body finish" not in html
    assert "certificate" not in html.lower()


@pytest.mark.parametrize(
    "source_kind", ["profile_config", "cli_config", "default_config"]
)
@pytest.mark.parametrize("alias", ["direct", "hardlink"])
def test_output_cannot_replace_active_turning_config(
    tmp_path, source_kind, alias, monkeypatch, capsys
):
    from prechips.cli import main
    from prechips.turning import DEFAULT_CONFIG

    profile, config = turning_profile(tmp_path)
    options = ["--profile", str(profile)]
    source = config
    if source_kind == "cli_config":
        source = tmp_path / "override.toml"
        source.write_text("[limits]\nfinish_mm = 0.005\n", encoding="utf-8")
        options += ["--turning-config", str(source)]
    elif source_kind == "default_config":
        source = tmp_path / "default-turning.toml"
        source.write_bytes(DEFAULT_CONFIG.read_bytes())
        monkeypatch.setattr("prechips.cli.DEFAULT_CONFIG", source)
        monkeypatch.setattr("prechips.turning.DEFAULT_CONFIG", source)
    before = source.read_bytes()
    output = source
    if alias == "hardlink":
        output = tmp_path / "alias.html"
        output.hardlink_to(source)
    plan = tmp_path / "plan.toml"
    plan.write_text(TURNING_PLAN, encoding="utf-8")
    assert main(["traveler", str(plan), "--out", str(output), *options]) == 2
    assert "output must not overwrite" in capsys.readouterr().err
    assert source.read_bytes() == before
    assert output.read_bytes() == before


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('machine_kind = "lathe"', 'machine_kind = "mill"', "machine_kind"),
        ('cut_kind = "longitudinal_turning"', 'cut_kind = "knurling"', "cut_kind"),
        ('phase = "finish"', 'phase = "polish"', "phase"),
        ('kind = "chuck_only"', 'kind = "steady"', "kind"),
        (
            'cut_kind = "longitudinal_turning"',
            'cut_kind = "longitudinal_turning"\nturning_step = { length_mm = 0 }',
            "turning_step.length_mm: expected a positive number",
        ),
        (
            'cut_kind = "longitudinal_turning"',
            (
                'cut_kind = "longitudinal_turning"\n'
                f"turning_step = {{ length_mm = 1{'0' * 400}, load_diameter_mm = 6 }}"
            ),
            "turning_step.length_mm: expected a positive number",
        ),
        (
            'cut_kind = "longitudinal_turning"',
            (
                'cut_kind = "longitudinal_turning"\n'
                "turning_step = { length_mm = 0.02, load_diameter_mm = 6 }"
            ),
            "turning_step.length_mm: rounds down to 0 in at three places",
        ),
        (
            'cut_kind = "longitudinal_turning"',
            (
                'cut_kind = "longitudinal_turning"\n'
                "turning_step = { length_mm = 1e307, load_diameter_mm = 6 }"
            ),
            "turning_step.length_mm: expected a positive number",
        ),
    ],
)
def test_turning_schema_enums_apply_even_when_check_is_disabled(
    tmp_path, old, new, message, run_turning_cli
):
    result, out = run_turning_cli(
        tmp_path,
        TURNING_PLAN.replace(old, new),
        "--profile",
        stock_free_profile(tmp_path),
    )
    assert result.returncode == 2
    assert message in result.stderr
    assert "Traceback" not in result.stderr
    assert not out.exists()


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('machine_kind = "lathe"\n', "", "machine_kind"),
        ('cut_kind = "longitudinal_turning"\n', "", "cut_kind"),
        ('turning_material = "steel_1018"\n', "", "turning_material"),
        (
            'turning_material = "steel_1018"',
            'turning_material = "unlisted"',
            "unlisted",
        ),
        (
            'turning_support = { kind = "chuck_only", chuck_z_mm = 0.0 }\n',
            "",
            "turning_support",
        ),
        ("\n[[setups.operations.turning_cuts]]", "", "turning_cuts"),
    ],
)
def test_missing_applicable_turning_data_fails_without_output(
    tmp_path, old, new, message, run_turning_cli
):
    profile, config = turning_profile(tmp_path)
    config.write_text("[limits]\nfinish_mm = 0.005\n", encoding="utf-8")
    if message == "turning_cuts":
        text = TURNING_PLAN.split(old)[0]
    else:
        text = TURNING_PLAN.replace(old, new)
    result, out = run_turning_cli(tmp_path, text, "--profile", str(profile))
    assert result.returncode == 2
    assert message in result.stderr
    assert "Traceback" not in result.stderr
    assert not out.parent.exists()


def test_turning_failure_preserves_previous_output(tmp_path, run_turning_cli):
    profile, _ = turning_profile(tmp_path)
    out = tmp_path / "out" / "traveler.html"
    out.parent.mkdir()
    out.write_bytes(b"Previous traveler")
    result, out = run_turning_cli(tmp_path, TURNING_PLAN, "--profile", str(profile))
    assert result.returncode == 2
    assert "turning_deflection" in result.stderr
    assert out.read_bytes() == b"Previous traveler"


@pytest.mark.parametrize("profile", ["pro", "hobby"])
def test_default_turning_pass_is_silent_on_sheet(tmp_path, profile, run_turning_cli):
    result, out = run_turning_cli(
        tmp_path,
        TURNING_PLAN,
        "--profile",
        profile,
        "--disable-check",
        "stock_fit",
        "--disable-check",
        "setup_diagrams",
        *OLDER_CHECKS_ONLY,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    html = out.read_text(encoding="utf-8")
    assert "turning_deflection" not in html
    assert "Body finish" not in html
    assert "certificate" not in html.lower()


def test_native_numeric_binding_preserves_out_of_range_feed_precision(
    tmp_path, run_turning_cli
):
    from prechips.traveler import load_plan

    profile, config = turning_profile(tmp_path)
    config.write_text("[limits]\nfinish_mm = 0.005\n", encoding="utf-8")
    # A default text binding rounds this to the valid 0.0254 mm/rev endpoint.
    # Analysis must retain the actual below-table number and refuse it.
    feed = 0.025399999999999997
    text = TURNING_PLAN.replace(
        "[[tools]]", f"[parameters]\ncut_feed = {feed!r}\n\n[[tools]]", 1
    ).replace("feed_mm_rev = 0.05", 'feed_mm_rev = "{{process.cut_feed}}"')
    result, out = run_turning_cli(tmp_path, text, "--profile", str(profile))
    assert result.returncode == 2
    assert "outside configured feed-factor table" in result.stderr
    assert "no extrapolation" in result.stderr
    assert "Traceback" not in result.stderr
    assert not out.exists()
    loaded = load_plan(tmp_path / "plan.toml")
    cut = loaded.data["setups"][0]["operations"][0]["turning_cuts"][0]
    assert cut["feed_mm_rev"] == feed


@pytest.mark.parametrize("machine_kind", ["lathe", "other"])
def test_explicitly_out_of_scope_operations_need_no_turning_inputs(
    tmp_path, machine_kind, run_turning_cli
):
    profile, _ = turning_profile(tmp_path)
    text = PLAN.replace('machine_kind = "other"', f'machine_kind = "{machine_kind}"')
    if machine_kind == "lathe":
        text = text.replace(
            'tool = "internal-mill-id"',
            'cut_kind = "other"\ntool = "internal-mill-id"',
        )
    result, out = run_turning_cli(tmp_path, text, "--profile", str(profile))
    assert result.returncode == 0, result.stderr
    assert "turning_deflection" not in out.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("cut_kind", "cut_toml", "op_support"),
    [
        (
            "parting",
            (
                'name = "Part off"\nphase = "rough"\ncut_z_mm = 10.0\n'
                "start_diameter_mm = 12.7\nfeed_mm_rev = 0.0254\n"
                "blade_width_mm = 1.5875\nblade_stickout_mm = 10.0\n"
                'blade_height_mm = 12.7\nblade_material = "steel"\n'
            ),
            'turning_support = { kind = "chuck_only", chuck_z_mm = 0.0 }\n',
        ),
        (
            "grooving",
            (
                'name = "Relief"\nphase = "rough"\ncut_z_mm = 10.0\n'
                "start_diameter_mm = 12.7\nend_diameter_mm = 9.0\n"
                "feed_mm_rev = 0.0254\nblade_width_mm = 1.5875\nblade_stickout_mm = 5.0\n"
            ),
            "",
        ),
        (
            "boring",
            (
                'name = "Bore"\nphase = "finish"\nstart_diameter_mm = 16.0\n'
                "end_diameter_mm = 18.0\nbore_depth_mm = 25.0\nbar_diameter_mm = 12.7\n"
                'bar_stickout_mm = 38.0\nbar_material = "carbide"\n'
                "max_radial_doc_mm = 0.1\nfeed_mm_rev = 0.0508\n"
            ),
            "",
        ),
        (
            "facing",
            (
                'name = "Face"\nphase = "rough"\ncut_z_mm = 12.7\n'
                "start_diameter_mm = 12.7\nmax_axial_doc_mm = 0.5\nfeed_mm_rev = 0.1016\n"
            ),
            "",
        ),
        (
            "threading",
            (
                'name = "Thread"\nphase = "rough"\nstart_z_mm = 20.0\nend_z_mm = 5.0\n'
                "major_diameter_mm = 10.0\npitch_mm = 1.5\nmax_pass_depth_mm = 0.15\n"
            ),
            "",
        ),
    ],
)
def test_cli_accepts_new_turning_cut_kinds_silently(
    tmp_path, cut_kind, cut_toml, op_support, run_turning_cli
):
    profile, config = turning_profile(tmp_path)
    config.write_text("[limits]\nfinish_mm = 0.005\n", encoding="utf-8")
    base = TURNING_PLAN.split("\n[[setups.operations.turning_cuts]]")[0]
    text = (
        base.replace(
            'cut_kind = "longitudinal_turning"',
            f'cut_kind = "{cut_kind}"\n{op_support}'.rstrip(),
        )
        + f"\n[[setups.operations.turning_cuts]]\n{cut_toml}"
    )
    result, out = run_turning_cli(tmp_path, text, "--profile", str(profile))
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert "turning_deflection" not in out.read_text(encoding="utf-8")


def test_cli_rejects_invalid_boring_and_parting_enums_when_check_disabled(
    tmp_path, run_turning_cli
):
    base = TURNING_PLAN.split("\n[[setups.operations.turning_cuts]]")[0]
    bad_bore = (
        base.replace('cut_kind = "longitudinal_turning"', 'cut_kind = "boring"')
        + '\n[[setups.operations.turning_cuts]]\nname = "Bore"\nphase = "rough"\n'
        'bar_material = "titanium"\n'
    )
    result, out = run_turning_cli(
        tmp_path, bad_bore, "--profile", stock_free_profile(tmp_path)
    )
    assert result.returncode == 2
    assert "bar_material" in result.stderr
    assert not out.exists()

    wrong_field = (
        base.replace('cut_kind = "longitudinal_turning"', 'cut_kind = "facing"')
        + '\n[[setups.operations.turning_cuts]]\nname = "Face"\nphase = "rough"\n'
        "blade_width_mm = 1.5\n"
    )
    result, out = run_turning_cli(
        tmp_path, wrong_field, "--profile", stock_free_profile(tmp_path)
    )
    assert result.returncode == 2
    assert "unknown field(s): blade_width_mm" in result.stderr
    assert not out.exists()


def test_operation_turning_support_binds_native_precision(tmp_path, run_turning_cli):
    from prechips.traveler import load_plan

    profile, config = turning_profile(tmp_path)
    config.write_text("[limits]\nfinish_mm = 0.005\n", encoding="utf-8")
    chuck_z = -0.123456789
    base = TURNING_PLAN.split("\n[[setups.operations.turning_cuts]]")[0]
    text = (
        base.replace(
            "[[tools]]", f"[parameters]\nchuck_z = {chuck_z!r}\n\n[[tools]]", 1
        )
        .replace(
            'turning_support = { kind = "chuck_only", chuck_z_mm = 0.0 }',
            'turning_support = { kind = "tailstock", chuck_z_mm = 0.0, centre_z_mm = 60.0 }',
        )
        .replace(
            'cut_kind = "longitudinal_turning"',
            'cut_kind = "parting"\n'
            'turning_support = { kind = "chuck_only", chuck_z_mm = "{{process.chuck_z}}" }',
        )
        + '\n[[setups.operations.turning_cuts]]\nname = "Part off"\nphase = "rough"\n'
        "cut_z_mm = 10.0\nstart_diameter_mm = 12.7\nfeed_mm_rev = 0.0254\n"
        "blade_width_mm = 1.5875\nblade_stickout_mm = 10.0\n"
    )
    result, out = run_turning_cli(tmp_path, text, "--profile", str(profile))
    assert result.returncode == 0, result.stderr
    assert out.exists()
    loaded = load_plan(tmp_path / "plan.toml")
    assert (
        loaded.data["setups"][0]["operations"][0]["turning_support"]["chuck_z_mm"]
        == chuck_z
    )


def test_leading_follower_cli_native_binding_and_schema_rejections(
    tmp_path, run_turning_cli
):
    from prechips.traveler import load_plan

    profile, config = turning_profile(tmp_path)
    config.write_text("[limits]\nfinish_mm = 0.005\n", encoding="utf-8")
    disengage_z = 20.123456789
    base = TURNING_PLAN.split("\n[[setups.operations.turning_cuts]]")[0]
    text = (
        base.replace(
            "[[tools]]",
            f"[parameters]\ndisengage_z = {disengage_z!r}\n\n[[tools]]",
            1,
        ).replace(
            'turning_support = { kind = "chuck_only", chuck_z_mm = 0.0 }',
            'turning_support = { kind = "follower", side = "leading", '
            "chuck_z_mm = 0.0, centre_z_mm = 100.0, "
            'disengage_z_mm = "{{process.disengage_z}}", '
            "offset_mm = 8.0, pad_width_mm = 4.0 }",
        )
        + '\n[[setups.operations.turning_cuts]]\nname = "Body"\nphase = "rough"\n'
        "start_z_mm = 90.0\nend_z_mm = 20.123456789\n"
        "kept_start_z_mm = 90.0\nkept_end_z_mm = 20.123456789\n"
        "start_diameter_mm = 10.5\nend_diameter_mm = 10.0\n"
        "max_radial_doc_mm = 0.25\nfeed_mm_rev = 0.10\nminimum_diameter_mm = 10.0\n"
    )
    result, out = run_turning_cli(tmp_path, text, "--profile", str(profile))
    assert result.returncode == 0, result.stderr
    assert out.exists()
    loaded = load_plan(tmp_path / "plan.toml")
    assert loaded.data["setups"][0]["turning_support"]["disengage_z_mm"] == disengage_z

    # Invalid side or mismatched engage/disengage fields refuse even with check disabled.
    disabled = stock_free_profile(tmp_path)
    bad_cases = (
        (
            (
                '{ kind = "follower", side = "front", chuck_z_mm = 0.0, '
                "centre_z_mm = 100.0, disengage_z_mm = 20.0, offset_mm = 8.0, pad_width_mm = 4.0 }"
            ),
            "expected leading or trailing",
        ),
        (
            '{ kind = "chuck_only", chuck_z_mm = 0.0, side = "leading" }',
            "unknown field(s): side",
        ),
        (
            (
                '{ kind = "follower", side = "leading", chuck_z_mm = 0.0, '
                "centre_z_mm = 100.0, engage_z_mm = 40.0, offset_mm = 8.0, pad_width_mm = 4.0 }"
            ),
            "unknown field(s): engage_z_mm",
        ),
        (
            (
                '{ kind = "follower", chuck_z_mm = 0.0, centre_z_mm = 100.0, '
                "disengage_z_mm = 20.0, offset_mm = 8.0, pad_width_mm = 4.0 }"
            ),
            "unknown field(s): disengage_z_mm",
        ),
    )
    for index, (bad_support, expected) in enumerate(bad_cases):
        bad_dir = tmp_path / f"bad-{index}"
        bad_dir.mkdir()
        bad_text = TURNING_PLAN.replace(
            'turning_support = { kind = "chuck_only", chuck_z_mm = 0.0 }',
            f"turning_support = {bad_support}",
        )
        res, bad_out = run_turning_cli(bad_dir, bad_text, "--profile", disabled)
        assert res.returncode == 2
        assert expected in res.stderr
        assert not bad_out.exists()


def test_facing_follower_cli_operation_override_binds_native_precision(
    tmp_path, run_turning_cli
):
    from prechips.traveler import load_plan

    profile, config = turning_profile(tmp_path)
    config.write_text("[facing]\nfinish_mm = 0.025\n", encoding="utf-8")
    shoulder_z = 106.681234567
    base = TURNING_PLAN.split("\n[[setups.operations.turning_cuts]]")[0]
    text = (
        base.replace(
            "[[tools]]",
            f"[parameters]\nshoulder_z = {shoulder_z!r}\n\n[[tools]]",
            1,
        )
        .replace(
            'turning_support = { kind = "chuck_only", chuck_z_mm = 0.0 }',
            'turning_support = { kind = "tailstock", chuck_z_mm = 0.0, centre_z_mm = 245.0 }',
        )
        .replace(
            'cut_kind = "longitudinal_turning"',
            'cut_kind = "facing"\n'
            'turning_support = { kind = "follower", side = "leading", '
            "chuck_z_mm = 0.0, centre_z_mm = 245.0, "
            'disengage_z_mm = "{{process.shoulder_z}}", '
            "offset_mm = 8.0, pad_width_mm = 4.0 }",
        )
        + '\n[[setups.operations.turning_cuts]]\nname = "Shoulder"\nphase = "finish"\n'
        'cut_z_mm = "{{process.shoulder_z}}"\nstart_diameter_mm = 12.7\n'
        "end_diameter_mm = 7.9375\nmax_axial_doc_mm = 0.127\nfeed_mm_rev = 0.0508\n"
    )
    result, out = run_turning_cli(tmp_path, text, "--profile", str(profile))
    assert result.returncode == 0, result.stderr
    assert out.exists()
    loaded = load_plan(tmp_path / "plan.toml")
    op_support = loaded.data["setups"][0]["operations"][0]["turning_support"]
    assert op_support["disengage_z_mm"] == shoulder_z
    assert (
        loaded.data["setups"][0]["operations"][0]["turning_cuts"][0]["cut_z_mm"]
        == shoulder_z
    )
