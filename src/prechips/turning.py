"""Static workpiece and tool deflection screens for declared lathe cuts.

Covers longitudinal turning (uniform minimum section and stepped cantilevers;
chuck-only, tailstock, and trailing or leading follow-rest supports),
parting and grooving (chuck overhang, blade reach/slenderness, optional blade
bending/buckling, and workpiece bending), internal boring (boring-bar L/D,
bore clearance, bar reach, bar bending, and optional annular workpiece bending
in series), facing (end/shoulder overhang and transverse bending), and external
single-point 60-degree threading (pass-depth fraction and radial bending).

All empirical coefficients and authored numerical assumptions live in
turning.toml. Ideal supports omit machine compliance, dynamics, heat and
axial-force effects; this is a static screening tool, not certification.
"""

from __future__ import annotations

import math
import tomllib
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING

from prechips import materials

if TYPE_CHECKING:
    from prechips.traveler import LoadedPlan

DEFAULT_CONFIG = Path(__file__).with_name("turning.toml")
INCH_MM = 25.4
LBF_N = 4.4482216152605
_DISABLE = "Explicit opt-out: --disable-check turning_deflection."
# Relative slack on ratio/clearance boundaries for inch-to-mm conversions.
_EDGE = 1e-9
_MATERIAL_KEYS = {"unit_power_hp_min_per_in3", "elastic_modulus_gpa"}
# Only drilling and plunging read a material's handbook thrust factor.
_OPTIONAL_MATERIAL_KEYS = {"drill_kd"}
CUT_KINDS = frozenset(
    {
        "longitudinal_turning",
        "parting",
        "grooving",
        "boring",
        "facing",
        "threading",
        "other",
    }
)
TOOL_MATERIALS = frozenset({"steel", "carbide"})
SUPPORT_KINDS = frozenset({"chuck_only", "tailstock", "follower"})
FOLLOWER_SIDES = frozenset({"trailing", "leading"})
SUPPORT_NUMERIC_FIELDS = frozenset(
    {
        "chuck_z_mm",
        "centre_z_mm",
        "engage_z_mm",
        "disengage_z_mm",
        "offset_mm",
        "pad_width_mm",
    }
)
_PHASES = frozenset({"rough", "finish"})
CUT_NUMERIC_FIELDS: dict[str, frozenset[str]] = {
    "longitudinal_turning": frozenset(
        {
            "start_z_mm",
            "end_z_mm",
            "start_diameter_mm",
            "end_diameter_mm",
            "max_radial_doc_mm",
            "feed_mm_rev",
            "minimum_diameter_mm",
            "max_deflection_mm",
            "kept_start_z_mm",
            "kept_end_z_mm",
        }
    ),
    "parting": frozenset(
        {
            "cut_z_mm",
            "start_diameter_mm",
            "end_diameter_mm",
            "minimum_diameter_mm",
            "feed_mm_rev",
            "blade_width_mm",
            "blade_stickout_mm",
            "blade_height_mm",
            "max_deflection_mm",
        }
    ),
    "grooving": frozenset(
        {
            "cut_z_mm",
            "start_diameter_mm",
            "end_diameter_mm",
            "minimum_diameter_mm",
            "feed_mm_rev",
            "blade_width_mm",
            "blade_stickout_mm",
            "blade_height_mm",
            "max_deflection_mm",
        }
    ),
    "boring": frozenset(
        {
            "start_diameter_mm",
            "end_diameter_mm",
            "bore_depth_mm",
            "bar_diameter_mm",
            "bar_stickout_mm",
            "max_radial_doc_mm",
            "feed_mm_rev",
            "workpiece_od_mm",
            "cut_z_mm",
            "max_deflection_mm",
        }
    ),
    "facing": frozenset(
        {
            "cut_z_mm",
            "start_diameter_mm",
            "end_diameter_mm",
            "minimum_diameter_mm",
            "max_axial_doc_mm",
            "feed_mm_rev",
            "max_deflection_mm",
        }
    ),
    "threading": frozenset(
        {
            "start_z_mm",
            "end_z_mm",
            "kept_start_z_mm",
            "kept_end_z_mm",
            "major_diameter_mm",
            "pitch_mm",
            "max_pass_depth_mm",
            "minimum_diameter_mm",
            "max_deflection_mm",
        }
    ),
}
CUT_ENUM_FIELDS: dict[str, dict[str, frozenset[str]]] = {
    "longitudinal_turning": {"phase": _PHASES},
    "parting": {"phase": _PHASES, "blade_material": TOOL_MATERIALS},
    "grooving": {"phase": _PHASES, "blade_material": TOOL_MATERIALS},
    "boring": {"phase": _PHASES, "bar_material": TOOL_MATERIALS},
    "facing": {"phase": _PHASES},
    "threading": {"phase": _PHASES},
}
_SECTIONS = {
    "limits": {"rough_mm", "finish_mm"},
    "force": {"radial_ratio", "rough_wear", "finish_wear", "feed_factors"},
    "parting": {
        "radial_ratio",
        "wear",
        "overhang_ld_max",
        "blade_stickout_width_max",
        "blade_clearance_mm",
        "steel_modulus_gpa",
        "carbide_modulus_gpa",
        "buckling_safety_factor",
    },
    "boring": {
        "radial_ratio",
        "steel_max_ld",
        "carbide_max_ld",
        "steel_modulus_gpa",
        "carbide_modulus_gpa",
        "min_bore_ratio",
        "holder_clearance_mm",
    },
    "facing": {
        "rough_mm",
        "finish_mm",
        "radial_ratio",
        "overhang_ld_max",
    },
    "threading": {
        "rough_mm",
        "finish_mm",
        "radial_ratio",
        "depth_factor",
        "flank_half_angle_deg",
        "rough_pass_depth_fraction",
        "finish_pass_depth_fraction",
    },
    "milling": {
        "rough_mm",
        "finish_mm",
        "radial_ratio",
        "axial_ratio",
        "wear",
        "face_wear",
    },
    "drilling": {
        "wear",
        "chisel_thrust_b",
        "chisel_thrust_j",
        "feed_factors",
        "diameter_factors",
    },
    "pecking": {
        "chip_break_above_ld",
        "full_retract_above_ld",
        "max_ld",
        "step_max_diameters",
    },
}
_FACTOR_TABLES = {"feed_factors", "diameter_factors"}
_NONNEGATIVE_KEYS = {
    ("parting", "blade_clearance_mm"),
    ("boring", "holder_clearance_mm"),
}


class TurningError(ValueError):
    """Missing coverage, invalid assumptions, or excessive estimated bending."""


def _table(value: object, where: str) -> dict:
    if not isinstance(value, dict):
        raise TurningError(f"{where}: expected a table")
    return value


def _keys(table: dict, allowed: set[str], where: str) -> None:
    unknown = table.keys() - allowed
    if unknown:
        raise TurningError(f"{where}: unknown field(s): {', '.join(sorted(unknown))}")


def _number(value: object, where: str, *, minimum: float | None = None) -> float:
    if type(value) not in (int, float):
        raise TurningError(f"{where}: expected a finite number")
    try:
        number = float(value)
    except OverflowError as error:
        raise TurningError(f"{where}: expected a finite number") from error
    if not math.isfinite(number):
        raise TurningError(f"{where}: expected a finite number")
    if minimum is not None and number < minimum:
        raise TurningError(f"{where}: must be >= {minimum:g}")
    return number


def _positive(value: object, where: str) -> float:
    number = _number(value, where)
    if number <= 0:
        raise TurningError(f"{where}: expected a positive number")
    return number


def _read_config(path: Path) -> dict:
    try:
        with path.open("rb") as source:
            return tomllib.load(source)
    except (OSError, ValueError) as error:
        raise TurningError(f"turning config {path}: {error}") from error


def _factor_pairs(pairs: object, where: str) -> list[list[float]]:
    if not isinstance(pairs, list) or len(pairs) < 2:
        raise TurningError(f"{where}: expected at least two [value, factor] pairs")
    previous = 0.0
    result = []
    for index, pair in enumerate(pairs):
        pair_where = f"{where}[{index + 1}]"
        if not isinstance(pair, list) or len(pair) != 2:
            raise TurningError(f"{pair_where}: expected [value, factor]")
        value, factor = (_positive(item, pair_where) for item in pair)
        if value <= previous:
            raise TurningError(f"{pair_where}: values must be strictly ascending")
        previous = value
        result.append([value, factor])
    return result


def load_config(path: Path | None) -> dict:
    """Packaged turning, milling, drilling and pecking data with a partial override."""
    config = _read_config(DEFAULT_CONFIG)
    if path is not None:
        overrides = _read_config(path)
        _keys(overrides, {*_SECTIONS, "materials"}, "turning config")
        for section, values in overrides.items():
            values = _table(values, f"turning config.{section}")
            if section == "materials":
                for name, material in values.items():
                    material = _table(material, f"materials.{name}")
                    config[section].setdefault(name, {}).update(material)
            else:
                config[section].update(values)
    _keys(config, {*_SECTIONS, "materials"}, "turning config")
    for section, keys in _SECTIONS.items():
        table = _table(config.get(section), section)
        _keys(table, keys, section)
        for key in keys - _FACTOR_TABLES:
            if (section, key) in _NONNEGATIVE_KEYS:
                table[key] = _number(table.get(key), f"{section}.{key}", minimum=0.0)
            else:
                table[key] = _positive(table.get(key), f"{section}.{key}")
        for key in keys & _FACTOR_TABLES:
            table[key] = _factor_pairs(table.get(key), f"{section}.{key}")
    if config["parting"]["buckling_safety_factor"] < 1.0:
        raise TurningError("parting.buckling_safety_factor: must be >= 1")
    if config["boring"]["min_bore_ratio"] <= 1.0:
        raise TurningError("boring.min_bore_ratio: must be > 1")
    if config["threading"]["flank_half_angle_deg"] >= 90.0:
        raise TurningError("threading.flank_half_angle_deg: must be < 90")
    if (
        2
        * config["threading"]["depth_factor"]
        * math.tan(math.radians(config["threading"]["flank_half_angle_deg"]))
        > 1.0 + _EDGE
    ):
        raise TurningError(
            "threading: 2 * depth_factor * tan(flank_half_angle_deg) must be "
            "<= 1 (groove crest width cannot exceed pitch; flank_half_angle_deg "
            "is the half-angle, e.g. 30 for a 60-degree thread)"
        )
    for key in ("rough_pass_depth_fraction", "finish_pass_depth_fraction"):
        if config["threading"][key] > 1.0:
            raise TurningError(f"threading.{key}: must be <= 1")
    if (
        config["threading"]["finish_pass_depth_fraction"]
        > config["threading"]["rough_pass_depth_fraction"]
    ):
        raise TurningError(
            "threading.finish_pass_depth_fraction: must not exceed "
            "rough_pass_depth_fraction"
        )
    materials = _table(config.get("materials"), "materials")
    if not materials:
        raise TurningError("materials: expected at least one material")
    for name, material in materials.items():
        if not name.strip():
            raise TurningError("materials: material names must be nonempty")
        material = _table(material, f"materials.{name}")
        _keys(
            material,
            _MATERIAL_KEYS | _OPTIONAL_MATERIAL_KEYS,
            f"materials.{name}",
        )
        for key in _MATERIAL_KEYS | (_OPTIONAL_MATERIAL_KEYS & material.keys()):
            material[key] = _positive(material.get(key), f"materials.{name}.{key}")
    return config


def table_factor(
    value: float, pairs: list[list[float]], quantity: str, unit: str, table: str
) -> float:
    """Linear interpolation in an ascending [value, factor] table; no extrapolation."""
    if not pairs[0][0] <= value <= pairs[-1][0]:
        raise TurningError(
            f"{quantity} {value:g} {unit} outside configured {table} table "
            f"[{pairs[0][0]:g}, {pairs[-1][0]:g}]; no extrapolation"
        )
    for (low, low_factor), (high, high_factor) in pairwise(pairs):
        if value <= high:
            return low_factor + (high_factor - low_factor) * (
                (value - low) / (high - low)
            )
    raise TurningError(f"{table} interpolation has no matching interval")


def cutting_force_n(
    unit_power: float, feed_factor: float, wear: float, chip_area_in2: float
) -> float:
    """Handbook mean cutting force in newtons: unit power × removal rate ÷ speed.

    Pc = Kp*C*Q*W hp and Fc = 33000*Pc/V lbf; with Q = 12*V*A in^3/min for the
    mean uncut chip area A (in^2) this is Fc = 396000*Kp*C*W*A lbf.
    """
    return 396000 * unit_power * feed_factor * wear * chip_area_in2 * LBF_N


def _pinned_factor(start: float, end: float, span: float) -> tuple[float, float]:
    """Max delta*EI/F and tool distance for a pinned span, not free-end sag."""
    low, high = sorted((start, end))
    x = min(max(span / 2, low), high)
    return x**2 * (span - x) ** 2 / (3 * span), x


def _follower_factor(x: float, offset: float) -> float:
    """Load-point delta*EI/F for a pinned span of ``x`` and ``offset`` about the tool."""
    return x**2 * offset**2 / (3 * (x + offset))


def _follower_side(table: dict, where: str) -> str:
    """Return validated follower side (``trailing`` default or ``leading``)."""
    side = table.get("side", "trailing")
    if not isinstance(side, str) or side not in FOLLOWER_SIDES:
        raise TurningError(f"{where}.side: expected trailing or leading")
    return side


def support_keys(kind: str, side: str | None) -> set[str]:
    """Allowed keys for a ``turning_support`` table of the given kind and side."""
    keys = {"kind", "chuck_z_mm"}
    if kind in {"tailstock", "follower"}:
        keys.add("centre_z_mm")
    if kind == "follower":
        z_key = "disengage_z_mm" if side == "leading" else "engage_z_mm"
        keys.update({"side", z_key, "offset_mm", "pad_width_mm"})
    return keys


def _support_header(support: dict, where: str) -> tuple[str, str | None]:
    """Validate ``kind``, optional follower ``side``, and allowed keys."""
    kind = support.get("kind")
    if kind not in SUPPORT_KINDS:
        raise TurningError(f"{where}.kind: expected chuck_only, tailstock or follower")
    side = _follower_side(support, where) if kind == "follower" else None
    _keys(support, support_keys(kind, side), where)
    return kind, side


def _centre_span(support: dict, chuck: float, where: str) -> tuple[float, int]:
    """Validate ``centre_z_mm`` against ``chuck`` and return ``(span, direction)``."""
    centre = _number(support.get("centre_z_mm"), f"{where}.centre_z_mm")
    span = abs(centre - chuck)
    if not math.isfinite(span):
        raise TurningError(f"{where}: numerical range exceeded in support span")
    if span == 0:
        raise TurningError(f"{where}: centre_z_mm must differ from chuck_z_mm")
    return span, 1 if centre > chuck else -1


def _check_leading_pad(d: float, offset: float, width: float, where: str) -> None:
    """Validate that a leading follow-rest pad clears the cutting edge and chuck."""
    if offset < width / 2 or d - offset - width / 2 < 0:
        prefix = f"{where}: " if where else ""
        raise TurningError(
            f"{prefix}leading follower entire pad band must stay ahead of the "
            "cutting edge and clear of the chuck at disengagement "
            "(offset >= half pad width, chuck-side pad edge >= chuck)"
        )


def _follower_static(
    support: dict,
    side: str,
    chuck: float,
    direction: int,
    span: float,
    where: str,
) -> tuple[float, float, float]:
    """Validate static follower geometry within ``[0, span]`` and return ``(station, offset, width)``."""
    offset = _positive(support.get("offset_mm"), f"{where}.offset_mm")
    width = _positive(support.get("pad_width_mm"), f"{where}.pad_width_mm")
    if side == "leading":
        disengage = _number(support.get("disengage_z_mm"), f"{where}.disengage_z_mm")
        d = (disengage - chuck) * direction
        _check_leading_pad(d, offset, width, where)
        if d >= span:
            raise TurningError(
                f"{where}: leading follower disengagement must lie before centre_z_mm"
            )
        return d, offset, width
    engage = _number(support.get("engage_z_mm"), f"{where}.engage_z_mm")
    e = (engage - chuck) * direction
    if offset < width / 2 or e < 0 or e + offset + width / 2 > span:
        raise TurningError(
            f"{where}: follower entire pad band must fit within the chuck-to-centre "
            "span (offset >= half pad width, pad band within span)"
        )
    return e, offset, width


def _point_follower_factor(
    support: dict,
    side: str,
    chuck: float,
    direction: int,
    span: float,
    x: float,
) -> tuple[float, float, str]:
    """Return single-station ``(delta*EI/F, x, state)`` for a follow-rest support."""
    station, offset, _ = _follower_static(
        support, side, chuck, direction, span, "turning_support"
    )
    if side == "leading":
        if x >= station:
            # Engaged on [d, span): x >= d guarantees pad clears chuck (>= 0).
            return _follower_factor(span - x, offset), x, "follower engaged"
        factor, _ = _pinned_factor(x, x, span)
        return factor, x, "after follower disengagement"
    if x <= station:
        # Engaged on (0, e]: x <= e guarantees pad fits before centre (<= span).
        return _follower_factor(x, offset), x, "follower engaged"
    factor, _ = _pinned_factor(x, x, span)
    return factor, x, "before follower engagement"


def _trailing_follower_factor(
    support: dict,
    chuck: float,
    direction: int,
    span: float,
    a: float,
    b: float,
    c_low: float,
    c_high: float,
    offset: float,
    width: float,
) -> tuple[float, float, str]:
    engage = _number(support.get("engage_z_mm"), "turning_support.engage_z_mm")
    e = (engage - chuck) * direction
    if not b <= e <= a or a <= b:
        raise TurningError(
            "follower requires toward-chuck traverse and engagement within cut"
        )
    if offset < width / 2 or e + offset + width / 2 > a:
        raise TurningError(
            "follower entire pad band must fit on the already-turned land at engagement "
            "(offset >= half pad width, far pad edge <= cut start)"
        )
    # The pad band stays between cut end and cut start throughout the remaining
    # toward-chuck traverse. Credit no support on a merely asserted contact flag.
    # Before engagement the tool is at x >= e on chuck/centre supports; after it,
    # chuck and follower are pinned supports with span x+s, and
    # x^2*s^2/(3*(x+s)) increases with x >= 0, so that maximum is at the
    # engagement end of the kept range.
    candidates = []
    if c_high >= e:
        before, before_x = _pinned_factor(max(c_low, e), c_high, span)
        candidates.append(
            (before, chuck + direction * before_x, "before follower engagement")
        )
    if c_low <= e:
        x = min(c_high, e)
        candidates.append(
            (_follower_factor(x, offset), chuck + direction * x, "follower engaged")
        )
    return max(candidates, key=lambda candidate: candidate[0])


def _leading_follower_factor(
    support: dict,
    chuck: float,
    direction: int,
    span: float,
    a: float,
    b: float,
    c_low: float,
    c_high: float,
    offset: float,
    width: float,
) -> tuple[float, float, str]:
    disengage = _number(support.get("disengage_z_mm"), "turning_support.disengage_z_mm")
    d = (disengage - chuck) * direction
    if a <= b or not b <= d < a:
        raise TurningError(
            "leading follower requires toward-chuck traverse and disengagement "
            "within cut before cut start"
        )
    _check_leading_pad(d, offset, width, "")
    # The pad rides ahead of the tool on the uncut diameter from cut start a
    # until disengagement at d (d == b means engaged for the full cut). While
    # engaged, the tool at x is bracketed by the follower at x - s and the
    # tailstock centre at span (r = span - x), giving r^2*s^2/(3*(r + s)),
    # which decreases with x and peaks at max(c_low, d). After disengagement
    # (only when d > b), chuck and centre form a bare pinned span.
    candidates = []
    if c_high > d or d == b:
        x = max(c_low, d)
        candidates.append(
            (
                _follower_factor(span - x, offset),
                chuck + direction * x,
                "follower engaged",
            )
        )
    if d > b and (c_low < d or c_high == d):
        after, after_x = _pinned_factor(c_low, min(c_high, d), span)
        candidates.append(
            (after, chuck + direction * after_x, "after follower disengagement")
        )
    return max(candidates, key=lambda candidate: candidate[0])


def _bending_factor(
    support: dict, start: float, end: float, kept: tuple[float, float]
) -> tuple[float, float, str]:
    """Return maximum delta*EI/F, authored Z and support state at that tool Z.

    The whole traverse is validated against the supports; the maximum is taken
    over ``kept``, the authored Z pair of the retained feature inside it.
    """
    kind, side = _support_header(support, "turning_support")
    chuck = _number(support.get("chuck_z_mm"), "turning_support.chuck_z_mm")
    if start == end:
        raise TurningError("start_z_mm and end_z_mm must describe a nonzero traverse")
    c_start, c_end = kept
    if (
        not min(start, end)
        <= min(c_start, c_end)
        <= max(c_start, c_end)
        <= max(start, end)
    ):
        raise TurningError("kept range must lie within the declared traverse")
    if kind == "chuck_only":
        a, b = start - chuck, end - chuck
        if min(a, b) < 0 < max(a, b):
            raise TurningError(
                "cut crosses chuck support; declare only exposed cut stock"
            )
        z = max((c_start, c_end), key=lambda value: abs(value - chuck))
        return abs(z - chuck) ** 3 / 3, z, "chuck only"
    span, direction = _centre_span(support, chuck, "turning_support")
    a, b = (start - chuck) * direction, (end - chuck) * direction
    if not 0 <= min(a, b) <= max(a, b) <= span:
        raise TurningError("cut must lie within the chuck-to-centre span")
    c_low, c_high = sorted(((c_start - chuck) * direction, (c_end - chuck) * direction))
    if kind == "tailstock":
        factor, x = _pinned_factor(c_low, c_high, span)
        return factor, chuck + direction * x, "chuck and tailstock"
    offset = _positive(support.get("offset_mm"), "turning_support.offset_mm")
    width = _positive(support.get("pad_width_mm"), "turning_support.pad_width_mm")
    if side == "leading":
        return _leading_follower_factor(
            support, chuck, direction, span, a, b, c_low, c_high, offset, width
        )
    return _trailing_follower_factor(
        support, chuck, direction, span, a, b, c_low, c_high, offset, width
    )


def _turning_step(value: object) -> dict:
    """An operation's step turning toward the chuck: step length, load section."""
    step = _table(value, "turning_step")
    _keys(step, {"length_mm", "load_diameter_mm"}, "turning_step")
    return {
        key: _positive(step.get(key), f"turning_step.{key}")
        for key in ("length_mm", "load_diameter_mm")
    }


def step_sequence(cuts: list, load: float) -> str | None:
    """Why a step operation's cuts are not one stepped sequence, or None.

    Every step takes each cut in order before the tool moves toward the
    chuck, so the cuts share one traverse, the first starts from at least
    the load section (what lies beyond the step being cut) and each later cut
    starts where the one before it ended. A pass over a length already
    finished, or from a section thinner than the load, is not a step.
    """
    values = []
    for index, cut in enumerate(cuts, 1):
        keys = ("start_z_mm", "end_z_mm", "start_diameter_mm", "end_diameter_mm")
        numbers = []
        if isinstance(cut, dict) and all(
            type(cut.get(key)) in (int, float) for key in keys
        ):
            try:
                numbers = [float(cut[key]) for key in keys]
            except OverflowError:  # TOML integers are unbounded
                numbers = []
        if len(numbers) != len(keys) or not all(map(math.isfinite, numbers)):
            return f"turning_step: cut {index} needs finite {', '.join(keys)}"
        values.append((cut.get("name", index), *numbers))
    (name, start, end, first, _), *_ = values
    if load > first + 1e-6:
        return (
            f"turning_step.load_diameter_mm: Ø{load:.6g} mm is over the Ø{first:.6g}"
            f" mm the first cut ({name!r}) starts from"
        )
    for (_, _, _, _, ended), (later, z0, z1, began, _) in pairwise(values):
        if abs(z0 - start) > 1e-6 or abs(z1 - end) > 1e-6:
            return (
                f"turning_step: cut {later!r} runs Z {z0:.6g}..{z1:.6g} mm, not "
                f"the operation's one traverse Z {start:.6g}..{end:.6g} mm"
            )
        if abs(began - ended) > 1e-6:
            return (
                f"turning_step: cut {later!r} starts from Ø{began:.6g} mm, not "
                f"the Ø{ended:.6g} mm the cut before it leaves"
            )
    return None


def _stepped_bending(
    per_doc: float,
    x: float,
    ahead: float,
    load_diameter: float,
    end_diameter: float,
    doc: float,
    modulus: float,
) -> tuple[float, float]:
    """Worst radial bending and its pass depth, the tool ``x`` mm from the chuck.

    The finished length outboard of the tool carries no load. Between the
    tool and the chuck lie ``ahead`` mm of the step being cut, which earlier
    passes of that step have turned: a pass ``t`` deep meets it at no less
    than end + 2t (exactly the start diameter for a single pass). The rest,
    to the jaws, is the load section. Over every pass depth up to ``doc``,
    g(t) = t (A + B / (e + 2t)^4): its slope A + B (e - 6t) / (e + 2t)^5 is
    positive below e/6, falls to e/3 and rises towards A after, so the
    maximum is at ``doc`` or at the slope's first root.
    """
    chuck_side = (x**3 - ahead**3) / (3 * modulus * math.pi * load_diameter**4 / 64)
    step_side = 64 * ahead**3 / (3 * modulus * math.pi)

    def bend(t: float) -> float:
        return per_doc * t * (chuck_side + step_side / (end_diameter + 2 * t) ** 4)

    def slope(t: float) -> float:
        return (
            chuck_side
            + step_side * (end_diameter - 6 * t) / (end_diameter + 2 * t) ** 5
        )

    depths = [doc]
    low, high = end_diameter / 6, min(doc, end_diameter / 3)
    if high > low and slope(high) < 0:
        for _ in range(200):
            middle = (low + high) / 2
            if slope(middle) >= 0:
                low = middle
            else:
                high = middle
        depths += [low, high]
    return max((bend(t), t) for t in depths)


def _check_cut(
    cut: dict, support: dict, material: dict, config: dict, step: dict | None = None
) -> None:
    if step is not None and "minimum_diameter_mm" in cut:
        raise TurningError(
            "a step-turned cut takes no minimum_diameter_mm: "
            "turning_step.load_diameter_mm is the section between the holding "
            "and the step"
        )
    numeric = {
        "start_diameter_mm",
        "end_diameter_mm",
        "max_radial_doc_mm",
        "feed_mm_rev",
    }
    if step is None:
        numeric.add("minimum_diameter_mm")
    _cut_keys("longitudinal_turning", cut)
    phase, limit = _phase_and_limit(cut, config["limits"])
    start_z = _number(cut.get("start_z_mm"), "start_z_mm")
    end_z = _number(cut.get("end_z_mm"), "end_z_mm")
    numbers = {
        key: _positive(cut.get(key), key)
        for key in (
            "start_diameter_mm",
            "end_diameter_mm",
            "max_radial_doc_mm",
            "feed_mm_rev",
            "minimum_diameter_mm",
        )
        if key in numeric
    }
    # The author states which part of the traverse is retained; sacrificial
    # stubs, run-in and parted-off ends are traversed but not held to the limit.
    kept = (
        _number(cut.get("kept_start_z_mm"), "kept_start_z_mm"),
        _number(cut.get("kept_end_z_mm"), "kept_end_z_mm"),
    )
    factor, worst_z, support_state = _bending_factor(support, start_z, end_z, kept)
    traverse = _bending_factor(support, start_z, end_z, (start_z, end_z))
    feed = numbers["feed_mm_rev"] / INCH_MM
    force_config = config["force"]
    feed_factor = table_factor(
        feed, force_config["feed_factors"], "feed", "in/rev", "feed-factor"
    )
    # Handbook cutting (tangential) force per mm of radial DOC, in newtons.
    tangential_per_doc = cutting_force_n(
        material["unit_power_hp_min_per_in3"],
        feed_factor,
        force_config[f"{phase}_wear"],
        feed / INCH_MM,
    )
    modulus = material["elastic_modulus_gpa"] * 1000
    total_removal = (numbers["start_diameter_mm"] - numbers["end_diameter_mm"]) / 2
    if not math.isfinite(total_removal) or total_removal <= 0:
        raise TurningError(
            "start_diameter_mm must exceed end_diameter_mm by a finite amount"
        )
    # Maximum DOC does not specify pass order: a full-depth pass may be last.
    # Bound every permitted schedule at the final minimum diameter. Authors
    # can declare individual pass records when a tighter bound is needed.
    doc = min(numbers["max_radial_doc_mm"], total_removal)
    if step is not None:
        _check_stepped(
            step,
            support,
            (start_z, end_z),
            kept,
            worst_z,
            tangential_per_doc * force_config["radial_ratio"],
            tangential_per_doc,
            numbers["end_diameter_mm"],
            doc,
            modulus,
            limit,
        )
        return
    diameter = min(numbers["end_diameter_mm"], numbers["minimum_diameter_mm"])
    inertia = math.pi * diameter**4 / 64
    tangential = tangential_per_doc * doc
    force = tangential * force_config["radial_ratio"]
    rigidity = modulus * inertia
    if not math.isfinite(rigidity) or rigidity <= 0:
        raise TurningError("numerical range exceeded in bending stiffness")
    deflection = force * factor / rigidity
    traverse_deflection = force * traverse[0] / rigidity
    if not all(
        math.isfinite(value)
        for value in (force, factor, deflection, traverse_deflection)
    ):
        raise TurningError("numerical range exceeded in bending estimate")
    if deflection <= limit:
        return
    raise TurningError(
        f"estimated radial bending {deflection:.6g} mm (about {2 * deflection:.6g} mm "
        f"on diameter) exceeds limit {limit:.6g} mm at Z {worst_z:.6g} mm "
        f"({support_state}) over kept Z {kept[0]:.6g}..{kept[1]:.6g} mm; whole "
        f"traverse {traverse_deflection:.6g} mm at Z {traverse[1]:.6g} mm "
        f"({traverse[2]}); radial force {force:.6g} N, tangential {tangential:.6g} N, "
        f"radial DOC {doc:.6g} mm, model diameter {diameter:.6g} mm; static "
        "estimate, not measured diameter error"
    )


def _check_stepped(
    step: dict,
    support: dict,
    traverse: tuple[float, float],
    kept: tuple[float, float],
    worst_z: float,
    radial_per_doc: float,
    tangential_per_doc: float,
    end_diameter: float,
    doc: float,
    modulus: float,
    limit: float,
) -> None:
    """Bend a cut turned in steps toward the chuck, each step finished first.

    Bending only grows as the tool moves out, so the worst step is the one at
    the farthest kept Z; within it, the step ahead of the tool is as long as
    it can be there, no longer than the declared step nor than the traverse
    left toward the chuck.
    """
    chuck = support["chuck_z_mm"]
    start_z, end_z = traverse
    near, far = abs(end_z - chuck), abs(start_z - chuck)
    if far <= near:
        raise TurningError(
            "turning_step: the traverse must run toward the chuck (start_z_mm "
            "farther from it than end_z_mm), the finished length outboard of the tool"
        )
    length = step["length_mm"]
    if length > far - near:
        raise TurningError(
            f"turning_step.length_mm {length:.6g} mm exceeds the "
            f"{far - near:.6g} mm traverse"
        )
    load = step["load_diameter_mm"]
    results = []
    for x in (abs(worst_z - chuck), far):
        ahead = min(length, x - near)
        bending, depth = _stepped_bending(
            radial_per_doc, x, ahead, load, end_diameter, doc, modulus
        )
        if not math.isfinite(bending):
            raise TurningError("numerical range exceeded in bending estimate")
        results.append((bending, depth, ahead))
    (deflection, depth, ahead), (whole, _, _) = results
    if deflection <= limit:
        return
    force = radial_per_doc * depth
    raise TurningError(
        f"estimated radial bending {deflection:.6g} mm (about {2 * deflection:.6g} mm "
        f"on diameter) exceeds limit {limit:.6g} mm at Z {worst_z:.6g} mm "
        f"(chuck only, steps of {length:.6g} mm toward the chuck) over kept Z "
        f"{kept[0]:.6g}..{kept[1]:.6g} mm; whole traverse {whole:.6g} mm at Z "
        f"{start_z:.6g} mm; radial force {force:.6g} N, tangential "
        f"{tangential_per_doc * depth:.6g} N, radial DOC {depth:.6g} mm, load "
        f"section Ø{load:.6g} mm, {ahead:.6g} mm of step ahead of the tool at "
        f"Ø{end_diameter + 2 * depth:.6g} mm or more; static estimate, not "
        "measured diameter error"
    )


def _phase_and_limit(cut: dict, limits_table: dict) -> tuple[str, float]:
    """Validate cut phase and return ``(phase, effective_limit_mm)``."""
    phase = cut.get("phase")
    if phase not in _PHASES:
        raise TurningError("phase: expected rough or finish")
    phase_limit = limits_table[f"{phase}_mm"]
    limit = min(
        phase_limit,
        _positive(cut.get("max_deflection_mm", phase_limit), "max_deflection_mm"),
    )
    return phase, limit


def _cut_keys(kind: str, cut: dict) -> None:
    """Validate cut table keys against ``CUT_ENUM_FIELDS`` and ``CUT_NUMERIC_FIELDS``."""
    _keys(
        cut,
        {"name", *CUT_ENUM_FIELDS[kind], *CUT_NUMERIC_FIELDS[kind]},
        f"{kind} cut",
    )


def _validate_support(support: object, where: str) -> dict:
    """Validate a ``turning_support`` table's structure, numbers, and static geometry."""
    table = _table(support, where)
    kind, side = _support_header(table, where)
    chuck = _number(table.get("chuck_z_mm"), f"{where}.chuck_z_mm")
    if kind == "chuck_only":
        return table
    span, direction = _centre_span(table, chuck, where)
    if kind == "tailstock":
        return table
    assert side is not None
    _follower_static(table, side, chuck, direction, span, where)
    return table


def _chuck_only_z(support: dict, cut_kind: str) -> float:
    """Validate a ``chuck_only`` support table and return ``chuck_z_mm``."""
    kind = support.get("kind")
    if kind not in SUPPORT_KINDS:
        raise TurningError(
            "turning_support.kind: expected chuck_only, tailstock or follower"
        )
    if kind != "chuck_only":
        raise TurningError(
            f"{cut_kind} requires chuck_only support, not {kind} "
            "(withdraw tailstock/follower or declare operation turning_support)"
        )
    _keys(support, support_keys("chuck_only", None), "turning_support")
    return _number(support.get("chuck_z_mm"), "turning_support.chuck_z_mm")


def _point_bending_factor(
    support: dict,
    cut_z: float,
    *,
    allowed_supports: tuple[str, ...],
    cut_kind: str,
) -> tuple[float, float, str]:
    """Return ``(delta*EI/F, overhang_from_chuck_mm, support_state)`` at ``cut_z``."""
    kind = support.get("kind")
    if kind not in SUPPORT_KINDS:
        raise TurningError(
            "turning_support.kind: expected chuck_only, tailstock or follower"
        )
    if allowed_supports == ("chuck_only",) or kind == "chuck_only":
        chuck = _chuck_only_z(support, cut_kind)
        overhang = abs(cut_z - chuck)
        if overhang == 0:
            raise TurningError("cut_z_mm must differ from chuck_z_mm")
        return overhang**3 / 3, overhang, "chuck only"
    if kind not in allowed_supports:
        raise TurningError(
            f"{cut_kind} supports {' or '.join(allowed_supports)}, not {kind}"
        )
    _, side = _support_header(support, "turning_support")
    chuck = _number(support.get("chuck_z_mm"), "turning_support.chuck_z_mm")
    span, direction = _centre_span(support, chuck, "turning_support")
    x = (cut_z - chuck) * direction
    if not 0 < x < span:
        raise TurningError("cut_z_mm must lie strictly within the chuck-to-centre span")
    if kind == "tailstock":
        factor, _ = _pinned_factor(x, x, span)
        return factor, x, "chuck and tailstock"
    assert side is not None
    return _point_follower_factor(support, side, chuck, direction, span, x)


def _bounded_feed_factor(
    value_in: float, factors: list[list[float]], quantity: str, unit: str
) -> tuple[float, float, bool]:
    """Table 4 factor; values below the first row bound conservatively at row 1."""
    if value_in < factors[0][0]:
        return factors[0][0], factors[0][1], True
    return (
        value_in,
        table_factor(value_in, factors, quantity, unit, "feed-factor"),
        False,
    )


def _check_parting_or_grooving(
    kind: str, cut: dict, support: dict, material: dict, config: dict
) -> None:
    """Screen a parting or grooving plunge for overhang, blade reach/rigidity,
    and workpiece (+ optional blade) deflection."""
    parting = kind == "parting"
    _cut_keys(kind, cut)
    _, limit = _phase_and_limit(cut, config["limits"])
    cut_z = _number(cut.get("cut_z_mm"), "cut_z_mm")
    start_dia = _positive(cut.get("start_diameter_mm"), "start_diameter_mm")
    if parting:
        end_dia = (
            _number(cut["end_diameter_mm"], "end_diameter_mm", minimum=0.0)
            if "end_diameter_mm" in cut
            else 0.0
        )
    else:
        end_dia = _positive(cut.get("end_diameter_mm"), "end_diameter_mm")
    if not math.isfinite(start_dia - end_dia) or start_dia <= end_dia:
        raise TurningError(
            "start_diameter_mm must exceed end_diameter_mm by a finite amount"
        )
    feed_mm = _positive(cut.get("feed_mm_rev"), "feed_mm_rev")
    blade_width = _positive(cut.get("blade_width_mm"), "blade_width_mm")
    blade_stickout = _positive(cut.get("blade_stickout_mm"), "blade_stickout_mm")
    blade_height = None
    blade_material = None
    if "blade_height_mm" in cut:
        blade_height = _positive(cut["blade_height_mm"], "blade_height_mm")
        blade_material = cut.get("blade_material", "steel")
        if blade_material not in TOOL_MATERIALS:
            raise TurningError("blade_material: expected steel or carbide")
    elif "blade_material" in cut:
        raise TurningError("blade_material requires blade_height_mm")
    factor, overhang, support_state = _point_bending_factor(
        support,
        cut_z,
        allowed_supports=("chuck_only",) if parting else ("chuck_only", "tailstock"),
        cut_kind=kind,
    )
    if parting:
        work_dia = (
            min(
                start_dia,
                _positive(cut["minimum_diameter_mm"], "minimum_diameter_mm"),
            )
            if "minimum_diameter_mm" in cut
            else start_dia
        )
        if end_dia >= work_dia:
            raise TurningError(
                f"end_diameter_mm (bore Ø{end_dia:.6g} mm) must be smaller than "
                f"workpiece section Ø{work_dia:.6g} mm"
            )
        inertia = math.pi * (work_dia**4 - end_dia**4) / 64
    else:
        work_dia = (
            min(
                end_dia,
                _positive(cut["minimum_diameter_mm"], "minimum_diameter_mm"),
            )
            if "minimum_diameter_mm" in cut
            else end_dia
        )
        inertia = math.pi * work_dia**4 / 64
    pcfg = config["parting"]
    cut_depth = (start_dia - end_dia) / 2
    min_stickout = cut_depth + pcfg["blade_clearance_mm"]
    if blade_stickout < min_stickout * (1 - _EDGE):
        raise TurningError(
            f"blade_stickout_mm {blade_stickout:.6g} mm is less than radial cut "
            f"depth {cut_depth:.6g} mm plus blade_clearance_mm "
            f"{pcfg['blade_clearance_mm']:g} mm ({min_stickout:.6g} mm)"
        )
    stickout_ratio = blade_stickout / blade_width
    if stickout_ratio > pcfg["blade_stickout_width_max"] * (1 + _EDGE):
        raise TurningError(
            f"blade stickout/width {stickout_ratio:.3g} "
            f"({blade_stickout:.6g} / {blade_width:.6g} mm) exceeds "
            f"parting.blade_stickout_width_max {pcfg['blade_stickout_width_max']:g}"
        )
    if parting:
        overhang_ld = overhang / work_dia
        if overhang_ld > pcfg["overhang_ld_max"] * (1 + _EDGE):
            raise TurningError(
                f"parting overhang {overhang:.6g} mm on Ø{work_dia:.6g} mm "
                f"(L/D {overhang_ld:.3g}) exceeds parting.overhang_ld_max "
                f"{pcfg['overhang_ld_max']:g}"
            )
    eff_feed_in, feed_factor, bounded = _bounded_feed_factor(
        feed_mm / INCH_MM, config["force"]["feed_factors"], "feed", "in/rev"
    )
    tangential = cutting_force_n(
        material["unit_power_hp_min_per_in3"],
        feed_factor,
        pcfg["wear"],
        (blade_width / INCH_MM) * eff_feed_in,
    )
    radial = tangential * pcfg["radial_ratio"]
    transverse = math.hypot(tangential, radial)
    if not all(math.isfinite(v) for v in (tangential, radial, transverse)):
        raise TurningError("numerical range exceeded in bending estimate")
    modulus = material["elastic_modulus_gpa"] * 1000
    rigidity = modulus * inertia
    if not math.isfinite(rigidity) or rigidity <= 0:
        raise TurningError("numerical range exceeded in bending stiffness")
    work_deflection = transverse * factor / rigidity
    blade_deflection = 0.0
    if blade_height is not None:
        e_blade = pcfg[f"{blade_material}_modulus_gpa"] * 1000
        i_vert = blade_width * blade_height**3 / 12
        i_lat = blade_height * blade_width**3 / 12
        blade_rigidity = e_blade * i_vert
        lat_rigidity = e_blade * i_lat
        if (
            not math.isfinite(blade_rigidity)
            or blade_rigidity <= 0
            or not math.isfinite(lat_rigidity)
            or lat_rigidity <= 0
        ):
            raise TurningError("numerical range exceeded in blade stiffness")
        weak_rigidity = min(blade_rigidity, lat_rigidity)
        p_cr = math.pi**2 * weak_rigidity / (4 * blade_stickout**2)
        allowable_plunge = p_cr / pcfg["buckling_safety_factor"]
        if not math.isfinite(p_cr) or not math.isfinite(allowable_plunge):
            raise TurningError("numerical range exceeded in blade buckling estimate")
        if radial > allowable_plunge:
            raise TurningError(
                f"blade plunge thrust {radial:.6g} N exceeds Euler buckling "
                f"limit {allowable_plunge:.6g} N (critical load {p_cr:.6g} N / "
                f"safety factor {pcfg['buckling_safety_factor']:g}) for "
                f"{blade_material} blade {blade_width:.6g} × {blade_height:.6g} mm "
                f"at {blade_stickout:.6g} mm stickout"
            )
        blade_deflection = tangential * blade_stickout**3 / (3 * blade_rigidity)
    total = work_deflection + blade_deflection
    if not all(math.isfinite(v) for v in (work_deflection, blade_deflection, total)):
        raise TurningError("numerical range exceeded in bending estimate")
    if total <= limit:
        return
    parts = [
        (
            f"estimated {kind} deflection {total:.6g} mm exceeds limit {limit:.6g} mm "
            f"at Z {cut_z:.6g} mm ({support_state})"
        )
    ]
    if blade_height is not None:
        parts.append(
            f"workpiece {work_deflection:.6g} mm + {blade_material} blade "
            f"{blade_deflection:.6g} mm"
        )
    section_text = (
        f"annulus OD Ø{work_dia:.6g} / bore Ø{end_dia:.6g} mm"
        if parting and end_dia > 0
        else f"model diameter {work_dia:.6g} mm"
    )
    force_text = (
        f"transverse force {transverse:.6g} N "
        f"(tangential {tangential:.6g} N, plunge {radial:.6g} N)"
    )
    if bounded:
        first_feed = config["force"]["feed_factors"][0][0]
        force_text += f" (bounded at the {first_feed:g} in/rev table row)"
    parts.append(
        f"{force_text}, blade width {blade_width:.6g} mm, {section_text}; "
        "static estimate, not measured error"
    )
    raise TurningError("; ".join(parts))


def _check_boring(
    cut: dict, support: dict | None, material: dict, config: dict
) -> None:
    """Screen internal boring: bore clearance, bar reach, bar L/D (steel vs
    carbide), bar bending, and optional annular workpiece bending in series."""
    _cut_keys("boring", cut)
    phase, limit = _phase_and_limit(cut, config["limits"])
    start_dia = _positive(cut.get("start_diameter_mm"), "start_diameter_mm")
    end_dia = _positive(cut.get("end_diameter_mm"), "end_diameter_mm")
    if not math.isfinite(end_dia - start_dia) or end_dia <= start_dia:
        raise TurningError(
            "end_diameter_mm must exceed start_diameter_mm by a finite amount"
        )
    bore_depth = _positive(cut.get("bore_depth_mm"), "bore_depth_mm")
    bar_dia = _positive(cut.get("bar_diameter_mm"), "bar_diameter_mm")
    bar_stickout = _positive(cut.get("bar_stickout_mm"), "bar_stickout_mm")
    bar_material = cut.get("bar_material")
    if bar_material not in TOOL_MATERIALS:
        raise TurningError("bar_material: expected steel or carbide")
    max_doc = _positive(cut.get("max_radial_doc_mm"), "max_radial_doc_mm")
    feed_mm = _positive(cut.get("feed_mm_rev"), "feed_mm_rev")
    chuck_z = _chuck_only_z(support, "boring") if support is not None else None
    has_od = "workpiece_od_mm" in cut
    has_z = "cut_z_mm" in cut
    if has_od != has_z:
        raise TurningError("workpiece_od_mm and cut_z_mm must be declared together")
    work_od = None
    cut_z = None
    work_overhang = 0.0
    if has_od:
        if chuck_z is None:
            raise TurningError("workpiece_od_mm and cut_z_mm require turning_support")
        work_od = _positive(cut["workpiece_od_mm"], "workpiece_od_mm")
        cut_z = _number(cut["cut_z_mm"], "cut_z_mm")
        if work_od <= end_dia:
            raise TurningError(
                f"workpiece_od_mm Ø{work_od:.6g} mm must exceed end_diameter_mm "
                f"Ø{end_dia:.6g} mm"
            )
        work_overhang = abs(cut_z - chuck_z)
        if work_overhang == 0:
            raise TurningError("cut_z_mm must differ from chuck_z_mm")
    bcfg = config["boring"]
    min_pilot = bar_dia * bcfg["min_bore_ratio"]
    if start_dia < min_pilot * (1 - _EDGE):
        raise TurningError(
            f"starting bore Ø{start_dia:.6g} mm is below boring.min_bore_ratio "
            f"{bcfg['min_bore_ratio']:g} × bar Ø{bar_dia:.6g} mm ({min_pilot:.6g} mm)"
        )
    min_stickout = bore_depth + bcfg["holder_clearance_mm"]
    if bar_stickout < min_stickout * (1 - _EDGE):
        raise TurningError(
            f"bar_stickout_mm {bar_stickout:.6g} mm is less than bore_depth_mm "
            f"{bore_depth:.6g} mm plus holder_clearance_mm "
            f"{bcfg['holder_clearance_mm']:g} mm ({min_stickout:.6g} mm)"
        )
    ld = bar_stickout / bar_dia
    max_ld = bcfg[f"{bar_material}_max_ld"]
    if ld > max_ld * (1 + _EDGE):
        raise TurningError(
            f"{bar_material} boring bar L/D {ld:.3g} "
            f"({bar_stickout:.6g} / Ø{bar_dia:.6g} mm) exceeds "
            f"boring.{bar_material}_max_ld {max_ld:g}"
        )
    total_removal = (end_dia - start_dia) / 2
    doc = min(max_doc, total_removal)
    feed_in = feed_mm / INCH_MM
    force_config = config["force"]
    feed_factor = table_factor(
        feed_in, force_config["feed_factors"], "feed", "in/rev", "feed-factor"
    )
    tangential = cutting_force_n(
        material["unit_power_hp_min_per_in3"],
        feed_factor,
        force_config[f"{phase}_wear"],
        (doc / INCH_MM) * feed_in,
    )
    radial = tangential * bcfg["radial_ratio"]
    bar_modulus = bcfg[f"{bar_material}_modulus_gpa"] * 1000
    bar_inertia = math.pi * bar_dia**4 / 64
    bar_rigidity = bar_modulus * bar_inertia
    if not math.isfinite(bar_rigidity) or bar_rigidity <= 0:
        raise TurningError("numerical range exceeded in boring-bar stiffness")
    bar_deflection = radial * bar_stickout**3 / (3 * bar_rigidity)
    work_deflection = 0.0
    if work_od is not None:
        work_inertia = math.pi * (work_od**4 - end_dia**4) / 64
        work_rigidity = (material["elastic_modulus_gpa"] * 1000) * work_inertia
        if not math.isfinite(work_rigidity) or work_rigidity <= 0:
            raise TurningError("numerical range exceeded in workpiece stiffness")
        work_deflection = radial * work_overhang**3 / (3 * work_rigidity)
    total = bar_deflection + work_deflection
    if not all(
        math.isfinite(v)
        for v in (tangential, radial, bar_deflection, work_deflection, total)
    ):
        raise TurningError("numerical range exceeded in boring deflection estimate")
    if total <= limit:
        return
    parts = [
        (
            f"estimated radial boring deflection {total:.6g} mm "
            f"(about {2 * total:.6g} mm on bore diameter) exceeds limit {limit:.6g} mm"
        )
    ]
    if work_od is not None:
        parts.append(
            f"{bar_material} bar {bar_deflection:.6g} mm + workpiece "
            f"{work_deflection:.6g} mm at Z {cut_z:.6g} mm "
            f"(annulus OD Ø{work_od:.6g} / bore Ø{end_dia:.6g} mm)"
        )
    parts.append(
        f"{bar_material} bar Ø{bar_dia:.6g} mm at {bar_stickout:.6g} mm stickout "
        f"(L/D {ld:.3g}), radial force {radial:.6g} N, tangential {tangential:.6g} N, "
        f"radial DOC {doc:.6g} mm; static estimate, not measured diameter error"
    )
    raise TurningError("; ".join(parts))


def _check_facing(cut: dict, support: dict, material: dict, config: dict) -> None:
    """Screen end facing (chuck_only) or shoulder facing (chuck_only / tailstock / follower)."""
    _cut_keys("facing", cut)
    fcfg = config["facing"]
    phase, limit = _phase_and_limit(cut, fcfg)
    cut_z = _number(cut.get("cut_z_mm"), "cut_z_mm")
    start_dia = _positive(cut.get("start_diameter_mm"), "start_diameter_mm")
    end_dia = (
        _number(cut["end_diameter_mm"], "end_diameter_mm", minimum=0.0)
        if "end_diameter_mm" in cut
        else 0.0
    )
    if not math.isfinite(start_dia - end_dia) or start_dia <= end_dia:
        raise TurningError(
            "start_diameter_mm must exceed end_diameter_mm by a finite amount"
        )
    axial_doc = _positive(cut.get("max_axial_doc_mm"), "max_axial_doc_mm")
    feed_mm = _positive(cut.get("feed_mm_rev"), "feed_mm_rev")
    factor, overhang, support_state = _point_bending_factor(
        support,
        cut_z,
        allowed_supports=("chuck_only", "tailstock", "follower"),
        cut_kind="facing",
    )
    if support["kind"] in {"tailstock", "follower"} and end_dia == 0.0:
        raise TurningError(
            f"facing to centre (end_diameter_mm = 0) contradicts {support['kind']} "
            "support; declare positive end_diameter_mm for shoulder facing or "
            "chuck_only turning_support"
        )
    base_dia = end_dia if support["kind"] in {"tailstock", "follower"} else start_dia
    work_dia = (
        min(base_dia, _positive(cut["minimum_diameter_mm"], "minimum_diameter_mm"))
        if "minimum_diameter_mm" in cut
        else base_dia
    )
    if support["kind"] == "chuck_only":
        overhang_ld = overhang / work_dia
        if overhang_ld > fcfg["overhang_ld_max"] * (1 + _EDGE):
            raise TurningError(
                f"facing overhang {overhang:.6g} mm on Ø{work_dia:.6g} mm "
                f"(L/D {overhang_ld:.3g}) exceeds facing.overhang_ld_max "
                f"{fcfg['overhang_ld_max']:g}"
            )
    feed_in = feed_mm / INCH_MM
    force_config = config["force"]
    feed_factor = table_factor(
        feed_in, force_config["feed_factors"], "feed", "in/rev", "feed-factor"
    )
    tangential = cutting_force_n(
        material["unit_power_hp_min_per_in3"],
        feed_factor,
        force_config[f"{phase}_wear"],
        (axial_doc / INCH_MM) * feed_in,
    )
    radial = tangential * fcfg["radial_ratio"]
    transverse = math.hypot(tangential, radial)
    inertia = math.pi * work_dia**4 / 64
    rigidity = (material["elastic_modulus_gpa"] * 1000) * inertia
    if not math.isfinite(rigidity) or rigidity <= 0:
        raise TurningError("numerical range exceeded in bending stiffness")
    deflection = transverse * factor / rigidity
    if not all(math.isfinite(v) for v in (tangential, radial, transverse, deflection)):
        raise TurningError("numerical range exceeded in facing deflection estimate")
    if deflection <= limit:
        return
    raise TurningError(
        f"estimated transverse facing bending {deflection:.6g} mm exceeds limit "
        f"{limit:.6g} mm at Z {cut_z:.6g} mm ({support_state}); transverse force "
        f"{transverse:.6g} N (tangential {tangential:.6g} N, radial {radial:.6g} N), "
        f"axial DOC {axial_doc:.6g} mm, model diameter {work_dia:.6g} mm; "
        "static estimate, not measured flatness error"
    )


def _check_threading(cut: dict, support: dict, material: dict, config: dict) -> None:
    """Screen external single-point V-threading: pass-depth fraction and
    workpiece radial bending over the threaded traverse."""
    _cut_keys("threading", cut)
    tcfg = config["threading"]
    phase, limit = _phase_and_limit(cut, tcfg)
    start_z = _number(cut.get("start_z_mm"), "start_z_mm")
    end_z = _number(cut.get("end_z_mm"), "end_z_mm")
    has_ks = "kept_start_z_mm" in cut
    has_ke = "kept_end_z_mm" in cut
    if has_ks != has_ke:
        raise TurningError(
            "kept_start_z_mm and kept_end_z_mm must be declared together"
        )
    kept = (
        (
            _number(cut["kept_start_z_mm"], "kept_start_z_mm"),
            _number(cut["kept_end_z_mm"], "kept_end_z_mm"),
        )
        if has_ks
        else (start_z, end_z)
    )
    major_dia = _positive(cut.get("major_diameter_mm"), "major_diameter_mm")
    pitch = _positive(cut.get("pitch_mm"), "pitch_mm")
    pass_depth = _positive(cut.get("max_pass_depth_mm"), "max_pass_depth_mm")
    factor, worst_z, support_state = _bending_factor(support, start_z, end_z, kept)
    traverse = (
        _bending_factor(support, start_z, end_z, (start_z, end_z))
        if has_ks
        else (factor, worst_z, support_state)
    )
    thread_depth = tcfg["depth_factor"] * pitch
    root_dia = major_dia - 2 * thread_depth
    if not math.isfinite(root_dia) or root_dia <= 0:
        raise TurningError(
            f"pitch_mm {pitch:.6g} mm (thread depth {thread_depth:.6g} mm) leaves "
            f"nonpositive root diameter on major_diameter_mm Ø{major_dia:.6g} mm"
        )
    fraction = tcfg[f"{phase}_pass_depth_fraction"]
    allowed_pass = thread_depth * fraction
    if pass_depth > allowed_pass * (1 + _EDGE):
        raise TurningError(
            f"max_pass_depth_mm {pass_depth:.6g} mm exceeds "
            f"threading.{phase}_pass_depth_fraction {fraction:g} × thread depth "
            f"{thread_depth:.6g} mm ({allowed_pass:.6g} mm) for pitch {pitch:.6g} mm"
        )
    dd = min(pass_depth, thread_depth)
    force_config = config["force"]
    eff_in, feed_factor, bounded = _bounded_feed_factor(
        dd / INCH_MM, force_config["feed_factors"], "pass depth", "in"
    )
    eff_dd = min(eff_in * INCH_MM, thread_depth) if bounded else dd
    flank_tan = math.tan(math.radians(tcfg["flank_half_angle_deg"]))
    area_mm2 = eff_dd * (2 * thread_depth - eff_dd) * flank_tan
    tangential = cutting_force_n(
        material["unit_power_hp_min_per_in3"],
        feed_factor,
        force_config[f"{phase}_wear"],
        area_mm2 / (INCH_MM**2),
    )
    radial = tangential * tcfg["radial_ratio"]
    diameter = (
        min(root_dia, _positive(cut["minimum_diameter_mm"], "minimum_diameter_mm"))
        if "minimum_diameter_mm" in cut
        else root_dia
    )
    inertia = math.pi * diameter**4 / 64
    rigidity = (material["elastic_modulus_gpa"] * 1000) * inertia
    if not math.isfinite(rigidity) or rigidity <= 0:
        raise TurningError("numerical range exceeded in bending stiffness")
    deflection = radial * factor / rigidity
    traverse_deflection = radial * traverse[0] / rigidity if has_ks else deflection
    if not all(
        math.isfinite(v) for v in (tangential, radial, deflection, traverse_deflection)
    ):
        raise TurningError("numerical range exceeded in threading deflection estimate")
    if deflection <= limit:
        return
    bound_note = (
        f" (bounded at the {force_config['feed_factors'][0][0]:g} in table row)"
        if bounded
        else ""
    )
    span_note = (
        f"over kept Z {kept[0]:.6g}..{kept[1]:.6g} mm; whole traverse "
        f"{traverse_deflection:.6g} mm at Z {traverse[1]:.6g} mm ({traverse[2]})"
        if has_ks
        else f"over Z {start_z:.6g}..{end_z:.6g} mm"
    )
    dia_label = "model diameter" if diameter < root_dia else "model root diameter"
    raise TurningError(
        f"estimated radial threading bending {deflection:.6g} mm "
        f"(about {2 * deflection:.6g} mm on pitch diameter) exceeds limit "
        f"{limit:.6g} mm at Z {worst_z:.6g} mm ({support_state}) {span_note}; "
        f"radial force {radial:.6g} N, tangential {tangential:.6g} N{bound_note}, "
        f"pass depth {pass_depth:.6g} mm, pitch {pitch:.6g} mm, {dia_label} "
        f"{diameter:.6g} mm; static estimate, not measured pitch-diameter error"
    )


def check_turning_deflection(plan: LoadedPlan, config: dict) -> None:
    """Refuse missing declared coverage or excessive bending; emit nothing on pass.

    ``config`` is :func:`load_config`'s result, parsed once per render.
    """
    try:
        operation_number = 0
        for setup_index, setup in enumerate(plan.data["setups"], 1):
            where = f"setup {setup_index} ({setup.get('title', 'untitled')})"
            machine = setup.get("machine_kind")
            if machine not in {"lathe", "other"}:
                raise TurningError(f"{where}: machine_kind must declare lathe or other")
            if machine == "other" and "turning_support" in setup:
                raise TurningError(
                    f"{where}: machine_kind other contradicts turning_support"
                )
            setup_support_used = False
            for operation in setup["operations"]:
                operation_number += 10
                op_where = f"{where}, Op {operation_number}"
                kind = operation.get("cut_kind")
                if machine == "other":
                    if (
                        (kind is not None and kind != "other")
                        or "turning_cuts" in operation
                        or "turning_step" in operation
                        or "turning_support" in operation
                    ):
                        raise TurningError(
                            f"{op_where}: machine_kind other contradicts turning data"
                        )
                    continue
                if kind not in CUT_KINDS:
                    choices = ", ".join(sorted(CUT_KINDS))
                    raise TurningError(
                        f"{op_where}: cut_kind must declare one of {choices}"
                    )
                if kind == "other":
                    for key in ("turning_cuts", "turning_step", "turning_support"):
                        if key in operation:
                            raise TurningError(
                                f"{op_where}: cut_kind other contradicts {key}"
                            )
                    continue
                if kind != "longitudinal_turning" and "turning_step" in operation:
                    raise TurningError(
                        f"{op_where}: cut_kind {kind} contradicts turning_step"
                    )
                cuts = operation.get("turning_cuts")
                if not isinstance(cuts, list) or not cuts:
                    raise TurningError(
                        f"{op_where}: missing nonempty turning_cuts coverage"
                    )
                has_op_support = "turning_support" in operation
                if kind == "boring":
                    if has_op_support:
                        support = _table(
                            operation["turning_support"], f"{op_where}.turning_support"
                        )
                    elif "turning_support" in setup:
                        support = _table(
                            setup["turning_support"], f"{op_where}.turning_support"
                        )
                        setup_support_used = True
                    else:
                        support = None
                else:
                    if has_op_support:
                        raw_support = operation["turning_support"]
                    else:
                        raw_support = setup.get("turning_support")
                        setup_support_used = True
                    support = _table(raw_support, f"{op_where}.turning_support")
                name = materials.resolve(
                    "turning_material", plan.data, setup, operation
                )
                if not isinstance(name, str) or name not in config["materials"]:
                    raise TurningError(
                        f"{op_where}: turning_material {name!r} must select a "
                        "configured material"
                    )
                material = config["materials"][name]
                step = None
                if "turning_step" in operation:
                    try:
                        step = _turning_step(operation["turning_step"])
                    except TurningError as error:
                        raise TurningError(f"{op_where}.{error}") from error
                    if support.get("kind") != "chuck_only":
                        raise TurningError(
                            f"{op_where}.turning_step: step turning toward the "
                            "chuck needs chuck_only support; a tailstock or "
                            "follower would load the finished length outboard of "
                            "the tool"
                        )
                if step is not None:
                    problem = step_sequence(cuts, step["load_diameter_mm"])
                    if problem is not None:
                        raise TurningError(f"{op_where}.{problem}")
                for cut_index, cut in enumerate(cuts, 1):
                    cut = _table(cut, f"{op_where}, cut {cut_index}")
                    cut_name = cut.get("name")
                    if not isinstance(cut_name, str) or not cut_name.strip():
                        raise TurningError(f"{op_where}, cut {cut_index}: missing name")
                    try:
                        if kind == "longitudinal_turning":
                            _check_cut(cut, support, material, config, step)
                        elif kind in {"parting", "grooving"}:
                            _check_parting_or_grooving(
                                kind, cut, support, material, config
                            )
                        elif kind == "boring":
                            _check_boring(cut, support, material, config)
                        elif kind == "facing":
                            _check_facing(cut, support, material, config)
                        else:
                            _check_threading(cut, support, material, config)
                    except (TurningError, ArithmeticError) as error:
                        raise TurningError(
                            f"{op_where}, cut {cut_name!r}: {error}"
                        ) from error
            if (
                machine == "lathe"
                and "turning_support" in setup
                and not setup_support_used
            ):
                _validate_support(setup["turning_support"], f"{where}.turning_support")
    except TurningError as error:
        raise TurningError(f"turning_deflection: {error}. {_DISABLE}") from error
