"""Tests for built-in and custom TOML rendering profiles."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from prechips import checks
from prechips.checks import Check, Stage
from prechips.profiles import HOBBY, PRO, ProfileError, load_profile
from prechips.traveler import LoadedPlan


def test_builtin_profile_check_membership():
    assert {"op_references", "drill_entry", "work_lines"} <= PRO.enforce
    assert "setup_diagrams" not in PRO.enforce
    assert "diagram_clipping" not in PRO.enforce
    assert {"setup_diagrams", "diagram_clipping"} <= HOBBY.enforce
    assert PRO.enforce < HOBBY.enforce


def test_custom_profile_diagram_clipping_requires_setup_diagrams_feature(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text(
        'name = "Bad"\nfeatures = []\nenforce = ["diagram_clipping"]\n',
        encoding="utf-8",
    )
    with pytest.raises(
        ProfileError, match="diagram_clipping requires setup_diagrams in features"
    ):
        load_profile(str(bad))

    good = tmp_path / "good.toml"
    good.write_text(
        'name = "Good"\nfeatures = ["setup_diagrams"]\nenforce = ["diagram_clipping"]\n',
        encoding="utf-8",
    )
    loaded = load_profile(str(good))
    assert loaded.enforce == frozenset({"diagram_clipping"})


@pytest.mark.parametrize("field", ["max_work_lines", "max_check_lines"])
@pytest.mark.parametrize("bad", ["0", "-2", "1.5", "true", '"6"'])
def test_custom_profile_validates_line_caps(tmp_path, field, bad):
    profile = tmp_path / "caps.toml"
    profile.write_text(
        f'name = "Caps"\nfeatures = []\nenforce = ["work_lines"]\n{field} = {bad}\n',
        encoding="utf-8",
    )
    with pytest.raises(
        ProfileError, match=f"profile.{field}: expected a positive integer"
    ):
        load_profile(str(profile))


def test_custom_profile_loads_positive_line_caps(tmp_path):
    profile = tmp_path / "caps.toml"
    profile.write_text(
        'name = "Caps"\nfeatures = []\nenforce = ["work_lines"]\n'
        "max_work_lines = 6\nmax_check_lines = 4\n",
        encoding="utf-8",
    )
    loaded = load_profile(str(profile))
    assert loaded.max_work_lines == 6
    assert loaded.max_check_lines == 4


def test_post_render_check_still_receives_configured_argument(monkeypatch):
    seen: list[tuple] = []

    def fake_check(*args):
        seen.append(args)

    monkeypatch.setitem(
        checks.CHECKS,
        "dummy_post",
        Check(
            module="prechips._dummy_post",
            config="profile",
            stage=Stage.POST_RENDER,
        ),
    )
    monkeypatch.setattr(
        checks, "import_module", lambda _name: SimpleNamespace(check=fake_check)
    )
    plan = LoadedPlan({}, Path("plan.toml"), None, {}, None, {})
    checks.run("dummy_post", plan, profile=HOBBY, html="<html/>")
    assert seen == [(plan, HOBBY, "<html/>")]
