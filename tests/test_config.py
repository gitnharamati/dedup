"""Settings: defaults, checks with clear messages, and saving without losing anything."""

import json
import os

import pytest

import dedup_config as dc
from dedup_config import APP_ROOT, DEFAULTS, ConfigError, load_config, save_settings, to_local_path


def test_no_file_means_defaults(app_folder):
    cfg = load_config()
    assert cfg.as_dict() == DEFAULTS
    assert not cfg.exists
    assert cfg.dups_dir == (app_folder / "dups").resolve()
    assert cfg.history_file == (app_folder / "history.db").resolve()


def test_example_file_lists_every_default():
    example = json.loads((APP_ROOT / "config.example.json").read_text(encoding="utf-8"))
    assert {k: v for k, v in example.items() if not k.startswith("_")} == DEFAULTS


def test_file_overrides_defaults_and_ignores_notes(config):
    config(keep="newest", _comment="mine")
    cfg = load_config()
    assert cfg["keep"] == "newest"
    assert cfg["min_size"] == DEFAULTS["min_size"]
    assert cfg.warnings == []


def test_unknown_setting_is_a_warning_not_an_error(config):
    config(kepe="newest")
    assert "kepe" in load_config().warnings[0]


@pytest.mark.parametrize("key, value", [
    ("keep", "biggest"), ("cli_action", "delete"), ("web_action", "burn"),
    ("min_size", -1), ("min_size", "10"), ("min_size", True), ("web_port", 0), ("web_port", 70000),
    ("exclude_dirs", ".git"), ("exclude_files", [1]), ("skip_hidden", "no"), ("dups_dir", "  "),
])
def test_bad_values_name_the_setting(config, key, value):
    config(**{key: value})
    with pytest.raises(ConfigError, match=key):
        load_config()


def test_command_line_can_never_be_set_to_delete():
    assert "delete" not in dc.CLI_ACTIONS


def test_broken_json_says_where(app_folder):
    (app_folder / "config.json").write_text('{\n "keep": "newest",,\n}', encoding="utf-8")
    with pytest.raises(ConfigError, match="line 2"):
        load_config()


def test_json_must_be_an_object(app_folder):
    (app_folder / "config.json").write_text("[1]", encoding="utf-8")
    with pytest.raises(ConfigError, match="object"):
        load_config()


def test_file_saved_by_notepad_with_bom(app_folder):
    (app_folder / "config.json").write_text('{"keep": "shortest"}', encoding="utf-8-sig")
    assert load_config()["keep"] == "shortest"


def test_explicit_file_wins_over_environment(tmp_path, monkeypatch):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text('{"keep": "newest"}', encoding="utf-8")
    b.write_text('{"keep": "shortest"}', encoding="utf-8")
    monkeypatch.setenv("DEDUP_CONFIG", str(a))
    assert load_config()["keep"] == "newest"
    assert load_config(str(b))["keep"] == "shortest"


def test_missing_explicit_file_is_an_error(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(str(tmp_path / "nope.json"))


def test_changing_a_loaded_copy_doesnt_change_the_defaults():
    load_config().as_dict()["exclude_dirs"].append("x")
    load_config()["exclude_dirs"].append("y")
    assert not {"x", "y"} & set(DEFAULTS["exclude_dirs"])


# --- saving --------------------------------------------------------------------------------------

def test_save_keeps_other_settings_and_notes(config, app_folder):
    config(_comment="mine", min_size=5)
    save_settings({"keep": "newest"})
    saved = json.loads((app_folder / "config.json").read_text(encoding="utf-8"))
    assert saved == {"_comment": "mine", "min_size": 5, "keep": "newest"}


def test_invalid_save_leaves_the_file_alone(config, app_folder):
    config(keep="newest")
    before = (app_folder / "config.json").read_bytes()
    for bad in ({"keep": "biggest"}, {"nope": 1}):
        with pytest.raises(ConfigError):
            save_settings(bad)
    assert (app_folder / "config.json").read_bytes() == before
    assert [p.name for p in app_folder.iterdir()] == ["config.json"]     # no temporary files left


def test_saving_dups_dir_creates_it_empty(tmp_path):
    target = tmp_path / "new" / "dups"
    assert save_settings({"dups_dir": str(target)}).dups_dir == target.resolve()
    assert list(target.iterdir()) == []


def test_dups_dir_cant_be_a_file(make):
    with pytest.raises(ConfigError, match="Not a folder"):
        save_settings({"dups_dir": str(make("file.txt"))})


def test_init_config_never_overwrites():
    dc.write_default_config()
    assert load_config().as_dict() == DEFAULTS
    with pytest.raises(ConfigError, match="already exists"):
        dc.write_default_config()


# --- paths ---------------------------------------------------------------------------------------

def test_quoted_and_relative_paths(tmp_path):
    assert to_local_path(f'"{tmp_path}"') == tmp_path.resolve()
    assert to_local_path("sub", base=tmp_path) == (tmp_path / "sub").resolve()


def test_empty_path():
    with pytest.raises(ValueError, match="No path"):
        to_local_path('  ""  ')


@pytest.mark.skipif(os.name == "nt", reason="these paths are valid on Windows")
@pytest.mark.parametrize("raw", [r"Q:\Photos", r"\\server\share"])
def test_windows_paths_elsewhere_give_a_clear_message(raw):
    with pytest.raises(ValueError, match="Windows"):
        to_local_path(raw)


# --- validation ----------------------------------------------------------------------------------

def test_every_setting_has_a_rule_its_default_passes():
    assert set(dc._RULES) == set(DEFAULTS)
    for key, value in DEFAULTS.items():
        assert dc._check(key, value) == value
