"""Menu generation: structure, uniqueness, quoting, atomicity, cleanup.

These tests encode the two facts that were established by inspecting the Nemo
6.4.5 source and by experiment:

* every action uuid used in the tree must be unique, or Nemo aborts;
* paths must be quoted with POSIX single-quote escaping, not shell interpolation.
"""

from __future__ import annotations

import json
import re

try:
    import pytest  # noqa: F401
    from pytest import fixture, mark, raises
except ImportError:
    from run_tests import fixture, mark, raises  # bundled runner

from usend import config, menugen, paths
from usend.destinations.base import Destination


@fixture
def isolated_menu():
    """Point menu output at the temporary XDG tree and clean up after."""
    actions = paths.nemo_user_actions_dir()
    tree = paths.nemo_tree_file()
    menugen.remove_all()
    yield actions, tree
    menugen.remove_all()


@fixture
def cfg():
    base = config.load()
    base["library"] = {
        "custom-docs": {
            "id": "custom-docs",
            "kind": "folder",
            "name": "Docs",
            "path": "/tmp",
            "icon": "folder-symbolic",
            "custom": True,
        }
    }
    base["quick_access"] = ["usb", "bluetooth", "custom-docs", "more"]
    base["hidden"] = []
    base["general"]["show_more"] = True
    base["general"]["quick_limit"] = 0
    config.save(base)
    return base


def test_tree_is_valid_json(isolated_menu, cfg):
    menugen.sync(cfg, force=True)
    _actions, tree = isolated_menu
    data = json.loads(tree.read_text(encoding="utf-8"))
    assert "toplevel" in data
    assert data["toplevel"][0]["type"] == "submenu"


def test_root_submenu_is_named_send_to(isolated_menu, cfg):
    menugen.sync(cfg, force=True)
    _actions, tree = isolated_menu
    data = json.loads(tree.read_text(encoding="utf-8"))
    root = data["toplevel"][0]
    assert root["user-label"] == "Send to"
    assert root["user-icon"] == "document-send-symbolic"


def test_every_action_uuid_is_unique(isolated_menu, cfg):
    """A duplicate uuid makes Nemo abort with a double free."""
    menugen.sync(cfg, force=True)
    _actions, tree = isolated_menu
    data = json.loads(tree.read_text(encoding="utf-8"))
    seen: list[str] = []

    def walk(items):
        for item in items:
            seen.append(item["uuid"])
            walk(item.get("children", []))

    walk(data["toplevel"])

    actions = [u for u in seen if u.endswith(".nemo_action")]
    assert len(actions) == len(set(actions)), f"duplicate action uuid in {actions}"
    # Submenu ids must be unique too.
    submenus = [u for u in seen if not u.endswith(".nemo_action") and u.startswith("usend-sub")]
    assert len(submenus) == len(set(submenus))


def test_each_action_file_exists(isolated_menu, cfg):
    menugen.sync(cfg, force=True)
    actions, tree = isolated_menu
    data = json.loads(tree.read_text(encoding="utf-8"))

    def walk(items):
        for item in items:
            if item["uuid"].endswith(".nemo_action"):
                yield item["uuid"]
            yield from walk(item.get("children", []))

    for uuid in walk(data["toplevel"]):
        assert (actions / uuid).exists(), f"missing action file {uuid}"


def test_actions_use_single_quote(isolated_menu, cfg):
    """Quote=single is the only injection-safe option in Nemo."""
    menugen.sync(cfg, force=True)
    actions, _tree = isolated_menu
    files = list(actions.glob("usend-*.nemo_action"))
    assert files
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert "Quote=single" in text
        assert "Quote=double" not in text
        assert "Selection=" in text
        assert "Extensions=any;" in text


def test_action_exec_is_absolute_and_unquoted_argv(isolated_menu, cfg):
    menugen.sync(cfg, force=True)
    actions, _tree = isolated_menu
    for path in actions.glob("usend-*.nemo_action"):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("Exec="):
                command = line[len("Exec="):]
                assert command.startswith("/"), command
                assert "%F" not in command or "%" not in command


def test_menu_includes_quick_access_entries(isolated_menu, cfg):
    menugen.sync(cfg, force=True)
    _actions, tree = isolated_menu
    data = json.loads(tree.read_text(encoding="utf-8"))
    root = data["toplevel"][0]
    labels = [c.get("user-label", "") for c in root["children"]]
    assert any("USB" == label for label in labels)
    assert any(label.startswith("Bluetooth") for label in labels)
    assert any("More Destinations" in label for label in labels)


def test_quick_limit_is_respected(isolated_menu):
    base = config.load()
    base["quick_access"] = ["a-1", "a-2", "a-3", "a-4"]
    base["library"] = {
        f"a-{i}": {"id": f"a-{i}", "kind": "folder", "name": f"Folder {i}",
                   "path": "/tmp", "custom": True}
        for i in range(1, 5)
    }
    base["general"]["quick_limit"] = 2
    base["general"]["show_more"] = False
    model = menugen.build_menu(base)
    root = model["toplevel"][0]
    actions = [c for c in root["children"] if c["type"] == "action"]
    assert len(actions) == 2


def test_zero_limit_shows_everything(isolated_menu):
    base = config.load()
    base["library"] = {
        f"b-{i}": {"id": f"b-{i}", "kind": "folder", "name": f"F{i}",
                   "path": "/tmp", "custom": True}
        for i in range(1, 12)
    }
    base["quick_access"] = [f"b-{i}" for i in range(1, 12)]
    base["general"]["quick_limit"] = 0
    base["general"]["show_more"] = False
    model = menugen.build_menu(base)
    root = model["toplevel"][0]
    actions = [c for c in root["children"] if c["type"] == "action"]
    assert len(actions) == 11  # no arbitrary cap of eight


def test_stale_actions_are_removed(isolated_menu, cfg):
    actions, _tree = isolated_menu
    actions.mkdir(parents=True, exist_ok=True)
    stale = actions / "usend-stale-0000000000.nemo_action"
    stale.write_text("[Nemo Action]\nName=Stale\n", encoding="utf-8")
    menugen.sync(cfg, force=True)
    assert not stale.exists(), "stale generated action should be pruned"


def test_unrelated_actions_are_never_touched(isolated_menu, cfg):
    actions, _tree = isolated_menu
    actions.mkdir(parents=True, exist_ok=True)
    foreign = actions / "someone-else.nemo_action"
    foreign.write_text("[Nemo Action]\nName=Foreign\n", encoding="utf-8")
    menugen.sync(cfg, force=True)
    assert foreign.exists(), "must not delete actions it did not create"


def test_remove_all_clears_menu_but_keeps_foreign_files(isolated_menu, cfg):
    actions, tree = isolated_menu
    actions.mkdir(parents=True, exist_ok=True)
    foreign = actions / "keep-me.nemo_action"
    foreign.write_text("[Nemo Action]\nName=Keep\n", encoding="utf-8")
    menugen.sync(cfg, force=True)
    menugen.remove_all()
    assert not list(actions.glob("usend-*.nemo_action"))
    assert not tree.exists()
    assert foreign.exists()


def test_labels_escape_underscores(isolated_menu, cfg):
    base = dict(cfg)
    base["library"]["weird"] = {
        "id": "weird", "kind": "folder", "name": "my_folder_name",
        "path": "/tmp", "custom": True,
    }
    base["quick_access"] = ["weird"]
    base["general"]["show_more"] = False
    model = menugen.build_menu(base)
    root = model["toplevel"][0]
    label = root["children"][0].get("user-label") or ""
    # GTK reads a single underscore as a mnemonic; Nemo expects it doubled.
    assert "__" in label or "_" not in label


def test_long_labels_are_truncated(isolated_menu):
    base = config.load()
    long_name = "x" * 200
    base["library"] = {"long": {"id": "long", "kind": "folder", "name": long_name,
                                "path": "/tmp", "custom": True}}
    base["quick_access"] = ["long"]
    base["general"]["show_more"] = False
    model = menugen.build_menu(base)
    body = model["_writes"]
    assert body
    for text in body.values():
        match = re.search(r"^Name=(.*)$", text, re.MULTILINE)
        assert match and len(match.group(1)) <= menugen.MAX_LABEL


def test_menu_label_is_configurable(isolated_menu, cfg):
    cfg["general"]["menu_label"] = "Share with"
    cfg["general"]["menu_icon"] = "folder-remote-symbolic"
    menugen.sync(cfg, force=True)
    _actions, tree = isolated_menu
    root = json.loads(tree.read_text(encoding="utf-8"))["toplevel"][0]
    assert root["user-label"] == "Share with"
    assert root["user-icon"] == "folder-remote-symbolic"


def test_sync_is_idempotent(isolated_menu, cfg):
    first = menugen.sync(cfg, force=True)
    second = menugen.sync(cfg, force=False)
    assert second["items"] == first["items"]
    # Re-running without force writes nothing new.
    assert second["written"] == 0
