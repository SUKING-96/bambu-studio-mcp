"""0.2: literal input, mouse cleanup, modal handoff and precise observation."""
from copy import deepcopy
import pytest
from test_core import FakeDesktop
from bambu_mcp.core import GuardError, Session


@pytest.mark.parametrize("action", ["double_click", "right_click", "hover", "drag"])
def test_pointer_extensions_require_a_fresh_screenshot(action):
    desktop = FakeDesktop()
    session = Session(desktop, mode="interactive")
    obs = session.observe(42)
    with pytest.raises(GuardError, match="screenshot"):
        session.act(obs["observation_id"], action, x=1, y=2, to_x=20, to_y=30)
    assert desktop.events == []


@pytest.mark.parametrize("action", ["double_click", "right_click", "hover", "drag"])
def test_pointer_extensions_share_single_use_observation_guard(action):
    desktop = FakeDesktop()
    session = Session(desktop, mode="interactive")
    obs = session.observe(42, screenshot=True)
    result = session.act(obs["observation_id"], action, x=10, y=20, to_x=30, to_y=40,
                         button="left", modifiers=["Ctrl"])
    assert result["outcome"] == "observed_after_action"
    assert desktop.events[0][0] == action
    with pytest.raises(GuardError):
        session.act(obs["observation_id"], action, x=10, y=20)


@pytest.mark.parametrize("args", [
    {"x": 10, "y": 10, "to_x": 800, "to_y": 2},
    {"x": 10, "y": 10, "to_x": 20, "to_y": 2, "button": "evil"},
    {"x": 10, "y": 10, "to_x": 20, "to_y": 2, "modifiers": ["Win"]},
])
def test_drag_rejects_bad_endpoints_buttons_and_modifiers(args):
    desktop = FakeDesktop()
    session = Session(desktop, mode="interactive")
    obs = session.observe(42, screenshot=True)
    with pytest.raises(GuardError):
        session.act(obs["observation_id"], "drag", **args)
    assert desktop.events == []


def test_unicode_typing_requires_observed_native_edit_focus():
    desktop = FakeDesktop()
    desktop.state["window"]["focus_hwnd"] = 123
    desktop.state["elements"][0].update(native_hwnd=123, focused=True)
    session = Session(desktop, mode="interactive")
    obs = session.observe(42)
    result = session.act(obs["observation_id"], "type_text", element_id="0", value="层高{^}%😀", replace=True)
    assert result["outcome"] == "value_verified"
    assert desktop.state["elements"][0]["value"] == "层高{^}%😀"


def test_typing_cannot_trigger_canvas_shortcuts_when_edit_is_not_focused():
    desktop = FakeDesktop()
    desktop.state["window"]["focus_hwnd"] = 999
    desktop.state["elements"][0].update(native_hwnd=123, focused=False)
    session = Session(desktop, mode="interactive")
    obs = session.observe(42, screenshot=True)
    with pytest.raises(GuardError, match="focus"):
        session.act(obs["observation_id"], "type_text", element_id="0", value="test", replace=True)
    assert desktop.events == []


def test_normal_modal_dialog_transition_returns_the_new_foreground_window():
    desktop = FakeDesktop()
    original = desktop.perform
    def perform(state, action, element, args):
        original(state, action, element, args)
        desktop.state["window"]["hwnd"] = 99
        desktop.state["window"]["title"] = "打开"
        desktop.state["window"]["owner_hwnd"] = 42
    desktop.perform = perform
    def observe(hwnd, screenshot=False):
        if hwnd != desktop.state["window"]["hwnd"]:
            raise RuntimeError("old dialog closed")
        return deepcopy(desktop.state)
    desktop.observe = observe
    session = Session(desktop, mode="interactive")
    obs = session.observe(42)
    result = session.act(obs["observation_id"], "key", key="Enter")
    assert result["outcome"] == "observed_after_action"
    assert result["observation"]["window"]["hwnd"] == 99
    assert result["previous_hwnd"] == 42


def test_unrelated_bambu_instance_is_not_automatically_followed():
    desktop = FakeDesktop()
    original_perform = desktop.perform
    def perform(*args, **kwargs):
        original_perform(*args, **kwargs)
        desktop.state["window"]["foreground"] = False
    desktop.perform = perform
    def windows():
        other = deepcopy(desktop.state["window"])
        other.update(hwnd=99, pid=999, foreground=True, owner_hwnd=0)
        return [deepcopy(desktop.state["window"]), other]
    desktop.windows = windows
    session = Session(desktop, mode="interactive")
    obs = session.observe(42)
    result = session.act(obs["observation_id"], "click", element_id="1")
    assert result["observation"]["window"]["hwnd"] == 42


def test_zoom_returns_original_pixel_offset_without_consuming_observation():
    from io import BytesIO
    from PIL import Image
    desktop = FakeDesktop()
    original = desktop.observe
    def observe(hwnd, screenshot=False):
        state = original(hwnd, False)
        if screenshot:
            stream = BytesIO()
            Image.new("RGB", (800, 600), "green").save(stream, "PNG")
            state["image"] = {"png": stream.getvalue(), "width": 800, "height": 600}
        return state
    desktop.observe = observe
    session = Session(desktop, mode="interactive")
    obs = session.observe(42, screenshot=True)
    crop = session.crop(obs["observation_id"], 50, 60, 100, 80, scale=2)
    assert crop["image"]["width"] == 200
    assert crop["image"]["height"] == 160
    assert crop["original_offset"] == [50, 60]
    assert crop["scale"] == 2
    assert session.act(obs["observation_id"], "click", x=50, y=60)["outcome"] == "observed_after_action"


def test_wait_text_zero_timeout_distinguishes_match_from_timeout():
    session = Session(FakeDesktop())
    assert session.wait_for_text(42, "层高", 0)["matched"] is True
    assert session.wait_for_text(42, "not present", 0)["matched"] is False


def test_mouse_focus_change_inside_target_is_expected_during_drag(monkeypatch):
    import sys
    from types import SimpleNamespace
    from test_input import Mouse, Keyboard
    from bambu_mcp.windows import WindowsDriver
    desktop = FakeDesktop()
    state = desktop.observe(42, True)
    state["window"]["focus_hwnd"] = 0
    current = deepcopy(state["window"])
    mouse = Mouse()
    original_press = mouse.press
    def press(button, coords):
        original_press(button, coords)
        current["focus_hwnd"] = 123
    mouse.press = press
    driver = WindowsDriver.__new__(WindowsDriver)
    driver._window = lambda hwnd: deepcopy(current)
    driver._controls = {}
    driver.gui = SimpleNamespace(WindowFromPoint=lambda point: 42, IsChild=lambda a,b: False)
    monkeypatch.setitem(sys.modules, "pywinauto", SimpleNamespace(
        Desktop=lambda backend: object(), mouse=mouse, keyboard=Keyboard()))
    driver.perform(state, "drag", None, {"x": 10, "y": 10, "to_x": 30, "to_y": 30})
    assert mouse.points[-1] == (40, 50)
    assert not mouse.pressed


def test_native_import_delay_cannot_send_keys_after_foreground_changes(monkeypatch):
    import sys
    from types import SimpleNamespace
    from bambu_mcp.windows import WindowsDriver
    desktop = FakeDesktop()
    state = desktop.observe(42)
    state["window"]["focus_hwnd"] = 123
    current = deepcopy(state["window"])
    events = []
    def make_desktop(backend):
        current["foreground"] = False
        return object()
    driver = WindowsDriver.__new__(WindowsDriver)
    driver._window = lambda h: deepcopy(current)
    driver._controls = {}
    driver.gui = SimpleNamespace(IsChild=lambda a,b: True)
    monkeypatch.setitem(sys.modules, "pywinauto", SimpleNamespace(Desktop=make_desktop,
        keyboard=SimpleNamespace(send_keys=lambda *a,**kw: events.append(a)), mouse=object()))
    with pytest.raises(GuardError, match="changed"):
        driver.perform(state, "key", None, {"key": "Enter"})
    assert events == []


def test_empty_literal_replacement_clears_the_focused_edit(monkeypatch):
    import sys
    from types import SimpleNamespace
    from bambu_mcp.windows import WindowsDriver
    desktop = FakeDesktop()
    state = desktop.observe(42)
    state["window"]["focus_hwnd"] = 123
    edit = {"identity": ["win32", 123], "visible": True, "rect": [10, 10, 50, 30]}
    actual = ["old"]
    def keys(value, **kwargs):
        if value == "{BACKSPACE}": actual[0] = ""
    driver = WindowsDriver.__new__(WindowsDriver)
    driver._window = lambda h: deepcopy(state["window"])
    driver._controls = {("win32",123): 123}
    driver.gui = SimpleNamespace(IsChild=lambda a,b: True, WindowFromPoint=lambda p: 123)
    monkeypatch.setitem(sys.modules, "pywinauto", SimpleNamespace(
        Desktop=lambda backend: SimpleNamespace(window=lambda handle: SimpleNamespace(wrapper_object=lambda: SimpleNamespace(select=lambda: None))),
        keyboard=SimpleNamespace(send_keys=keys), mouse=object()))
    driver.perform(state, "type_text", edit, {"value": "", "replace": True})
    assert actual[0] == ""
