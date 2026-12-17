"""Semantic menu selection stays inside one guarded visible popup click."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from bambu_mcp.core import GuardError, Session
from bambu_mcp.menus import menu_snapshot
from test_core import FakeDesktop


class MenuDesktop(FakeDesktop):
    def __init__(self):
        super().__init__()
        self.state["window"].update(
            class_name="#32768", menu_active=True, menu_owner_hwnd=10,
            owner_hwnd=10, focus_hwnd=11,
        )
        self.state["menus"] = [{
            "path_indices": [0], "path": ["另存为(&A)...\tCtrl+Shift+S"],
            "text": "另存为(&A)...\tCtrl+Shift+S", "item_id": 464,
            "menu_handle": 55, "submenu_handle": 0, "enabled": True,
            "checked": False, "rect": [30, 40, 230, 70],
        }]
        self.state["elements"] = [{
            "id": "0", "identity": ["menu", 55, 0],
            "name": "另存为(&A)...\tCtrl+Shift+S", "type": "MenuItem",
            "native_hwnd": 42, "parent_hwnd": 42,
            "enabled": True, "visible": True, "rect": [30, 40, 230, 70],
            "clip_rect": [30, 40, 230, 70], "in_viewport": True,
            "center_in_viewport": True, "value": None,
        }]


def ready(desktop=None, screenshot=True, mode="interactive", clock=None):
    desktop = desktop or MenuDesktop()
    session = Session(desktop, mode=mode, clock=clock)
    observation = session.observe(42, screenshot=screenshot)
    return desktop, session, observation["observation_id"]


def test_snapshot_exposes_exact_complete_paths_without_opening_submenus():
    rows = {
        (55, 0): dict(text="文件(&F)", state=0, submenu=56, item_id=1),
        (56, 0): dict(text="另存为...\tCtrl+Shift+S", state=0, submenu=0, item_id=2),
    }
    gui = SimpleNamespace(GetMenuItemCount=lambda handle: 1,
                          GetMenuItemRect=lambda *args: None)
    result = menu_snapshot(gui, 55, 42, reader=lambda handle, index: rows[handle, index])
    assert [row["path"] for row in result["items"]] == [
        ["文件(&F)"], ["文件(&F)", "另存为...\tCtrl+Shift+S"],
    ]
    assert result["actions_dispatched"] == 0


def test_exact_menu_selection_reuses_one_click_and_returns_fresh_observation():
    desktop, session, token = ready()
    path = [desktop.state["menus"][0]["text"]]
    result = session.select_menu_item(token, path)
    assert result["outcome"] == "observed_after_action"
    assert result["observation"]["observation_id"] != token
    assert len(desktop.events) == 1
    action, element, args = desktop.events[0]
    assert action == "click"
    assert element["identity"] == ["menu", 55, 0]
    assert args["element_id"] == "0"
    with pytest.raises(GuardError, match="consumed|unknown"):
        session.select_menu_item(token, path)


@pytest.mark.parametrize("path", [
    "另存为(&A)...\tCtrl+Shift+S", [], [""], [None], [12],
    ["另存为"], ["另存为(&A)..."], ["另存为(&A)...\tCtrl+Shift+S", "extra"],
    ["x"] * 10, ["x" * 513],
])
def test_invalid_or_incomplete_paths_never_send_input(path):
    desktop, session, token = ready()
    with pytest.raises(GuardError):
        session.select_menu_item(token, path)
    assert desktop.events == []


@pytest.mark.parametrize("change", [
    "disabled", "missing_rect", "non_popup", "closed_menu", "owner_missing",
    "owner_mismatch", "unknown_version", "version_changed", "clipped",
    "missing_element", "duplicate_element", "rectangle_mismatch", "name_mismatch",
    "duplicate_path", "truncated", "background", "minimized", "window_disabled",
    "identity_mismatch", "unexposed_submenu",
])
def test_unqualified_menu_targets_never_send_input(change):
    desktop = MenuDesktop()
    row, element, window = desktop.state["menus"][0], desktop.state["elements"][0], desktop.state["window"]
    path = list(row["path"])
    if change == "disabled":
        row["enabled"] = element["enabled"] = False
    elif change == "missing_rect": row["rect"] = None
    elif change == "non_popup": window["class_name"] = "wxWindowNR"
    elif change == "closed_menu": window["menu_active"] = False
    elif change == "owner_missing": window["menu_owner_hwnd"] = 0
    elif change == "owner_mismatch": window["owner_hwnd"] = 123
    elif change == "unknown_version": window.pop("app_version")
    elif change == "version_changed": window["app_version"] = "02.09.00.00"
    elif change == "clipped": element["center_in_viewport"] = False
    elif change == "missing_element": desktop.state["elements"] = []
    elif change == "duplicate_element": desktop.state["elements"].append(deepcopy(element))
    elif change == "rectangle_mismatch": element["rect"] = [31, 40, 231, 70]
    elif change == "name_mismatch": element["name"] = "different"
    elif change == "duplicate_path": desktop.state["menus"].append(deepcopy(row))
    elif change == "truncated": desktop.state["truncated"] = True
    elif change == "background": window["foreground"] = False
    elif change == "minimized": window["minimized"] = True
    elif change == "window_disabled": window["enabled"] = False
    elif change == "identity_mismatch": element["identity"] = ["menu", 55, 1]
    elif change == "unexposed_submenu":
        row["path_indices"] = [0, 0]
        row["path"] = ["File", *row["path"]]
        path = list(row["path"])
    desktop, session, token = ready(desktop)
    with pytest.raises(GuardError):
        session.select_menu_item(token, path)
    assert desktop.events == []


def test_read_only_menu_selection_is_rejected():
    desktop, session, token = ready(mode="read-only")
    with pytest.raises(GuardError, match="read-only"):
        session.select_menu_item(token, desktop.state["menus"][0]["path"])
    assert desktop.events == []


def test_menu_selection_requires_screenshot_and_consumes_failed_attempt():
    desktop, session, token = ready(screenshot=False)
    path = desktop.state["menus"][0]["path"]
    with pytest.raises(GuardError, match="screenshot"):
        session.select_menu_item(token, path)
    with pytest.raises(GuardError, match="consumed|unknown"):
        session.select_menu_item(token, path)
    assert desktop.events == []


@pytest.mark.parametrize("mutation", ["text", "enabled", "rect", "menu_handle", "item_id"])
def test_menu_change_after_observation_is_rejected_before_input(mutation):
    desktop, session, token = ready()
    path = list(desktop.state["menus"][0]["path"])
    desktop.state["menus"][0][mutation] = {
        "text": "Other", "enabled": False, "rect": [30, 70, 230, 100],
        "menu_handle": 99, "item_id": 555,
    }[mutation]
    with pytest.raises(GuardError, match="changed"):
        session.select_menu_item(token, path)
    assert desktop.events == []


def test_expired_or_cancelled_selection_does_not_send_input():
    now = [0]
    desktop, session, token = ready(clock=lambda: now[0])
    now[0] = 61
    with pytest.raises(GuardError, match="expired"):
        session.select_menu_item(token, desktop.state["menus"][0]["path"])
    assert desktop.events == []
    token = session.observe(42, screenshot=True)["observation_id"]
    with pytest.raises(GuardError, match="cancelled"):
        session.select_menu_item(token, desktop.state["menus"][0]["path"], _cancelled=lambda: True)
    assert desktop.events == []


def test_input_uncertainty_keeps_unknown_and_never_replays_menu_click():
    desktop, session, token = ready()
    desktop.fail_input = True
    result = session.select_menu_item(token, desktop.state["menus"][0]["path"])
    assert result["outcome"] == "unknown"
    assert len(desktop.events) == 1
    with pytest.raises(GuardError, match="consumed|unknown"):
        session.select_menu_item(token, desktop.state["menus"][0]["path"])
    assert len(desktop.events) == 1


@pytest.mark.parametrize("boundary", ["unchanged", "rebuilt_before_move", "rebuilt_during_move", "covered"])
def test_native_boundary_rechecks_menu_before_pointer_press(monkeypatch, boundary):
    import sys
    from bambu_mcp.windows import WindowsDriver
    from test_input import Keyboard

    state = MenuDesktop().observe(42, screenshot=True)
    row = state["menus"][0]
    element = state["elements"][0]
    current_rows = deepcopy(state["menus"])
    events = []

    class Mouse:
        def move(self, coords):
            events.append(("move", coords))
            if boundary == "rebuilt_during_move":
                current_rows[0]["item_id"] += 1

        def press(self, **kwargs): events.append(("press", kwargs))
        def release(self, **kwargs): events.append(("release", kwargs))

    def desktop_factory(**kwargs):
        if boundary == "rebuilt_before_move":
            current_rows[0]["text"] = "Another command in the same place"
        return SimpleNamespace(window=lambda **kw: SimpleNamespace(wrapper_object=lambda: object()))

    driver = WindowsDriver.__new__(WindowsDriver)
    driver._window = lambda hwnd: deepcopy(state["window"])
    driver._controls = {tuple(element["identity"]): 42}
    driver.read_menu = lambda hwnd: {"items": deepcopy(current_rows)}
    driver.gui = SimpleNamespace(
        WindowFromPoint=lambda point: 999 if boundary == "covered" else 42,
        IsChild=lambda parent, child: False,
    )
    monkeypatch.setitem(sys.modules, "pywinauto", SimpleNamespace(
        Desktop=desktop_factory, keyboard=Keyboard(), mouse=Mouse(),
    ))
    args = {"_menu_selection": {"path": row["path"], "menus": deepcopy(state["menus"])}}
    if boundary == "unchanged":
        driver.perform(state, "click", element, args)
        assert [event[0] for event in events] == ["move", "press", "release"]
        assert events[0][1] == (130, 55)
    else:
        with pytest.raises(GuardError, match="menu changed|covered"):
            driver.perform(state, "click", element, args)
        assert not any(event[0] == "press" for event in events)
        if boundary != "rebuilt_during_move":
            assert events == []
