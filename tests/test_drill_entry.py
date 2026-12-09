"""Unit and CLI tests for the ``drill_entry`` hazard and op-ordering check."""

from pathlib import Path

import pytest

from prechips import checks
from prechips.cad import CadData
from prechips.checks import CheckError
from prechips.cli import main
from prechips.drill_entry import check
from prechips.traveler import LoadedPlan, load_plan


def _plan(
    setups: list[dict],
    tools: list[dict] | None = None,
    *,
    cad: CadData | None = None,
    parts: dict | None = None,
) -> LoadedPlan:
    data = {
        "title": "Drill entry test",
        "part": "DEMO",
        "revision": "A",
        "material": "Steel",
        "stock": "Bar",
        "tools": tools
        or [
            {"id": "spot", "description": "#2 centre drill"},
            {"id": "flat-em", "description": "1/4 in end mill"},
            {"id": "drill-pin", "description": "#53 drill", "diameter_mm": 1.51},
            {"id": "drill-bore", "description": "#11 drill", "diameter_mm": 4.85},
            {"id": "plug", "description": "Brass plug"},
        ],
        "setups": setups,
    }
    return LoadedPlan(
        data,
        Path("plan.toml"),
        cad,
        {},
        None,
        {},
        parts=parts or {},
    )


def test_valid_mitigations_pass():
    loaded = _plan(
        [
            {
                "title": "Cross and side holes",
                "uses": ["plug"],
                "operations": [
                    {
                        "tool": "spot",
                        "drilling": "none",
                        "instruction": "Spot cross hole.",
                    },
                    {
                        "tool": "flat-em",
                        "drilling": "none",
                        "instruction": "Plunge flat.",
                    },
                    {
                        "tool": "drill-pin",
                        "drilling": "twist_drill",
                        "instruction": "Drill pin hole before bore.",
                        "drill_entry": [
                            {
                                "condition": "entry",
                                "mitigation": "spotted",
                                "spot": "spot",
                            },
                            {
                                "condition": "side",
                                "mitigation": "drilled_first",
                                "before": ["drill-bore"],
                            },
                        ],
                    },
                    {
                        "tool": "drill-bore",
                        "drilling": "twist_drill",
                        "instruction": "Drill bore after pin hole.",
                        "drill_entry": [
                            {
                                "condition": "entry",
                                "mitigation": "flat",
                                "flat": "flat-em",
                            },
                            {
                                "condition": "side",
                                "mitigation": "plugged",
                                "plug": "plug",
                            },
                        ],
                    },
                    {
                        "tool": "flat-em",
                        "drilling": "none",
                        "instruction": "Interpolate pocket.",
                        "drill_entry": {"condition": "side", "mitigation": "milled"},
                    },
                    {
                        "tool": "drill-pin",
                        "drilling": "twist_drill",
                        "instruction": "Straight flat hole.",
                        "drill_entry": "flat_solid",
                    },
                    {
                        "tool": "drill-pin",
                        "drilling": "twist_drill",
                        "instruction": "Accepted entry.",
                        "drill_entry": {
                            "condition": "entry",
                            "mitigation": "accepted",
                            "reason": "Guided by hardened drill bushing.",
                        },
                    },
                ],
            }
        ]
    )
    check(loaded)


@pytest.mark.parametrize(
    ("setups", "message"),
    [
        # Spotted mitigation missing preceding spot op.
        (
            [
                {
                    "title": "Drill",
                    "operations": [
                        {
                            "tool": "drill-pin",
                            "drilling": "twist_drill",
                            "instruction": "Drill.",
                            "drill_entry": {
                                "condition": "entry",
                                "mitigation": "spotted",
                                "spot": "spot",
                            },
                        },
                        {
                            "tool": "spot",
                            "drilling": "none",
                            "instruction": "Too late.",
                        },
                    ],
                }
            ],
            "no non-twist-drill operation before Op 10 in Setup 1 loads spot tool 'spot'",
        ),
        # Flat mitigation missing in same setup (present only in earlier setup).
        (
            [
                {
                    "title": "Prep",
                    "operations": [
                        {"tool": "flat-em", "drilling": "none", "instruction": "Flat."}
                    ],
                },
                {
                    "title": "Drill",
                    "operations": [
                        {
                            "tool": "drill-pin",
                            "drilling": "twist_drill",
                            "instruction": "Drill.",
                            "drill_entry": {
                                "condition": "entry",
                                "mitigation": "flat",
                                "flat": "flat-em",
                            },
                        }
                    ],
                },
            ],
            "Setup 2 loads flat tool 'flat-em'",
        ),
        # drilled_first violated: bore runs before pin drill.
        (
            [
                {
                    "title": "Wrong order",
                    "operations": [
                        {
                            "tool": "drill-bore",
                            "drilling": "twist_drill",
                            "instruction": "Bore first.",
                        },
                        {
                            "tool": "drill-pin",
                            "drilling": "twist_drill",
                            "instruction": "Pin second.",
                            "drill_entry": {
                                "condition": "side",
                                "mitigation": "drilled_first",
                                "before": ["drill-bore"],
                            },
                        },
                    ],
                }
            ],
            "Op 10 \\('drill-bore'\\) runs before Op 20 \\('drill-pin'\\)",
        ),
        # plugged mitigation without plug in setup.uses or earlier op.
        (
            [
                {
                    "title": "Unplugged",
                    "operations": [
                        {
                            "tool": "drill-pin",
                            "drilling": "twist_drill",
                            "instruction": "Drill.",
                            "drill_entry": {
                                "condition": "side",
                                "mitigation": "plugged",
                                "plug": "plug",
                            },
                        }
                    ],
                }
            ],
            "Setup 1 does not use plug tool 'plug'",
        ),
        # milled mitigation refused on twist_drill.
        (
            [
                {
                    "title": "Twist",
                    "operations": [
                        {
                            "tool": "drill-pin",
                            "drilling": "twist_drill",
                            "instruction": "Drill.",
                            "drill_entry": {
                                "condition": "side",
                                "mitigation": "milled",
                            },
                        }
                    ],
                }
            ],
            "cannot be used on a twist_drill operation",
        ),
        # Condition/mitigation mismatch.
        (
            [
                {
                    "title": "Mismatch",
                    "operations": [
                        {
                            "tool": "drill-pin",
                            "drilling": "twist_drill",
                            "instruction": "Drill.",
                            "drill_entry": {
                                "condition": "side",
                                "mitigation": "spotted",
                                "spot": "spot",
                            },
                        }
                    ],
                }
            ],
            "mitigation 'spotted' does not apply to condition 'side'",
        ),
        # accepted requires reason.
        (
            [
                {
                    "title": "No reason",
                    "operations": [
                        {
                            "tool": "drill-pin",
                            "drilling": "twist_drill",
                            "instruction": "Drill.",
                            "drill_entry": {
                                "condition": "entry",
                                "mitigation": "accepted",
                            },
                        }
                    ],
                }
            ],
            "requires reason",
        ),
    ],
)
def test_invalid_mitigations_refuse(setups, message):
    with pytest.raises(CheckError, match=message):
        check(_plan(setups))


def test_hex_corner_seating_requires_spot_or_entry_mitigation():
    # Without a spot op or explicit entry mitigation, hex_corner twist drill refuses.
    unspotted = _plan(
        [
            {
                "title": "Cross bore",
                "vise_hold": {"seating": "hex_corner"},
                "operations": [
                    {
                        "tool": "drill-bore",
                        "drilling": "twist_drill",
                        "speed_kind": "spindle",
                        "instruction": "Drill through hex corners.",
                    }
                ],
            }
        ]
    )
    with pytest.raises(CheckError, match="hex_corner vise setup"):
        check(unspotted)

    # Declaring flat_solid in a hex_corner setup also refuses.
    unspotted.data["setups"][0]["operations"][0]["drill_entry"] = "flat_solid"
    with pytest.raises(CheckError, match='cannot declare drill_entry = "flat_solid"'):
        check(unspotted)

    # Adding a preceding spot spindle op passes.
    spotted = _plan(
        [
            {
                "title": "Cross bore",
                "vise_hold": {"seating": "hex_corner"},
                "operations": [
                    {
                        "tool": "spot",
                        "drilling": "none",
                        "speed_kind": "spindle",
                        "instruction": "Spot corner.",
                    },
                    {
                        "tool": "drill-bore",
                        "drilling": "twist_drill",
                        "speed_kind": "spindle",
                        "instruction": "Drill through hex corners.",
                    },
                ],
            }
        ]
    )
    check(spotted)


def test_cad_manifest_drill_hazards_enforced_and_stale_refused(tmp_path):
    manifest = tmp_path / "part.toml"
    manifest.write_text(
        '[features.cross_hole]\nkind = "hole"\ndrill_hazards = ["entry", "side"]\n'
        '[features.assy_hole]\nkind = "hole"\nmade_at = "assembly"\ndrill_hazards = ["side"]\n'
        '[features.plain_hole]\nkind = "hole"\n',
        encoding="utf-8",
    )
    cad = CadData({}, None, manifest)

    # Unanswered CAD hazards refuse.
    missing = _plan(
        [
            {
                "title": "Drill",
                "operations": [
                    {"tool": "spot", "drilling": "none", "instruction": "Spot."},
                    {
                        "tool": "drill-pin",
                        "drilling": "twist_drill",
                        "instruction": "Drill.",
                    },
                    {
                        "tool": "drill-bore",
                        "drilling": "twist_drill",
                        "instruction": "Bore.",
                    },
                ],
            }
        ],
        cad=cad,
    )
    with pytest.raises(CheckError, match="cross_hole.*'entry'.*cross_hole.*'side'"):
        check(missing)

    # Answering both hazards (assy_hole with made_at is skipped) passes.
    missing.data["setups"][0]["operations"][1]["drill_entry"] = [
        {
            "feature": "cross_hole",
            "condition": "entry",
            "mitigation": "spotted",
            "spot": "spot",
        },
        {
            "feature": "cross_hole",
            "condition": "side",
            "mitigation": "drilled_first",
            "before": ["drill-bore"],
        },
    ]
    check(missing)

    # Stale feature declaration (plain_hole has no drill_hazards) refuses.
    missing.data["setups"][0]["operations"][1]["drill_entry"].append(
        {
            "feature": "plain_hole",
            "condition": "entry",
            "mitigation": "spotted",
            "spot": "spot",
        }
    )
    with pytest.raises(CheckError, match="plain_hole.*no 'entry' drill hazard"):
        check(missing)


def test_cli_enforces_drill_entry_and_disable_check(tmp_path, capsys):
    profile = tmp_path / "entry.toml"
    profile.write_text(
        'name = "entry"\nfeatures = []\nenforce = ["drill_entry"]\n',
        encoding="utf-8",
    )
    plan = tmp_path / "plan.toml"
    out = tmp_path / "traveler.html"
    plan.write_text(
        'title = "Cross"\npart = "DEMO"\nrevision = "A"\n'
        'material = "Brass"\nstock = "Hex"\n'
        '[[tools]]\nid = "spot"\ndescription = "#2 centre drill"\n'
        '[[tools]]\nid = "drill"\ndescription = "F drill"\ndiameter_mm = 6.5278\n'
        '[[setups]]\ntitle = "Cross bore"\nmachine = "Mill"\n'
        '[[setups.operations]]\ntool = "drill"\ndrilling = "twist_drill"\n'
        'instruction = "Drill cross bore."\n'
        'drill_entry = { condition = "entry", mitigation = "spotted", spot = "spot" }\n',
        encoding="utf-8",
    )
    assert (
        main(["traveler", str(plan), "--profile", str(profile), "--out", str(out)]) == 2
    )
    err = capsys.readouterr().err
    assert "drill_entry:" in err
    assert "--disable-check drill_entry" in err
    assert not out.exists()

    assert (
        main(
            [
                "traveler",
                str(plan),
                "--profile",
                str(profile),
                "--disable-check",
                "drill_entry",
                "--out",
                str(out),
            ]
        )
        == 0
    )
    assert out.exists()
    assert "drill_entry" not in out.read_text(encoding="utf-8")


def test_checks_run_wraps_drill_entry_with_opt_out():
    loaded = _plan(
        [
            {
                "title": "Cross",
                "vise_hold": {"seating": "hex_corner"},
                "operations": [
                    {
                        "tool": "drill-bore",
                        "drilling": "twist_drill",
                        "instruction": "Drill.",
                    }
                ],
            }
        ]
    )
    with pytest.raises(CheckError, match="--disable-check drill_entry"):
        checks.run("drill_entry", loaded)


def test_plugged_via_earlier_op_and_family_part_routing(tmp_path):
    # Plug loaded by an earlier op in the same setup satisfies plugged mitigation.
    loaded = _plan(
        [
            {
                "title": "Plugged in setup",
                "operations": [
                    {
                        "tool": "plug",
                        "drilling": "none",
                        "instruction": "Fit brass plug.",
                    },
                    {
                        "tool": "drill-pin",
                        "drilling": "twist_drill",
                        "instruction": "Drill pin hole through plug.",
                        "drill_entry": {
                            "condition": "side",
                            "mitigation": "plugged",
                            "plug": "plug",
                        },
                    },
                ],
            }
        ]
    )
    check(loaded)

    # Family plan: part A has a manifest hazard, part B does not.
    m_a = tmp_path / "part-a.toml"
    m_b = tmp_path / "part-b.toml"
    m_a.write_text(
        '[features.pin]\nkind = "hole"\ndrill_hazards = ["entry"]\n', encoding="utf-8"
    )
    m_b.write_text('[features.pin]\nkind = "hole"\n', encoding="utf-8")
    family = _plan(
        [
            {
                "title": "Part A drill",
                "part": "front",
                "operations": [
                    {"tool": "spot", "drilling": "none", "instruction": "Spot."},
                    {
                        "tool": "drill-pin",
                        "drilling": "twist_drill",
                        "instruction": "Drill.",
                        "drill_entry": {
                            "part": "front",
                            "feature": "pin",
                            "condition": "entry",
                            "mitigation": "spotted",
                            "spot": "spot",
                        },
                    },
                ],
            },
            {
                "title": "Part B drill",
                "part": "back",
                "operations": [
                    {
                        "tool": "drill-pin",
                        "drilling": "twist_drill",
                        "instruction": "Drill.",
                    }
                ],
            },
        ],
        parts={
            "front": (CadData({}, None, m_a), {}),
            "back": (CadData({}, None, m_b), {}),
        },
    )
    check(family)

    # Naming a part the operation does not serve refuses.
    family.data["setups"][0]["operations"][1]["drill_entry"]["part"] = "back"
    with pytest.raises(CheckError, match="Op 20 does not serve part 'back'"):
        check(family)


def test_plugged_honors_operation_level_uses():
    # Plug declared in operation.uses on the drilling op itself passes.
    on_drill = _plan(
        [
            {
                "title": "Plug on drill op",
                "operations": [
                    {
                        "tool": "drill-pin",
                        "drilling": "twist_drill",
                        "uses": ["plug"],
                        "instruction": "Drill through plug.",
                        "drill_entry": {
                            "condition": "side",
                            "mitigation": "plugged",
                            "plug": "plug",
                        },
                    }
                ],
            }
        ]
    )
    check(on_drill)

    # Plug declared in an earlier operation's uses in the same setup passes.
    on_earlier = _plan(
        [
            {
                "title": "Plug on earlier op",
                "operations": [
                    {"uses": ["plug"], "instruction": "Seat brass plug in bore."},
                    {
                        "tool": "drill-pin",
                        "drilling": "twist_drill",
                        "instruction": "Drill through plug.",
                        "drill_entry": {
                            "condition": "side",
                            "mitigation": "plugged",
                            "plug": "plug",
                        },
                    },
                ],
            }
        ]
    )
    check(on_earlier)


def test_hex_corner_part_scoping_and_mixed_multi_hold_setups():
    # Mixed flat + hex_corner re-grip setup allows flat_solid for a flat-hold drill.
    mixed = _plan(
        [
            {
                "title": "Re-grip",
                "vise_hold": [{"seating": "flat"}, {"seating": "hex_corner"}],
                "operations": [
                    {
                        "tool": "drill-bore",
                        "drilling": "twist_drill",
                        "speed_kind": "spindle",
                        "instruction": "Drill on flat hold.",
                        "drill_entry": "flat_solid",
                    }
                ],
            }
        ]
    )
    check(mixed)

    # All-hex_corner re-grip setup still refuses flat_solid.
    all_hex = _plan(
        [
            {
                "title": "Double hex",
                "vise_hold": [{"seating": "hex_corner"}, {"seating": "hex_corner"}],
                "operations": [
                    {
                        "tool": "drill-bore",
                        "drilling": "twist_drill",
                        "speed_kind": "spindle",
                        "instruction": "Drill.",
                        "drill_entry": "flat_solid",
                    }
                ],
            }
        ]
    )
    with pytest.raises(CheckError, match='cannot declare drill_entry = "flat_solid"'):
        check(all_hex)

    # Family plan: a spot drill scoped to part "front" must NOT satisfy "back".
    family_hex = _plan(
        [
            {
                "title": "Shared hex cross",
                "vise_hold": {"seating": "hex_corner"},
                "operations": [
                    {
                        "part": "front",
                        "tool": "spot",
                        "drilling": "none",
                        "speed_kind": "spindle",
                        "instruction": "Spot front only.",
                    },
                    {
                        "tool": "drill-bore",
                        "drilling": "twist_drill",
                        "speed_kind": "spindle",
                        "instruction": "Drill both parts.",
                    },
                ],
            }
        ],
        parts={
            "front": (CadData({}, None, Path("front.toml")), {}),
            "back": (CadData({}, None, Path("back.toml")), {}),
        },
    )
    with pytest.raises(
        CheckError, match=r"Op 20 \(part 'back'\): twist drill in a hex_corner"
    ):
        check(family_hex)

    # Even with a front-only drill_entry mitigation, back is still unmitigated.
    family_hex.data["setups"][0]["operations"][1]["drill_entry"] = {
        "part": "front",
        "condition": "entry",
        "mitigation": "spotted",
        "spot": "spot",
    }
    with pytest.raises(
        CheckError, match=r"Op 20 \(part 'back'\): twist drill in a hex_corner"
    ):
        check(family_hex)


def test_at_assembly_skipped_and_cleared_drill_hazards_caught_stale(tmp_path):
    # at_assembly = true holes are not machined in the traveler, so skipped.
    manifest = tmp_path / "part.toml"
    manifest.write_text(
        '[features.assy_tap]\nkind = "threaded_hole"\nat_assembly = true\n'
        'drill_hazards = ["side"]\n'
        '[features.cleared_hole]\nkind = "hole"\ndrill_hazards = []\n',
        encoding="utf-8",
    )
    cad = CadData({}, None, manifest)
    loaded = _plan(
        [
            {
                "title": "Drill",
                "operations": [
                    {"tool": "spot", "drilling": "none", "instruction": "Spot."},
                    {
                        "tool": "drill-pin",
                        "drilling": "twist_drill",
                        "instruction": "Drill.",
                    },
                ],
            }
        ],
        cad=cad,
    )
    check(loaded)

    # Stale declaration referencing cleared_hole (drill_hazards = []) refuses
    # even though part_hazards is empty.
    loaded.data["setups"][0]["operations"][1]["drill_entry"] = {
        "feature": "cleared_hole",
        "condition": "entry",
        "mitigation": "spotted",
        "spot": "spot",
    }
    with pytest.raises(CheckError, match="cleared_hole.*no 'entry' drill hazard"):
        check(loaded)

    # Removing drill_hazards altogether from the manifest still catches stale refs.
    manifest.write_text('[features.cleared_hole]\nkind = "hole"\n', encoding="utf-8")
    with pytest.raises(CheckError, match="cleared_hole.*no 'entry' drill hazard"):
        check(loaded)


def test_family_plan_route_errors_preserve_parts_order(tmp_path):
    for order in (("gamma", "alpha", "beta"), ("beta", "alpha", "gamma")):
        manifests = {}
        for pid in order:
            m = tmp_path / f"{pid}.toml"
            m.write_text('[features.h]\nkind = "hole"\n', encoding="utf-8")
            manifests[pid] = (CadData({}, None, m), {})

        family = _plan(
            [
                {
                    "title": "Shared hex cross",
                    "vise_hold": {"seating": "hex_corner"},
                    "operations": [
                        {
                            "tool": "drill-bore",
                            "drilling": "twist_drill",
                            "speed_kind": "spindle",
                            "instruction": "Drill all three parts.",
                        }
                    ],
                }
            ],
            parts=manifests,
        )
        with pytest.raises(CheckError, match=f"part '{order[0]}'"):
            check(family)


def test_flat_bar_manifest_drill_hazards_loads_without_leaking_binding(tmp_path):
    root = Path(__file__).resolve().parents[1]
    base_manifest = (root / "examples/cad/flat-bar-v51.toml").read_text(
        encoding="utf-8"
    )
    manifest = tmp_path / "flat-bar.toml"
    plan = tmp_path / "plan.toml"
    plan_template = """\
title = "Flat bar drill hazards"
part = "{{cad.drawing_number}}"
revision = "{{cad.revision}}"
material = "Al"
stock = "3/8 sq bar"

[cad]
file = "flat-bar.toml"
adapter = "flat_bar"
part = "notched-bar"

[parameters]
blank_length_axis = 1
blank_thickness_axis = 2
blank_length_in = 6.25
blank_width_in = 0.375
blank_thickness_in = 0.375

[[tools]]
id = "spot"
description = "#2 centre drill"

[[tools]]
id = "drill"
description = "1/8 in drill"

[[setups]]
title = "Cross hole"
machine = "Mill"

[[setups.operations]]
tool = "spot"
drilling = "none"
instruction = "Spot."

[[setups.operations]]
tool = "drill"
drilling = "twist_drill"
instruction = "Drill cross hole."
{entry}
"""
    # Empty drill_hazards = [] must load cleanly without crashing flat_bar.
    manifest.write_text(
        base_manifest + '\n"drill_hazards" = []\n',
        encoding="utf-8",
    )
    plan.write_text(plan_template.format(entry=""), encoding="utf-8")
    loaded = load_plan(plan)
    assert loaded.cad is not None
    assert "cross_hole_drill_hazards" not in loaded.cad.values
    check(loaded)

    # Nonempty drill_hazards = ["entry"] must neither leak cad.*_drill_hazards
    # nor go unenforced by drill_entry.
    manifest.write_text(
        base_manifest + '\n"drill_hazards" = ["entry"]\n',
        encoding="utf-8",
    )
    loaded = load_plan(plan)
    assert loaded.cad is not None
    assert "cross_hole_drill_hazards" not in loaded.cad.values
    with pytest.raises(CheckError, match="cross_hole.*'entry'"):
        check(loaded)

    plan.write_text(
        plan_template.format(
            entry=(
                'drill_entry = { feature = "cross_hole", condition = "entry", '
                'mitigation = "spotted", spot = "spot" }'
            )
        ),
        encoding="utf-8",
    )
    check(load_plan(plan))
