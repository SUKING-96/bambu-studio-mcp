"""A child target belongs to its real foreground parent chain, not its owner."""

from types import SimpleNamespace
import sys

import pytest

from bambu_mcp.core import GuardError, Session, fingerprint
from bambu_mcp.windows import WindowsDriver


@pytest.fixture
def child_scene(monkeypatch):
    from PIL import Image, ImageGrab
    from test_input import Keyboard

    scene = SimpleNamespace(foreground=10, hit=12, presses=[], menu_calls=[],
                            reported_root=None, after_move=None)
    scene.nodes = {
        10: dict(parent=0, owner=0, pid=7, title="Studio", class_name="wxWindowNR",
                 rect=(-3837, 48, -3000, 1100), client=(0, 0, 800, 1000),
                 origin=(-3827, 58), visible=True, enabled=True, minimized=False),
        11: dict(parent=10, owner=0, pid=7, title="", class_name="MediaPlayCtrl",
                 rect=(-3510, 940, -3400, 1000), client=(0, 0, 100, 40),
                 origin=(-3500, 950), visible=True, enabled=True, minimized=False),
        12: dict(parent=11, owner=0, pid=7, title="", class_name="wxWindow",
                 rect=(-3494, 957, -3439, 1017), client=(0, 0, 55, 60),
                 origin=(-3494, 957), visible=True, enabled=True, minimized=False),
        20: dict(parent=0, owner=10, pid=7, title="Dialog", class_name="#32770",
                 rect=(-3500, 200, -3200, 500), client=(0, 0, 300, 300),
                 origin=(-3500, 200), visible=True, enabled=True, minimized=False),
        99: dict(parent=0, owner=0, pid=9, title="Other", class_name="OtherApp",
                 rect=(0, 0, 500, 500), client=(0, 0, 500, 500),
                 origin=(0, 0), visible=True, enabled=True, minimized=False),
    }
    scene.context = dict(focus=12, menu_owner=0, menu_active=False)

    def ancestor(handle, flag):
        if flag == 1:
            return scene.nodes[handle]["parent"]
        assert flag == 2
        if scene.reported_root is not None:
            return scene.reported_root
        seen = set()
        while scene.nodes[handle]["parent"]:
            if handle in seen:
                return 0
            seen.add(handle)
            handle = scene.nodes[handle]["parent"]
        return handle

    def is_child(parent, handle):
        seen = set()
        while handle in scene.nodes and handle not in seen:
            seen.add(handle)
            handle = scene.nodes[handle]["parent"]
            if handle == parent:
                return True
        return False

    def menu(handle):
        scene.menu_calls.append(handle)
        if scene.nodes[handle]["parent"]:
            raise AssertionError("GetMenu(child) must not be called")
        return 0

    def enum_children(handle, visitor, arg):
        for candidate in scene.nodes:
            if is_child(handle, candidate):
                visitor(candidate, arg)

    gui = SimpleNamespace(
        IsWindow=lambda handle: handle in scene.nodes,
        IsWindowVisible=lambda handle: scene.nodes[handle]["visible"],
        IsWindowEnabled=lambda handle: scene.nodes[handle]["enabled"],
        IsIconic=lambda handle: scene.nodes[handle]["minimized"],
        GetClassName=lambda handle: scene.nodes[handle]["class_name"],
        GetWindowText=lambda handle: scene.nodes[handle]["title"],
        GetWindowRect=lambda handle: scene.nodes[handle]["rect"],
        GetClientRect=lambda handle: scene.nodes[handle]["client"],
        ClientToScreen=lambda handle, point: tuple(
            scene.nodes[handle]["origin"][i] + point[i] for i in (0, 1)),
        GetForegroundWindow=lambda: scene.foreground,
        GetWindow=lambda handle, flag: scene.nodes[handle]["owner"],
        GetAncestor=ancestor,
        GetParent=lambda handle: scene.nodes[handle]["parent"],
        GetWindowLong=lambda handle, index: 0x40000000 if scene.nodes[handle]["parent"] else 0,
        GetMenu=menu, GetMenuItemCount=lambda handle: 0,
        EnumChildWindows=enum_children,
        WindowFromPoint=lambda point: scene.hit,
        IsChild=is_child,
    )
    driver = WindowsDriver.__new__(WindowsDriver)
    driver.gui = gui
    driver.exe = r"C:\Program Files\Bambu Studio\bambu-studio.exe"
    driver.version = "02.08.04.57"
    driver.process = SimpleNamespace(
        GetWindowThreadProcessId=lambda handle: (1, scene.nodes[handle]["pid"]))
    driver.psutil = SimpleNamespace(Process=lambda pid: SimpleNamespace(
        exe=lambda: driver.exe if pid == 7 else r"C:\Other\other.exe",
        create_time=lambda: float(pid)))
    driver._thread_context = lambda handle: scene.context.copy()
    driver._text = lambda handle: scene.nodes[handle]["title"]
    driver._read_message = lambda *args: 700
    scene.driver = driver
    scene.image = Image.new("RGB", (55, 60))
    scene.image.putpixel((0, 0), (255, 255, 255))
    monkeypatch.setattr(ImageGrab, "grab", lambda **kwargs: scene.image.copy())

    def move(coords):
        if scene.after_move:
            scene.after_move()

    scene.keyboard = Keyboard()
    scene.keys = []
    scene.keyboard.send_keys = lambda keys, **kwargs: scene.keys.append(keys)
    mouse = SimpleNamespace(move=move,
        press=lambda button, coords: scene.presses.append((button, coords)),
        release=lambda **kwargs: None)
    monkeypatch.setitem(sys.modules, "pywinauto", SimpleNamespace(
        Desktop=lambda **kwargs: SimpleNamespace(window=lambda **kwargs: SimpleNamespace(
            wrapper_object=lambda: SimpleNamespace(), set_focus=lambda: None)),
        keyboard=scene.keyboard, mouse=mouse))
    return scene


def test_real_foreground_root_makes_its_verified_child_foreground(child_scene):
    window = child_scene.driver._window(12)

    assert window["foreground"] is True
    assert window["root_hwnd"] == 10
    assert window["root_rect"] == [-3837, 48, -3000, 1100]
    assert window["root_client_rect"] == [-3827, 58, -3027, 1058]
    assert [entry["hwnd"] for entry in window["ancestor_chain"]] == [11, 10]
    assert window["ancestor_chain"][0]["client_rect"] == [-3500, 950, -3400, 990]
    assert window["owner_hwnd"] == 0


def test_top_level_owner_does_not_make_a_background_dialog_foreground(child_scene):
    window = child_scene.driver._window(20)

    assert window["foreground"] is False
    assert window["root_hwnd"] == 20
    assert window["owner_hwnd"] == 10


def test_unrelated_foreground_does_not_authorize_studio_child(child_scene):
    child_scene.foreground = 99
    assert child_scene.driver._window(12)["foreground"] is False


def test_target_from_other_executable_remains_rejected(child_scene):
    with pytest.raises(GuardError, match="executable"):
        child_scene.driver._window(99)


@pytest.mark.parametrize("handle", [11, 10])
def test_cross_process_ancestor_is_not_accepted_as_studio_parent(child_scene, handle):
    child_scene.nodes[handle]["pid"] = 9
    with pytest.raises(GuardError, match="process|ancestor"):
        child_scene.driver._window(12)


@pytest.mark.parametrize("handle", [11, 10])
def test_hidden_ancestor_rejects_child_even_if_child_reports_visible(child_scene, handle):
    child_scene.nodes[handle]["visible"] = False
    with pytest.raises(GuardError, match="visible|ancestor"):
        child_scene.driver._window(12)


@pytest.mark.parametrize("handle", [12, 11, 10])
def test_disabled_target_or_ancestor_blocks_input(child_scene, handle):
    child_scene.nodes[handle]["enabled"] = False
    state = child_scene.driver.observe(12)
    assert state["window"]["enabled"] is False
    with pytest.raises(GuardError, match="enabled|disabled"):
        child_scene.driver.perform(state, "click", state["elements"][0], {})
    assert child_scene.presses == []


@pytest.mark.parametrize("handle", [12, 11, 10])
def test_minimized_target_or_ancestor_cannot_be_observed_for_input(child_scene, handle):
    child_scene.nodes[handle]["minimized"] = True
    with pytest.raises(GuardError, match="minimized"):
        child_scene.driver.observe(12)


@pytest.mark.parametrize("root,parent", [(0, 10), (10, 12), (10, 0)])
def test_invalid_or_cyclic_reported_root_fails_closed(child_scene, root, parent):
    child_scene.reported_root = root
    child_scene.nodes[11]["parent"] = parent
    with pytest.raises(GuardError, match="ancestor|root"):
        child_scene.driver._window(12)


def test_child_menu_read_skips_getmenu_and_preserves_freshness(child_scene):
    result = child_scene.driver.read_menu(12)

    assert result["items"] == []
    assert result["actions_dispatched"] == 0
    assert child_scene.menu_calls == []


def test_top_level_menu_read_still_uses_getmenu(child_scene):
    assert child_scene.driver.read_menu(10)["items"] == []
    assert child_scene.menu_calls == [10]


def test_popup_menu_read_still_uses_popup_message(child_scene):
    child_scene.nodes[20]["class_name"] = "#32768"
    child_scene.context.update(menu_active=True, menu_owner=10)
    result = child_scene.driver.read_menu(20)

    assert result["window"]["foreground"] is True
    assert result["items"] == []
    assert child_scene.menu_calls == []


def test_child_menu_read_rejects_parent_change_during_empty_snapshot(child_scene, monkeypatch):
    import bambu_mcp.menus as menu_module
    original = menu_module.menu_snapshot

    def snapshot(*args, **kwargs):
        result = original(*args, **kwargs)
        child_scene.nodes[11]["origin"] = (-3500, 940)
        return result

    monkeypatch.setattr(menu_module, "menu_snapshot", snapshot)
    with pytest.raises(GuardError, match="changed"):
        child_scene.driver.read_menu(12)


def test_child_observation_intersects_all_ancestor_client_rectangles(child_scene):
    result = child_scene.driver.observe(12)
    item, = result["elements"]

    assert item["rect"] == [-3494, 957, -3439, 1017]
    assert item["clip_rect"] == [-3494, 957, -3439, 990]
    assert item["center_in_viewport"] is True
    assert not any("menu read incomplete" in warning.lower() for warning in result["warnings"])


def test_parent_clipped_child_center_cannot_receive_element_input(child_scene):
    child_scene.nodes[11]["client"] = (0, 0, 100, 10)
    session = Session(child_scene.driver, mode="interactive")
    observation = session.observe(12, screenshot=True)

    assert observation["elements"][0]["center_in_viewport"] is False
    with pytest.raises(GuardError, match="viewport"):
        session.act(observation["observation_id"], "click", element_id="0")
    assert child_scene.presses == []


@pytest.mark.parametrize("change", ["root_rect", "parent_rect", "parent_client", "parent_origin"])
def test_ancestor_geometry_changes_invalidate_child_fingerprint(child_scene, change):
    before = child_scene.driver._window(12)
    if change == "root_rect":
        child_scene.nodes[10]["rect"] = (-3830, 48, -3000, 1100)
    elif change == "parent_rect":
        child_scene.nodes[11]["rect"] = (-3510, 940, -3400, 999)
    elif change == "parent_client":
        child_scene.nodes[11]["client"] = (0, 0, 100, 20)
    else:
        child_scene.nodes[11]["origin"] = (-3500, 940)
    after = child_scene.driver._window(12)

    assert before["rect"] == after["rect"]
    assert fingerprint({"window": before, "elements": []}) != fingerprint({"window": after, "elements": []})


def test_verified_child_click_still_requires_actual_target_hit(child_scene):
    state = child_scene.driver.observe(12)
    child_scene.driver.perform(state, "click", state["elements"][0], {})

    assert child_scene.presses == [("left", (-3467, 987))]


def test_child_click_rejects_overlay_even_inside_the_same_application(child_scene):
    state = child_scene.driver.observe(12)
    child_scene.hit = 11
    with pytest.raises(GuardError, match="covered"):
        child_scene.driver.perform(state, "click", state["elements"][0], {})
    assert child_scene.presses == []


@pytest.mark.parametrize("change", ["parent_client", "root_rect", "disabled", "minimized"])
def test_parent_change_during_pointer_move_prevents_press(child_scene, change):
    state = child_scene.driver.observe(12)

    def change_parent():
        if change == "parent_client":
            child_scene.nodes[11]["client"] = (0, 0, 100, 20)
        elif change == "root_rect":
            child_scene.nodes[10]["rect"] = (-3830, 48, -3000, 1100)
        elif change == "disabled":
            child_scene.nodes[11]["enabled"] = False
        else:
            child_scene.nodes[11]["minimized"] = True

    child_scene.after_move = change_parent
    with pytest.raises(GuardError, match="changed|minimized|enabled"):
        child_scene.driver.perform(state, "click", state["elements"][0], {})
    assert child_scene.presses == []


def test_changed_child_image_still_rejects_observation(child_scene):
    session = Session(child_scene.driver, mode="interactive")
    observation = session.observe(12, screenshot=True)
    child_scene.image.putpixel((10, 10), (255, 0, 0))
    with pytest.raises(GuardError, match="image changed"):
        session.act(observation["observation_id"], "click", x=10, y=10)
    assert child_scene.presses == []


@pytest.mark.parametrize("action,args", [("key", {"key": "Enter"}), ("command", {"command": "save_project_as_dialog"})])
def test_child_keyboard_actions_reject_focus_outside_observed_subtree(child_scene, action, args):
    child_scene.context["focus"] = 11
    state = child_scene.driver.observe(12)
    with pytest.raises(GuardError, match="focus.*outside"):
        child_scene.driver.perform(state, action, None, args)
    assert child_scene.keys == []
    assert child_scene.presses == []
