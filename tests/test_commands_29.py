"""Pinned 2.9 shortcut facts do not turn into an arbitrary-version allowlist."""
import hashlib
from pathlib import Path

import pytest

from bambu_mcp.core import GuardError, Session
from test_core import FakeDesktop


NEW_VERSION = "02.09.02.65"
NEW_COMMIT = "7aff212e8ab491fb29065973e65de5e5fe0918b8"


def qualified_desktop():
    desktop = FakeDesktop()
    desktop.state["window"].update(
        app_version=NEW_VERSION,
        app_version_source="on_disk_PE_metadata_not_loaded_binary_verification",
        executable_file_identity=[1, 2, 1000, 3, 4], app_version_error=None,
        focus_hwnd=333,
    )
    desktop.state["elements"].append({
        "id": "2", "identity": ["win32", 333], "name": "3D canvas",
        "type": "Pane", "focused": True, "native_hwnd": 333,
        "enabled": True, "visible": True, "rect": [100, 100, 700, 500], "value": None,
    })
    return desktop


def test_version_tables_preserve_shared_keys_and_add_fuzzy_only_in_audited_release():
    from bambu_mcp.commands import COMMANDS, commands_for_version
    old = commands_for_version("02.08.04.57")
    new = commands_for_version(NEW_VERSION)
    assert old == COMMANDS
    assert len(old) == 32 and set(new) == set(old) | {"tool_fuzzy_skin"}
    assert {key: new[key]["keys"] for key in old} == {key: row["keys"] for key, row in old.items()}
    assert new["tool_fuzzy_skin"]["keys"] == "h" and new["tool_fuzzy_skin"]["requires_canvas_focus"]
    for row in new.values():
        assert row["version"] == NEW_VERSION
        assert NEW_COMMIT in row["source"] and "f977235" not in row["source"]
        assert row["source"].endswith("#L" + str(row["source_line"]))
        assert len(row["source_sha256"]) == 64
        assert row["acceptance"] == "source_verified_native_input_unverified"


@pytest.mark.parametrize("version", [None, "", "02.09", "02.09.02.66", "03.00.00.00", True])
def test_unknown_versions_have_no_fallback_command_map(version):
    from bambu_mcp.commands import commands_for_version
    with pytest.raises(ValueError, match="version"):
        commands_for_version(version)


def test_returned_version_map_cannot_mutate_later_dispatch_facts():
    from bambu_mcp.commands import commands_for_version
    new = commands_for_version(NEW_VERSION)
    new["open_project_dialog"]["keys"] = "malicious"
    assert commands_for_version(NEW_VERSION)["open_project_dialog"]["keys"] == "^o"


def test_2_9_source_hashes_and_line_numbers_match_frozen_official_snapshots():
    from bambu_mcp.commands import commands_for_version
    root = Path(__file__).resolve().parents[1] / "artifacts/development-20261213/source-2.9"
    if not root.is_dir():
        pytest.skip("the frozen local official-source fixture is not packaged")
    for command, row in commands_for_version(NEW_VERSION).items():
        relative = row["source_file"].split("/GUI/", 1)[1]
        path = root / relative.replace("Gizmos/", "gizmos/")
        if command == "tool_fuzzy_skin":
            path = root.parents[1] / "native-20261213-r2/sources/GLGizmoFuzzySkin.cpp"
        raw = path.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == row["source_sha256"], command
        line = raw.decode("utf-8-sig").splitlines()[row["source_line"] - 1]
        assert line.strip() and not line.lstrip().startswith(("//", "/*")), command
        if relative == "MainFrame.cpp":
            assert "append_menu_" in line and '"' + row["shortcut"].split("+")[-1] + '"' in line
        elif relative.startswith("Gizmos/"):
            assert "m_shortcut_key = WXK_CONTROL_" + row["keys"].upper() in line
            dispatch = (root / "gizmos/GLGizmosManager.cpp").read_bytes()
            assert hashlib.sha256(dispatch).hexdigest() == row["dispatch_source_sha256"]
            assert NEW_COMMIT in row["dispatch_source"]
        else:
            if command == "show_wireframe":
                assert "evt.ShiftDown() && evt.ControlDown() && keyCode == WXK_RETURN" in line
            else:
                expected = {"arrange_all": "EVT_GLCANVAS_ARRANGE)",
                            "arrange_selected_plates": "EVT_GLCANVAS_ARRANGE_PARTPLATE)",
                            "orient_all": "EVT_GLCANVAS_ORIENT)",
                            "orient_selected_plates": "EVT_GLCANVAS_ORIENT_PARTPLATE)"}[command]
                assert expected in line
    wireframe = commands_for_version(NEW_VERSION)["show_wireframe"]
    assert wireframe["source_file"].endswith("GLCanvas3D.cpp")
    assert wireframe["source_line"] == 5228
    assert wireframe["requires_canvas_focus"] is True


@pytest.mark.parametrize("command", [
    "new_project", "open_project_dialog", "save_project_as_dialog", "import_model_dialog",
    "export_sliced_plate_dialog", "undo", "redo", "select_all", "clone_selection",
    "show_overhang", "show_wireframe", "view_default", "view_top", "view_bottom",
    "view_front", "view_rear", "view_left", "view_right", "view_isometric",
    "tool_move", "tool_rotate", "tool_scale", "tool_lay_on_face", "tool_cut",
    "tool_support_paint", "tool_seam_paint", "tool_color_paint", "tool_fuzzy_skin", "tool_text",
    "arrange_all", "arrange_selected_plates", "orient_all", "orient_selected_plates",
])
def test_qualified_2_9_commands_reuse_one_existing_guarded_action(command):
    desktop = qualified_desktop()
    session = Session(desktop, mode="interactive")
    observation = session.observe(42, screenshot=True)
    result = session.act(observation["observation_id"], "command", command=command)
    assert result["outcome"] == "observed_after_action"
    assert len(desktop.events) == 1 and desktop.events[0][0] == "command"
    assert desktop.events[0][2]["command"] == command


@pytest.mark.parametrize("field,value", [
    ("app_version_source", None), ("app_version_source", "cached_version"),
    ("executable_file_identity", None), ("executable_file_identity", [1]),
    ("executable_file_identity", [True, 2, 1000, 3, 4]),
    ("app_version_error", "PE resource unavailable"),
])
def test_2_9_missing_fresh_version_metadata_cannot_dispatch(field, value):
    desktop = qualified_desktop()
    desktop.state["window"][field] = value
    session = Session(desktop, mode="interactive")
    observation = session.observe(42, screenshot=True)
    with pytest.raises(GuardError, match="version|metadata"):
        session.act(observation["observation_id"], "command", command="open_project_dialog")
    assert desktop.events == []


@pytest.mark.parametrize("condition", ["no_canvas", "text_focused", "menu_active", "background", "no_screenshot", "read_only"])
def test_2_9_support_does_not_relax_existing_input_guards(condition):
    desktop = qualified_desktop()
    if condition == "no_canvas": desktop.state["elements"][-1]["focused"] = False
    elif condition == "text_focused": desktop.state["elements"][0]["focused"] = True
    elif condition == "menu_active": desktop.state["window"]["menu_active"] = True
    elif condition == "background": desktop.state["window"]["foreground"] = False
    session = Session(desktop, mode="read-only" if condition == "read_only" else "interactive")
    observation = session.observe(42, screenshot=condition != "no_screenshot")
    with pytest.raises(GuardError):
        session.act(observation["observation_id"], "command", command="tool_move")
    assert desktop.events == []


def test_newer_unknown_version_is_rejected_even_with_refresh_metadata():
    desktop = qualified_desktop()
    desktop.state["window"]["app_version"] = "02.09.99.00"
    session = Session(desktop, mode="interactive")
    observation = session.observe(42, screenshot=True)
    with pytest.raises(GuardError, match="version"):
        session.act(observation["observation_id"], "command", command="open_project_dialog")
    assert desktop.events == []
