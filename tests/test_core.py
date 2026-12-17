"""Catch wrong-target, stale-state, unintended-input and false-success regressions."""
from copy import deepcopy
import pytest

from bambu_mcp.core import Session, GuardError


class FakeDesktop:
    """External Windows/UIA boundary; no real app is touched by these tests."""
    def __init__(self):
        self.state = {
            "window": {"hwnd": 42, "pid": 8, "title": "test - BambuStudio",
                       "app_version": "02.08.04.57",
                       "exe": "C:/Bambu/bambu-studio.exe", "rect": [10, 20, 810, 620],
                       "enabled": True, "foreground": True, "minimized": False},
            "elements": [
                {"id": "0", "identity": [1, 5], "name": "层高", "type": "Edit",
                 "value": "0.20", "enabled": True, "rect": [30, 40, 90, 60]},
                {"id": "1", "identity": [1, 6], "name": "准备", "type": "Button",
                 "value": None, "enabled": True, "rect": [100, 40, 160, 60]},
            ],
            "image": None, "truncated": False, "warnings": [],
        }
        self.events = []
        self.fail_input = False
        self.ignore_text = False

    def windows(self):
        return [deepcopy(self.state["window"])]

    def observe(self, hwnd, screenshot=False):
        assert hwnd == 42
        state = deepcopy(self.state)
        if screenshot:
            state["image"] = {"png": b"test png", "width": 800, "height": 600}
        return state

    def perform(self, state, action, element, args):
        self.events.append((action, element, args))
        if self.fail_input:
            raise RuntimeError("injected external input failure")
        if action in {"set_text", "type_text"} and not self.ignore_text:
            self.state["elements"][0]["value"] = args["value"]


@pytest.fixture
def desktop():
    return FakeDesktop()


def test_default_mode_cannot_send_input(desktop):
    session = Session(desktop)
    obs = session.observe(42)
    with pytest.raises(GuardError, match="read-only"):
        session.act(obs["observation_id"], "click", element_id="1")
    assert desktop.events == []


def test_expired_observation_cannot_act(desktop):
    now = [0.0]
    session = Session(desktop, mode="interactive", clock=lambda: now[0])
    obs = session.observe(42)
    now[0] = 61
    with pytest.raises(GuardError, match="expired"):
        session.act(obs["observation_id"], "click", element_id="1")
    assert desktop.events == []


def test_slow_refresh_cannot_execute_after_observation_deadline(desktop):
    now = [0.0]
    session = Session(desktop, mode="interactive", clock=lambda: now[0])
    obs = session.observe(42)
    original = desktop.observe
    def slow_refresh(*args, **kwargs):
        now[0] = 61
        return original(*args, **kwargs)
    desktop.observe = slow_refresh
    with pytest.raises(GuardError, match="expired"):
        session.act(obs["observation_id"], "click", element_id="1")
    assert desktop.events == []


def test_cancelled_request_does_not_send_delayed_input(desktop):
    cancelled = [False]
    session = Session(desktop, mode="interactive")
    obs = session.observe(42)
    original = desktop.observe
    def interrupted_refresh(*args, **kwargs):
        cancelled[0] = True
        return original(*args, **kwargs)
    desktop.observe = interrupted_refresh
    with pytest.raises(GuardError, match="cancelled"):
        session.act(obs["observation_id"], "click", element_id="1", _cancelled=lambda: cancelled[0])
    assert desktop.events == []


@pytest.mark.parametrize("change", ["name", "rect", "pid", "value"])
def test_ui_or_window_change_requires_new_observation(desktop, change):
    session = Session(desktop, mode="interactive")
    obs = session.observe(42)
    if change == "rect":
        desktop.state["window"]["rect"] = [11, 20, 811, 620]
    elif change == "pid":
        desktop.state["window"]["pid"] = 9
    else:
        desktop.state["elements"][0][change] = "different"
    with pytest.raises(GuardError, match="changed"):
        session.act(obs["observation_id"], "click", element_id="1")
    assert desktop.events == []


def test_observation_is_single_use_even_when_input_fails(desktop):
    session = Session(desktop, mode="interactive")
    obs = session.observe(42)
    desktop.fail_input = True
    result = session.act(obs["observation_id"], "click", element_id="1")
    assert result["outcome"] == "unknown"
    with pytest.raises(GuardError, match="unknown|consumed"):
        session.act(obs["observation_id"], "click", element_id="1")
    assert len(desktop.events) == 1


def test_second_observation_invalidates_previous_ids(desktop):
    session = Session(desktop, mode="interactive")
    old = session.observe(42)
    session.observe(42)
    with pytest.raises(GuardError, match="unknown|consumed"):
        session.act(old["observation_id"], "click", element_id="1")
    assert desktop.events == []


def test_text_is_only_set_on_edit_and_read_back(desktop):
    session = Session(desktop, mode="interactive")
    obs = session.observe(42)
    with pytest.raises(GuardError, match="Edit"):
        session.act(obs["observation_id"], "set_text", element_id="1", value="0.12")
    obs = session.observe(42)
    result = session.act(obs["observation_id"], "set_text", element_id="0", value="0.12")
    assert result["outcome"] == "value_verified"
    assert result["observation"]["elements"][0]["value"] == "0.12"


def test_value_not_applied_is_not_reported_as_success(desktop):
    session = Session(desktop, mode="interactive")
    desktop.ignore_text = True
    obs = session.observe(42)
    result = session.act(obs["observation_id"], "set_text", element_id="0", value="0.12")
    assert result["outcome"] == "verification_failed"


@pytest.mark.parametrize("args", [{"x": 100, "y": 40}, {"x": -1, "y": 20}, {"x": 800, "y": 20}])
def test_coordinate_input_requires_in_bounds_screenshot(desktop, args):
    session = Session(desktop, mode="interactive")
    obs = session.observe(42, screenshot=args["x"] != 100)
    with pytest.raises(GuardError, match="screenshot|bounds"):
        session.act(obs["observation_id"], "click", **args)
    assert desktop.events == []


def test_coordinates_are_target_window_pixels(desktop):
    session = Session(desktop, mode="interactive")
    obs = session.observe(42, screenshot=True)
    result = session.act(obs["observation_id"], "click", x=799, y=599)
    assert result["outcome"] == "observed_after_action"
    assert desktop.events[0][2]["x"] == 799


def test_background_or_disabled_window_cannot_receive_input(desktop):
    session = Session(desktop, mode="interactive")
    desktop.state["window"]["foreground"] = False
    obs = session.observe(42)
    with pytest.raises(GuardError, match="foreground"):
        session.act(obs["observation_id"], "click", element_id="1")
    assert desktop.events == []


def test_custom_drawn_pane_cannot_be_clicked_without_visual_observation(desktop):
    desktop.state["elements"][1]["type"] = "Pane"
    session = Session(desktop, mode="interactive")
    obs = session.observe(42)
    with pytest.raises(GuardError, match="screenshot"):
        session.act(obs["observation_id"], "click", element_id="1")
    assert desktop.events == []


@pytest.mark.parametrize("key", ["Win+R", "Ctrl+S", "{ENTER}powershell", "ALT+F4"])
def test_only_explicit_navigation_keys_are_accepted(desktop, key):
    session = Session(desktop, mode="interactive")
    obs = session.observe(42)
    with pytest.raises(GuardError, match="key"):
        session.act(obs["observation_id"], "key", key=key)
    assert desktop.events == []
