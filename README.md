# Prechips

Prechips turns manual-machining process plans written in TOML into standalone printable HTML travelers. Drawing dimensions, tolerances, and feature locations bind to a CAD feature manifest exported in millimetres, while workholding, setup order, tooling, speeds, and feeds stay authored in the plan and shared shop files.

Plans, manifests, and shop files are typically authored by an AI agent, so built-in profiles expect complete structured declarations on every applicable setup and operation (or an explicit opt-out) and stop before writing output when a check fails or a field is missing. Passing checks add nothing to the sheet. Prechips validates declared inputs against shop records and handbook models; it does not certify setups or replace shop judgment.

## Output

Prechips ships two built-in profiles:

- `pro` (default) produces a compact shop sheet with tools, setups, speeds, feeds, coordinate tables, and inspection limits.
- `hobby` embeds inline SVG setup diagrams drawn on one greyscale-safe palette (with a single legend per sheet) and uses optional detailed operation instructions in place of the compact text.

Both renders come from [`examples/demo-base-bar.toml`](examples/demo-base-bar.toml).

<details open>
<summary>Pro traveler (header, tools, and Setups 1 to 3)</summary>

![Pro traveler rendered from examples/demo-base-bar.toml](assets/base-bar-pro.png)

</details>

<details open>
<summary>Hobby traveler (Setup 3 with inline SVG diagrams and detailed steps)</summary>

![Hobby traveler Setup 3 rendered from examples/demo-base-bar.toml](assets/base-bar-hobby.png)

</details>

## Quick start

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/). Prechips uses only the Python standard library at runtime.

```sh
uv sync --locked
uv run prechips traveler examples/demo-base-bar.toml --profile pro --out out/base-bar-pro.html
uv run prechips traveler examples/demo-base-bar.toml --profile hobby --out out/base-bar-hobby.html
```

Open either HTML file in a browser and print on Letter paper at 100% scale with browser headers and footers turned off. Every generated file is self-contained, with setup SVGs inlined, so it needs no web server, internet connection, or sibling asset files.

## How inputs fit together

| Input | Role |
| --- | --- |
| Process plan (`PLAN.toml`) | Job metadata, `[parameters]`, `[[tools]]`, `[[setups]]`, `[[setups.operations]]`, optional coordinate tables, and `{{cad.*}}`, `{{process.*}}`, and `{{fluid.*}}` tokens. Single parts bind `[cad]`; multi-part families bind `[[parts]]`. |
| CAD manifest (`.toml`, mm) | Drawing identity, general tolerances, and named model features read through an explicit adapter (`base_bar`, `flat_bar`, `drilled_block`, `turned_bush`, `turned_shaft`, `formed_blank`, `joined_hub`, plus demo-part adapters in [`src/prechips/`](src/prechips/)). No FreeCAD, STEP reader, or network access. |
| Shop data (`shop.toml` or directory) | Shared machines, workholding, gauges, shop limits, tools, cutting settings, cutting fluids, stock records, reusable head notes, optional inventory overlay, and `[standing]` instructions. A directory path merges all non-dot `*.toml` files and refuses duplicate keys. |
| Coefficient config ([`turning.toml`](src/prechips/turning.toml)) | Editable Machinery's Handbook cutting-force, drill-thrust, beam-deflection, and drill-pecking tables for `aluminum`, `aluminum_6061`, `brass`, `bronze`, `steel_1018`, `steel_o1`, `stainless_304`, and `gray_iron`. Override any leaf with `--turning-config`. |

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
datum = "Z0 faced end"

[[setups.operations]]
tool = "turn"
instruction = "Face to Z0 and turn OD to {{cad.outer_dia_min_in:.4f}}–{{cad.outer_dia_max_in:.4f}} in."
rpm = 1200
feed = "0.08 mm/rev"
```

Text fields support inline `**bold**`, `*italic*`, and `` `code` `` markup. Operations can use either plain `instruction` (with optional `instruction_detailed` for `hobby`) or structured `steps` / `steps_detailed` arrays of `{ kind = "action" | "check" | "stop", text = "..." }`.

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
uv run prechips availability PLAN.toml

# Render a shop's [standing] instructions page as printable HTML
uv run prechips standing SHOP --out out/standing.html
```

`--out` refuses to overwrite any active input file, including the plan, CAD manifests, shop or inventory files, custom profiles, diagrams, and turning config files.

## Profiles and checks

Custom profiles are TOML files declaring `name`, `features` (`setup_diagrams`, `detailed_instructions`), `enforce` (any subset of the check names), and an optional `turning_config` path relative to the profile file. See [`examples/comparison/profile.toml`](examples/comparison/profile.toml) for a minimal example.

`pro` enforces every check except `setup_diagrams`; `hobby` enforces all 14. Any check can be turned off individually with `--disable-check <name>`.

| Check | What it checks |
| --- | --- |
| `setup_diagrams` | Every setup declares a diagram file that loads and renders (`hobby` only). |
| `stock_fit` | Declared blank dimensions cover the CAD envelope, sawn length, or developed blank. |
| `turning_deflection` | Static bending screen for solid-round longitudinal lathe cuts and step turning. |
| `cutting_speeds` | Spindle RPM, surface speed, feed, and lathe feed/thread-chart settings against shop machine limits. |
| `tool_sizing` | Cutter, drill, reamer, and tap-drill diameters and flute reach against feature limits. |
| `indexing` | Dividing-head direct or plate hole-circle calculations and angular tolerance. |
| `gauge_capability` | Declared inspection instruments cover each measured feature's range and resolution. |
| `lathe_holding` | Chuck grip range, unsupported stick-out (L/D), and step-turning load sections. |
| `vise_holding` | Vise opening, parallel clearance, grip depth and fraction, centring or balance, and jaw-face rules. |
| `milling_deflection` | Static beam bending (cantilever, pinned span, solid seat, fixture-plate clamp/tab/bond holds), drill thrust, and maker chip-load limits. |
| `machine_capacity` | Axis travel, lathe swing, spindle-to-table height, and tool-change clearance. |
| `drill_pecking` | Twist-drill L/D peck regime (none, chip-break, full retract) and maximum peck step. |
| `turning_inserts` | Lathe insert matches its holder's ISO seat list and the operation's material. |
| `availability` | Used tools, holders, inserts, gauges, cutting fluids, and stock are recorded in the shop inventory; unused plan tools are refused. |

## Examples

The demo plans (`examples/demo-*.toml`) use [`examples/shop.toml`](examples/shop.toml) and manifests under [`examples/cad/`](examples/cad/):

| Plan | Demonstrates |
| --- | --- |
| [`demo-base-bar.toml`](examples/demo-base-bar.toml) | Multi-setup milling on a flat bar with table straps, vise + jacks, slot cutter paths, and inline SVG diagrams. |
| [`demo-end-bracket.toml`](examples/demo-end-bracket.toml) | Two-up balanced vise clamping, opposing-face tapping with tape flags, and generated jig diagrams. |
| [`demo-carrier.toml`](examples/demo-carrier.toml) | Table-clamped plate on 1-2-3 blocks, reamer test coupon, and relation inspection tables. |
| [`demo-arc-strap.toml`](examples/demo-arc-strap.toml) | Fixture-plate edge clamping and bonded-blank outline milling (`beam.hold = "plate"`). |
| [`demo-clamp-pair.toml`](examples/demo-clamp-pair.toml) | Multi-part family plan (`[[parts]]`), shared setups, per-part setups, and `--placeholder` pointer sheets. |
| [`demo-turned-shaft.toml`](examples/demo-turned-shaft.toml) | Lathe bar/blank turning with domed ends and generated lathe setup elevations. |
| [`demo-step-pin.toml`](examples/demo-step-pin.toml) | Step turning a slender pin toward the chuck (`turning_step`). |
| [`demo-formed-clip.toml`](examples/demo-formed-clip.toml), [`demo-joined-hub.toml`](examples/demo-joined-hub.toml) | Generic `formed_blank` and `joined_hub` adapters without generated diagrams. |
| [`comparison/`](examples/comparison/) | Compact comparison plans and a minimal custom profile (`comparison/profile.toml`). |

## Development

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv build
```
