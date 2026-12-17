"""Menu geometry must survive pywin32's status-plus-RECT return shape."""

from types import SimpleNamespace

import pytest

from bambu_mcp.menus import menu_snapshot


def snapshot_with_rect(raw_rect):
    gui = SimpleNamespace(
        GetMenuItemCount=lambda handle: 1,
        GetMenuItemRect=lambda owner, handle, index: raw_rect,
    )
    return menu_snapshot(
        gui, 10, 42,
        reader=lambda handle, index: {
            "text": "Save as", "state": 8, "submenu": 0, "item_id": 464,
        },
    )


@pytest.mark.parametrize(("raw_rect", "expected"), [
    ((1, (-3834, 51, -3460, 82)), [-3834, 51, -3460, 82]),
    ([1, [-3834, 173, -3460, 203]], [-3834, 173, -3460, 203]),
    ((2, (0, 0, 100, 20)), [0, 0, 100, 20]),
    ((-1, (-20, -30, 80, -10)), [-20, -30, 80, -10]),
    ((0, 0, 100, 20), [0, 0, 100, 20]),
    ([-3834, 51, -3460, 82], [-3834, 51, -3460, 82]),
])
def test_menu_snapshot_normalizes_real_and_flat_rectangles(raw_rect, expected):
    result = snapshot_with_rect(raw_rect)

    item, = result["items"]
    assert item["rect"] == expected
    assert item["checked"] is True
    assert item["enabled"] is True
    assert item["path_indices"] == [0]
    assert result["actions_dispatched"] == 0


@pytest.mark.parametrize("raw_rect", [
    None, 0, 1, True, "0123", {}, (), [],
    (0, (-3834, 51, -3460, 82)),
    [0, [0, 0, 0, 0]],
    (False, (0, 0, 100, 20)),
    (True, (0, 0, 100, 20)),
    ("1", (0, 0, 100, 20)),
    (1.0, (0, 0, 100, 20)),
    (1, None), (1, []), (1, "0123"),
    (1, (0, 0, 100)),
    (1, (0, 0, 100, 20, 30)),
    (1, (True, 0, 100, 20)),
    (1, (0, 0, 100.0, 20)),
    (1, (0, 0, 0, 0)),
    (0, 0, 0, 0),
    (10, 0, 10, 20),
    (0, 20, 100, 20),
    (100, 0, 10, 20),
    (0, 30, 100, 20),
    (False, 0, 100, 20),
    (0, 0, 100.0, 20),
    (0, 0, float("nan"), 20),
    (0, 0, float("inf"), 20),
    (0, 0, "100", 20),
    (0, 0, None, 20),
    (0, 0, [100], 20),
])
def test_failed_or_malformed_menu_geometry_remains_non_actionable(raw_rect):
    item, = snapshot_with_rect(raw_rect)["items"]

    assert item["rect"] is None
    # Availability of geometry is separate from the native menu's enabled state.
    assert item["enabled"] is True


def test_menu_geometry_os_error_does_not_discard_item_metadata():
    def unavailable_rect(*args):
        raise OSError("menu is not displayed")

    gui = SimpleNamespace(
        GetMenuItemCount=lambda handle: 1,
        GetMenuItemRect=unavailable_rect,
    )
    result = menu_snapshot(
        gui, 10, 42,
        reader=lambda handle, index: {
            "text": "Unavailable", "state": 3, "submenu": 0, "item_id": 465,
        },
    )

    assert result["items"][0]["rect"] is None
    assert result["items"][0]["enabled"] is False
    assert result["items"][0]["item_id"] == 465


def test_popup_observation_builds_refs_only_for_valid_top_level_geometry():
    from bambu_mcp.windows import WindowsDriver

    gui = SimpleNamespace(
        EnumChildWindows=lambda *args: None,
        IsWindowVisible=lambda handle: True,
        GetClassName=lambda handle: "#32768",
        GetWindowLong=lambda handle, index: 0,
        GetParent=lambda handle: 0,
        GetWindowRect=lambda handle: (-3837, 48, -3457, 405),
        IsWindowEnabled=lambda handle: True,
        GetMenuItemCount=lambda handle: 2,
        GetMenuItemRect=lambda owner, handle, index: (
            [1, [-3834, 173, -3460, 203]] if index == 0
            else [0, [-3834, 203, -3460, 234]]
        ),
        GetClientRect=lambda handle: (0, 0, 380, 357),
        ClientToScreen=lambda handle, point: (-3837, 48),
    )
    driver = WindowsDriver.__new__(WindowsDriver)
    driver.gui = gui
    driver.process = SimpleNamespace(GetWindowThreadProcessId=lambda handle: (1, 7))
    driver._window = lambda handle: {
        "hwnd": 42, "pid": 7, "process_started": 1.0,
        "app_version": "02.08.04.57", "exe": r"C:\BambuStudio\bambu-studio.exe",
        "title": "", "focus_hwnd": 1, "class_name": "#32768",
        "owner_hwnd": 1, "menu_active": True, "menu_owner_hwnd": 1,
        "rect": [-3837, 48, -3457, 405], "enabled": True,
        "foreground": True, "minimized": False,
    }
    driver.read_menu = lambda handle: menu_snapshot(
        gui, 10, 0,
        reader=lambda menu, index: {
            "text": "Save as" if index == 0 else "Unavailable",
            "state": 0, "submenu": 0, "item_id": 464 + index,
        },
    )

    result = driver.observe(42, screenshot=False)

    item, = [entry for entry in result["elements"] if entry["type"] == "MenuItem"]
    assert item["type"] == "MenuItem"
    assert item["rect"] == [-3834, 173, -3460, 203]
    assert item["clip_rect"] == [-3834, 173, -3460, 203]
    assert item["center_in_viewport"] is True
    assert driver._controls == {("win32", 42): 42, ("menu", 10, 0): 42}
    assert not any("menu read incomplete" in warning.lower() for warning in result["warnings"])
