"""Configuration: persistence, validation, migration, quick-access semantics."""

from __future__ import annotations

import json

try:
    import pytest  # noqa: F401
    from pytest import fixture, mark, raises
except ImportError:
    from run_tests import fixture, mark, raises  # bundled runner

from usend import config, paths


@fixture
def clean_config():
    path = paths.config_file()
    if path.exists():
        path.unlink()
    cfg = config.load()
    cfg["library"] = {}
    cfg["quick_access"] = ["usb", "bluetooth", "more"]
    cfg["hidden"] = []
    config.save(cfg)
    yield
    if path.exists():
        path.unlink()


def test_defaults_created_and_persisted(clean_config):
    cfg = config.ensure_exists()
    assert paths.config_file().exists()
    assert cfg["version"] == config.CONFIG_VERSION
    assert "usb" in cfg["quick_access"]


def test_quick_access_round_trip(clean_config):
    cfg = config.load()
    config.add_quick(cfg, "app-x")
    config.save(cfg)
    assert config.load()["quick_access"][-1] == "app-x"


def test_removing_from_quick_keeps_library_entry(clean_config):
    """The core requirement: Quick Access is a view, not the owner."""
    cfg = config.load()
    config.add_to_library(cfg, {"id": "app-localsend", "kind": "app", "name": "LocalSend"})
    config.add_quick(cfg, "app-localsend")
    config.save(cfg)

    cfg = config.load()
    config.remove_quick(cfg, "app-localsend")
    config.save(cfg)

    cfg = config.load()
    assert "app-localsend" not in cfg["quick_access"]
    assert "app-localsend" in cfg["library"]


def test_removing_from_library_also_clears_quick_access(clean_config):
    cfg = config.load()
    config.add_to_library(cfg, {"id": "c1", "kind": "folder", "name": "C1"})
    config.add_quick(cfg, "c1")
    config.save(cfg)

    cfg = config.load()
    config.remove_from_library(cfg, "c1")
    config.save(cfg)

    cfg = config.load()
    assert "c1" not in cfg["library"]
    assert "c1" not in cfg["quick_access"]


def test_reorder_moves_entry(clean_config):
    cfg = config.load()
    cfg["quick_access"] = ["a", "b", "c"]
    config.move_quick(cfg, "c", 0)
    assert cfg["quick_access"] == ["c", "a", "b"]
    config.move_quick(cfg, "c", 99)  # clamped
    assert cfg["quick_access"] == ["a", "b", "c"]


def test_quick_access_deduplicates(clean_config):
    cfg = config.load()
    cfg["quick_access"] = ["a", "a", "b", "a"]
    cfg = config.save(cfg)
    assert cfg["quick_access"] == ["a", "b"]


def test_enable_disable_does_not_delete(clean_config):
    cfg = config.load()
    config.add_to_library(cfg, {"id": "d1", "kind": "folder", "name": "D1"})
    config.set_enabled(cfg, "d1", False)
    config.save(cfg)
    cfg = config.load()
    assert "d1" in cfg["hidden"]
    assert "d1" in cfg["library"]

    config.set_enabled(cfg, "d1", True)
    config.save(cfg)
    assert "d1" not in config.load()["hidden"]


def test_restore_default_quick_access(clean_config):
    cfg = config.load()
    cfg["quick_access"] = ["nonsense"]
    config.restore_default_quick(cfg)
    assert cfg["quick_access"] == ["usb", "bluetooth", "more"]


def test_invalid_values_are_coerced(clean_config):
    raw = {
        "version": 1,
        "general": {"conflict": "explode", "quick_limit": "abc"},
        "quick_access": "not-a-list",
        "library": {"ok": {"kind": "app"}, "bad": "nope"},
    }
    cfg = config.validate(raw)
    assert cfg["general"]["conflict"] == "rename"
    assert cfg["general"]["quick_limit"] == 0
    assert cfg["quick_access"] == []
    assert "ok" in cfg["library"]
    assert "bad" not in cfg["library"]


def test_future_version_is_refused(clean_config):
    path = paths.config_file()
    path.write_text(json.dumps({"version": 999}), encoding="utf-8")
    with raises(config.ConfigError):
        config.load()


def test_unknown_keys_are_preserved(clean_config):
    cfg = config.load()
    cfg["my_extension"] = {"keep": True}
    config.save(cfg)
    assert config.load()["my_extension"] == {"keep": True}


def test_corrupt_file_is_moved_aside(clean_config):
    path = paths.config_file()
    path.write_text("{ this is not json", encoding="utf-8")
    cfg = config.load()  # must not raise
    assert cfg["version"] == config.CONFIG_VERSION
    assert path.with_suffix(".corrupt.json").exists()


def test_config_file_permissions_are_private(clean_config):
    config.ensure_exists()
    mode = paths.config_file().stat().st_mode & 0o777
    assert mode == 0o600, f"config should be 0600, got {oct(mode)}"
