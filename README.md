# Prechips

Prechips turns manual-machining process plans written in TOML into standalone printable HTML travelers. Drawing dimensions, tolerances, and feature locations bind to a CAD feature manifest exported in millimetres, while workholding, setup order, tooling, speeds, and feeds stay authored in the plan and shared shop files.

Plans, manifests, and shop files are typically authored by an AI agent, so built-in profiles expect complete structured declarations on every applicable setup and operation (or an explicit opt-out) and stop before writing output when a check fails or a field is missing. Passing checks add nothing to the sheet. Prechips validates declared inputs against shop records and handbook models; it does not certify setups or replace shop judgment.

## Output

Prechips ships two built-in profiles:

- `pro` (default) produces a compact shop sheet with tools, setups, speeds, feeds, coordinate tables, and inspection limits.
- `hobby` embeds setup diagrams as non-executable base64 SVG data-URI images drawn on one greyscale-safe palette (with a single legend per sheet) and uses optional detailed operation instructions in place of the compact text.

Both renders come from [`examples/demo-base-bar.toml`](https://github.com/pedropaulovc/prechips/blob/main/examples/demo-base-bar.toml).

<details open>
<summary>Pro traveler (header, tools, and Setups 1 to 3)</summary>

![Pro traveler rendered from examples/demo-base-bar.toml](https://raw.githubusercontent.com/pedropaulovc/prechips/main/assets/base-bar-pro.png)

</details>

<details open>
<summary>Hobby traveler (Setup 3 with an embedded SVG setup diagram and detailed instructions)</summary>

![Hobby traveler Setup 3 rendered from examples/demo-base-bar.toml](https://raw.githubusercontent.com/pedropaulovc/prechips/main/assets/base-bar-hobby.png)

</details>

## Quick start

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/) 0.14 or later (`[tool.uv] required-version`, enforced on every uv command in the repo). Prechips uses only the Python standard library at runtime.

```sh
uv sync --locked
uv run prechips traveler examples/demo-base-bar.toml --profile pro --out out/base-bar-pro.html
uv run prechips traveler examples/demo-base-bar.toml --profile hobby --out out/base-bar-hobby.html
```

Open either HTML file in a browser and print on Letter paper at 100% scale with browser headers and footers turned off. Every generated file is self-contained, with setup diagrams embedded as base64 SVG data-URI images, so it needs no web server, internet connection, or sibling asset files.

## How inputs fit together

| Input | Role |
| --- | --- |
| Process plan (`PLAN.toml`) | Job metadata, `[parameters]`, `[[tools]]`, `[[setups]]`, `[[setups.operations]]`, optional coordinate tables, and `{{cad.*}}`, `{{process.*}}`, `{{shop.*}}`, `{{fluid.*}}`, `{{setup.*}}`, and `{{op.*}}` tokens. Single parts bind `[cad]`; multi-part families bind `[[parts]]`. |
| CAD manifest (`.toml`, mm) | Drawing identity, general tolerances, and named model features read through an explicit adapter (`base_bar`, `flat_bar`, `drilled_block`, `turned_bush`, `turned_shaft`, `formed_blank`, `joined_hub`, plus demo-part adapters in [`src/prechips/`](https://github.com/pedropaulovc/prechips/tree/main/src/prechips)). No FreeCAD, STEP reader, or network access. |
| Shop data (`shop.toml` or directory) | Shared machines, workholding, gauges, bonds (`[bonds.<key>]`), shop limits, tools, cutting settings, cutting fluids, stock records, reusable head notes, optional inventory overlay, and `[standing]` instructions. A directory path merges all non-dot `*.toml` files and refuses duplicate keys. |
| Coefficient config ([`turning.toml`](https://github.com/pedropaulovc/prechips/blob/main/src/prechips/turning.toml)) | Editable Machinery's Handbook cutting-force, drill-thrust, beam-deflection, and drill-pecking tables for `aluminum`, `aluminum_6061`, `brass`, `bronze`, `steel_1018`, `steel_o1`, `stainless_304`, and `gray_iron`. Override any leaf with `--turning-config`. |

A minimal plan looks like this (real plans also declare the check fields required by the active profile):

```toml
title = "Spacer bush"
part = "{{cad.drawing_number}}"
revision = "{{cad.revision}}"
material = "360 brass"
stock = "1/2 in round bar"
shop = "shop.toml"

[cad]
file = "cad/spacer.toml"
adapter = "turned_bush"
part = "spacer"

[[tools]]
id = "turn"
name = "turning tool"
ref = "lathe-turn-rh"

[[setups]]
title = "Turn OD and bore"
machine = "PM-1127VF-LB"
machine_kind = "lathe"
holding = "3-jaw chuck, .750 in stick-out"
zero = { z = "the faced end" }

[[setups.operations]]
tool = "turn"
instruction = "Face to Z0 and turn OD to {{cad.outer_dia_min_in:.4f}}–{{cad.outer_dia_max_in:.4f}} in."
rpm = 1200
feed = "0.08 mm/rev"
```

Text fields support inline `**bold**`, `*italic*`, and `` `code` `` markup. Operations can use either plain `instruction` (with optional `instruction_detailed` for `hobby`) or structured `steps` / `steps_detailed` arrays of `{ kind = "action" | "check" | "stop", text = "..." }`. A setup's work zero goes in `zero = { offset, x, y, z }` (each optional, at least one axis), printed as a table with one row per axis above the `datum` prose. For complete field schemas, binding formatters, shop and inventory sections, and generated-diagram attributes, see [`AGENTS.md`](https://github.com/pedropaulovc/prechips/blob/main/AGENTS.md), the module docstrings in [`src/prechips/`](https://github.com/pedropaulovc/prechips/tree/main/src/prechips), and the working plans in [`examples/`](https://github.com/pedropaulovc/prechips/tree/main/examples).

Setups print as Setup 1, 2, … and operations as Op 10, 20, … in route order across the setups, so inserting or removing one renumbers every later one. Any setup or operation may carry a stable `id` (kebab-case such as `facing` or `face-bottom`, unique among the plan's setups or its operations, never printed), and any plan text or picture names it with `{{setup.ID}}` / `{{op.ID}}` (printed `Setup 2` / `Op 70`) or `{{setup.ID:d}}` / `{{op.ID:d}}` (printed `2` / `70`, for lists and ranges such as `Setups {{setup.a:d}}–{{setup.b:d}}` or `Ops {{op.face:d}}–{{op.drill:d}}`). Another plan's setup or operation is cited as `{{setup.NAME.ID}}` / `{{op.NAME.ID}}` once a `[plans]` table names that plan (`NAME = "../other/plan.toml"`, relative to this plan). An unknown id or a malformed token is refused. `load_plan(path).ref_numbers` gives `{"setup": ..., "op": ...}` (`ref_numbers(table)`, `setup_numbers(table)`, and `operation_numbers(table)` from a plan's raw TOML table), and the sheet carries each id unprinted as `data-setup="ID"` on the setup's `<section>` and `data-op="ID"` on the operation's number cell.

## CLI

```sh
# Render a traveler (default profile: pro)
uv run prechips traveler PLAN.toml --out out/traveler.html [--profile pro|hobby|FILE.toml]

# Disable one or more enforced checks (repeatable, prints no warning on the sheet)
uv run prechips traveler PLAN.toml --out out/traveler.html --disable-check lathe_holding

# Override turning/milling/drilling/pecking coefficients with a partial TOML file
uv run prechips traveler PLAN.toml --out out/traveler.html --turning-config shop-turning.toml

# Render a one-page placeholder pointing one member of a family plan to its shared sheet
uv run prechips traveler examples/demo-clamp-pair.toml \
  --placeholder front --shared-file clamp-pair-hobby.html --out out/clamp-front.html

# Print JSON listing every item a plan uses with its inventory status and setups
# (requires a shop that declares [sheet] inventory)
uv run prechips availability PLAN.toml

# Render a shop's [standing] instructions page as printable HTML; the optional
# identifier and revision print in its running header after the title
uv run prechips standing SHOP --out out/standing.html [--identifier ID] [--revision REV]
```

`--out` refuses to overwrite any active input file, including the plan, CAD manifests, shop or inventory files, custom profiles, diagrams, and turning config files.

## Profiles and checks

Custom profiles are TOML files declaring `name`, `features` (`setup_diagrams`, `detailed_instructions`), `enforce` (any subset of the check names; enforcing `setup_diagrams` or `diagram_clipping` also requires `setup_diagrams` in `features`), an optional `turning_config` path relative to the profile file, and optional `max_work_lines` / `max_check_lines` positive-integer printed line caps. See [`examples/comparison/profile.toml`](https://github.com/pedropaulovc/prechips/blob/main/examples/comparison/profile.toml) for a minimal example.

`pro` enforces every check except `setup_diagrams` and `diagram_clipping`; `hobby` enforces all 18. Any check can be turned off individually with `--disable-check <name>`.

| Check | What it checks |
| --- | --- |
| `setup_diagrams` | Every setup declares a diagram file that loads and renders (enforced by `hobby`, and available to custom profiles that enable `setup_diagrams` in `features`). |
| `stock_fit` | Declared blank dimensions cover the CAD envelope, sawn length, or developed blank. |
| `turning_deflection` | Static bending and rigidity screens for lathe cuts (`chuck_only`, `tailstock`, or trailing/leading `follower` rests): `longitudinal_turning` (uniform section and `turning_step`), `parting`, `grooving`, `boring` (steel/carbide bar L/D, bore clearance, and optional annular workpiece bending), `facing`, and external single-point `threading`. |
| `cutting_speeds` | Every tooled operation declares `speed_kind` (untooled operations omit `speed_kind` and `rpm`), and each `spindle` operation's `rpm` falls within its setup machine's `rpm_ranges` (shared settings calculate `rpm` from `sfm`, feeds, and lathe feed/thread-chart selections at load time). |
| `tool_sizing` | Cutter, drill, reamer, and tap-drill diameters and flute or reduced-shank reach against feature limits, or a reamer's size against a hole the drawing prints at that size with no band (`kind = "ref"`; twist drills always check flute length). |
| `indexing` | Dividing-head direct or plate hole-circle calculations and angular tolerance. |
| `gauge_capability` | Declared inspection instruments cover each measured feature's linear or angular band, relative/mate-offset width, one-sided bound (`min`/`max`), discrete leaf/pin sizes, or fixed GO/NO-GO attribute check; a `{ mate = "..." }` entry accepts a no-band hole or made-to-fit diameter by trying the mate it is tried on (`<feature>_tried_on` of every part in scope), with no gauge. |
| `lathe_holding` | Chuck grip range (including 4-jaw non-round stock, packing strips, split bushes, and mandrels), chuck through-bore clearance, unsupported stick-out (L/D), and step-turning load sections. |
| `vise_holding` | Vise opening, parallel clearance (flat or hex-corner seating), grip depth and fraction, centring or balance, and jaw-face rules for parts, plates, or fixtures. |
| `milling_deflection` | Static beam bending (cantilever, pinned span, solid seat, fixture-plate clamp/tab/bond holds, inline or via `bond.ref` to `[bonds.<key>]`; a vise-gripped plate's overhang past the jaws, propped by declared `supports`), drill thrust, maker chip-load limits, and tool flute-length or reduced-shank reach (`axial_doc_mm` and optional `depth_mm`; plunges and twist drills always check flute length). |
| `machine_capacity` | Axis travel, lathe swing (including rectangular diagonals and holders), lathe spindle bore clearance, spindle-to-table height, and tool-change clearance. |
| `drill_pecking` | Twist-drill L/D peck regime (none, chip-break, full retract), maximum peck step, and tool flute-length reach. |
| `turning_inserts` | Lathe insert matches its holder's ISO seat list and the operation's `turning_material` (its own, else its setup's, else the plan's). |
| `availability` | Used tools, holders, inserts, gauges, shop bonds (`beam.bond.ref`), cutting fluids, and stock exist and are recorded in the shop inventory; unused plan tools are refused. |
| `op_references` | `Op <N>` / `Setup <M>` cross-references (ranges, lists, picture references, and SVG title/alt openings) in plan prose and readable local SVG diagrams name existing operations, setups, and diagrams. |
| `drill_entry` | Verifies declared `drill_entry` mitigations (`spotted`, `flat`, `drilled_first`, `plugged`, `milled`, `accepted`, `flat_solid`), CAD manifest `drill_hazards` coverage, and entry preparation before twist drills in `seating = "hex_corner"` vise setups. |
| `work_lines` | Enforces optional `max_work_lines` and `max_check_lines` printed line limits configured in shop `[limits]` or a custom profile TOML (passes silently when unconfigured). |
| `diagram_clipping` | Pure-Python SVG check (enforced by `hobby`, requires `setup_diagrams` in `features`) catching missing picture extents, text clipping past `viewBox`, overlapping text labels, leader-on-text crossings, and stale per-diagram `clip_waivers`. |

## Examples

The demo plans (`examples/demo-*.toml`) use [`examples/shop.toml`](https://github.com/pedropaulovc/prechips/blob/main/examples/shop.toml) and manifests under [`examples/cad/`](https://github.com/pedropaulovc/prechips/tree/main/examples/cad):

| Plan | Demonstrates |
| --- | --- |
| [`demo-base-bar.toml`](https://github.com/pedropaulovc/prechips/blob/main/examples/demo-base-bar.toml) | Multi-setup milling on a flat bar with table straps, vise + jacks, slot cutter paths, and embedded SVG diagrams. |
| [`demo-end-bracket.toml`](https://github.com/pedropaulovc/prechips/blob/main/examples/demo-end-bracket.toml) | Two-up balanced vise clamping, opposing-face tapping with tape flags, and generated jig diagrams. |
| [`demo-carrier.toml`](https://github.com/pedropaulovc/prechips/blob/main/examples/demo-carrier.toml) | Table-clamped plate on 1-2-3 blocks, reamer test coupon, and relation inspection tables. |
| [`demo-arc-strap.toml`](https://github.com/pedropaulovc/prechips/blob/main/examples/demo-arc-strap.toml) | Fixture-plate edge clamping and bonded-blank outline milling (`beam.hold = "plate"`), the plate's overhang past the vise jaws on jacks (`beam.supports`). |
| [`demo-clamp-pair.toml`](https://github.com/pedropaulovc/prechips/blob/main/examples/demo-clamp-pair.toml) | Multi-part family plan (`[[parts]]`), shared setups, per-part setups, and `--placeholder` pointer sheets. |
| [`demo-turned-shaft.toml`](https://github.com/pedropaulovc/prechips/blob/main/examples/demo-turned-shaft.toml) | Lathe bar/blank turning with domed ends and generated lathe setup elevations. |
| [`demo-step-pin.toml`](https://github.com/pedropaulovc/prechips/blob/main/examples/demo-step-pin.toml) | Step turning a slender pin toward the chuck (`turning_step`). |
| [`demo-formed-clip.toml`](https://github.com/pedropaulovc/prechips/blob/main/examples/demo-formed-clip.toml), [`demo-joined-hub.toml`](https://github.com/pedropaulovc/prechips/blob/main/examples/demo-joined-hub.toml) | Generic `formed_blank` and `joined_hub` adapters without generated diagrams. |
| [`comparison/`](https://github.com/pedropaulovc/prechips/tree/main/examples/comparison) | Compact comparison plans and a minimal custom profile (`comparison/profile.toml`). [`demo-pivot-shaft.toml`](https://github.com/pedropaulovc/prechips/blob/main/examples/comparison/demo-pivot-shaft.toml) intentionally fails `turning_deflection` and `lathe_holding`; render it with `--disable-check turning_deflection --disable-check lathe_holding` or `--profile examples/comparison/profile.toml`. |

## Development

The build backend is `uv_build` 0.14 (uv 0.14 or later): it writes the pax-format
sdist that PyPI requires, and `scripts/check_sdist_pax.py` refuses any other.

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv build
uv run --no-project python scripts/check_sdist_pax.py dist/*.tar.gz
```
