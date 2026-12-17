"""Catch basename-only process matching and DPI/window coordinate mistakes."""
import pytest
from bambu_mcp.windows import same_executable, screen_point, native_type, decode_native_text
from bambu_mcp.windows import WindowsDriver


def test_process_matching_uses_full_normalized_path():
    assert same_executable(r"C:\Program Files\Bambu Studio\bambu-studio.exe",
                           r"c:/Program Files/Bambu Studio/bambu-studio.exe")
    assert not same_executable(r"C:\other\bambu-studio.exe",
                               r"C:\Program Files\Bambu Studio\bambu-studio.exe")


def test_native_utf8_controls_preserve_chinese_labels():
    assert decode_native_text("层高".encode("utf-8")) == "层高"


def test_native_text_reader_uses_real_user32_api(monkeypatch):
    import ctypes
    from types import SimpleNamespace
    driver = WindowsDriver.__new__(WindowsDriver)
    driver.gui = SimpleNamespace()  # pywin32 does not expose IsWindowUnicode
    monkeypatch.setattr(ctypes.windll.user32, "IsWindowUnicode", lambda hwnd: 0)
    raw = "层高".encode("utf-8")
    def read(hwnd, message, wparam=0, lparam=0):
        if message == 0x000E:
            return len(raw)
        ctypes.memmove(lparam, raw + b"\0", len(raw) + 1)
        return len(raw)
    driver._read_message = read
    assert driver._text(42) == "层高"


def test_busy_dialog_caption_does_not_remove_root_or_shift_field_ids():
    """WM_GETTEXT on shell dialogs can time out even after the title was read."""
    from types import SimpleNamespace
    driver = WindowsDriver.__new__(WindowsDriver)
    window = {"hwnd": 42, "pid": 8, "focus_hwnd": 43, "minimized": False,
              "title": "选择模型文件"}
    driver._window = lambda hwnd: window.copy()
    def text(hwnd):
        if hwnd == 42:
            raise RuntimeError("control read timed out")
        return "cube.stl"
    driver._text = text
    driver.read_menu = lambda h: {'items':[]}
    driver.process = SimpleNamespace(GetWindowThreadProcessId=lambda h: (1, 8))
    driver.gui = SimpleNamespace(EnumChildWindows=lambda h, visit, arg: visit(43, arg),
        IsWindowVisible=lambda h: True, GetClassName=lambda h: "Edit" if h == 43 else "#32770",
        GetWindowLong=lambda h, flag: 0, GetWindowRect=lambda h: (0, 0, 100, 100),
        IsWindowEnabled=lambda h: True, GetParent=lambda h: 42 if h == 43 else 0,
        GetClientRect=lambda h:(0,0,100,100),ClientToScreen=lambda h,p:p)
    observed = driver.observe(42)
    assert not observed["truncated"]
    assert [(e["id"], e["native_hwnd"], e["name"]) for e in observed["elements"]] == [
        ("0", 42, "选择模型文件"), ("1", 43, "cube.stl")]


def test_hidden_windows_do_not_hide_later_visible_controls():
    from types import SimpleNamespace
    driver = WindowsDriver.__new__(WindowsDriver)
    window = {"hwnd": 42, "pid": 8, "focus_hwnd": 0, "minimized": False}
    driver._window = lambda hwnd: window.copy()
    driver._text = lambda hwnd: "visible"
    driver.read_menu = lambda h: {'items':[]}
    driver.process = SimpleNamespace(GetWindowThreadProcessId=lambda h: (1, 8))
    def enum(hwnd, visitor, arg):
        for h in [*range(100, 1400), 9999]:
            visitor(h, arg)
    driver.gui = SimpleNamespace(EnumChildWindows=enum,
        IsWindowVisible=lambda h: h in {42, 9999}, GetClassName=lambda h: "wxWindowNR",
        GetWindowLong=lambda h, flag: 0, GetWindowRect=lambda h: (0, 0, 100, 100),
        IsWindowEnabled=lambda h: True, GetParent=lambda h: 42,
        GetClientRect=lambda h:(0,0,100,100),ClientToScreen=lambda h,p:p)
    observed = driver.observe(42)
    assert [e["native_hwnd"] for e in observed["elements"]] == [42, 9999]
    assert not observed["truncated"]


def test_inventory_discovers_hidden_labels_without_reading_edit_values():
    from types import SimpleNamespace
    driver = WindowsDriver.__new__(WindowsDriver)
    driver._window = lambda h: {"hwnd": 42, "pid": 8}
    driver.process = SimpleNamespace(GetWindowThreadProcessId=lambda h: (1, 8))
    def text(hwnd):
        assert hwnd != 44, "hidden Edit value must not be read for inventory"
        return "隐藏标签" if hwnd == 45 else "root"
    driver._text = text
    def enum(hwnd, visit, arg):
        for h in [44, 45]: visit(h, arg)
    driver.gui = SimpleNamespace(EnumChildWindows=enum, GetClassName=lambda h: "Edit" if h == 44 else "Static",
        GetWindowLong=lambda h, f: 0, GetParent=lambda h: 42,
        IsWindowVisible=lambda h: h == 42, IsWindowEnabled=lambda h: True)
    result = driver.scan_controls(42)
    assert result["inventory_only"]
    assert "observation_id" not in result
    assert any(c["text"] == "隐藏标签" and c["visible"] is False for c in result["controls"])
    assert next(c for c in result["controls"] if c["native_hwnd"] == 44)["text"] == "[input value omitted from inventory]"


def test_direct_value_write_cannot_target_a_sibling_obscured_control():
    from types import SimpleNamespace
    driver = WindowsDriver.__new__(WindowsDriver)
    driver.gui = SimpleNamespace(WindowFromPoint=lambda p: 99,
                                 IsChild=lambda parent, child: parent == 42 and child == 99)
    with pytest.raises(ValueError, match="covered|control"):
        driver._check_control_hit(42, 123, [10, 10, 50, 30])


@pytest.mark.parametrize("replacement", ["0.16", ""])
def test_literal_text_replacement_selects_native_edit_before_typing(monkeypatch, replacement):
    """Separate send_keys calls must not assume a modifier stays held."""
    import sys
    from types import SimpleNamespace
    import bambu_mcp.input as input_module
    value, selection = ["0.2"], [None]
    def select(start=0, end=None):
        selection[0] = (start, len(value[0]) if end is None else end)
    def insert(text):
        if selection[0] is None:
            value[0] += text
        else:
            a, b = selection[0]
            value[0] = value[0][:a] + text + value[0][b:]
            selection[0] = None
    control = SimpleNamespace(select=select)
    # Emulate an external keyboard library that releases modifiers between calls.
    def send_keys(keys, **kwargs):
        if keys == "a": insert("a")
        elif keys == "{BACKSPACE}": insert("")
    monkeypatch.setitem(sys.modules, "pywinauto", SimpleNamespace(
        Desktop=lambda **kw: SimpleNamespace(window=lambda **kw: SimpleNamespace(wrapper_object=lambda: control)),
        keyboard=SimpleNamespace(send_keys=send_keys), mouse=SimpleNamespace()))
    monkeypatch.setattr(input_module, "inject_unicode", lambda text, **kw: (kw["check"](), insert(text)))
    driver = WindowsDriver.__new__(WindowsDriver)
    window = {"hwnd": 42, "foreground": True, "enabled": True, "focus_hwnd": 43}
    driver._window = lambda h: window.copy()
    driver._controls = {("win32", 43): 43}
    driver._check_control_hit = lambda *args: None
    driver.gui = SimpleNamespace(IsChild=lambda p, c: p == 42 and c == 43)
    element = {"identity": ["win32", 43], "visible": True, "rect": [0, 0, 100, 20]}
    driver.perform({"window": window}, "type_text", element, {"value": replacement, "replace": True})
    assert value[0] == replacement


@pytest.mark.parametrize("name,style,expected", [
    ("Edit", 0, "Edit"), ("ComboBox", 0, "ComboBox"),
    ("Button", 3, "CheckBox"), ("Button", 9, "RadioButton"),
    ("wxWindowNR", 3, "Pane"), ("Button", 7, "Group"),
])
def test_custom_panels_are_not_mistaken_for_editable_controls(name, style, expected):
    assert native_type(name, style) == expected
    assert not same_executable(r"C:\Program Files\Bambu Studio\evil.exe",
                               r"C:\Program Files\Bambu Studio\bambu-studio.exe")


def test_negative_monitor_origin_keeps_window_relative_pixels():
    state = {"window": {"rect": [-1900, 50, -1100, 650]},
             "image": {"width": 800, "height": 600}}
    assert screen_point(state, 10, 20) == (-1890, 70)


def test_client_image_origin_excludes_invisible_window_frame():
    state = {"window": {"rect": [594, 294, 2829, 1817]},
             "image": {"width": 2215, "height": 1512,
                       "screen_rect": [604, 295, 2819, 1807]}}
    assert screen_point(state, 0, 0) == (604, 295)
    assert screen_point(state, 2214, 1511) == (2818, 1806)


@pytest.mark.parametrize("image,x,y", [
    ({"width": 400, "height": 300}, 10, 20),
    ({"width": 800, "height": 600}, 800, 20),
    ({"width": 800, "height": 600}, 2, -1),
])
def test_unmapped_or_outside_image_cannot_be_clicked(image, x, y):
    with pytest.raises(ValueError):
        screen_point({"window": {"rect": [100, 50, 900, 650]}, "image": image}, x, y)


@pytest.fixture
def native_pointer_target(monkeypatch):
    """Run real driver/input guards while substituting only the external desktop."""
    import sys
    from types import SimpleNamespace
    from test_input import Keyboard
    scene = SimpleNamespace(hit=43, cover_on_move=False, presses=[], moves=[], keyboard=Keyboard())
    def move(coords):
        scene.moves.append(coords)
        if scene.cover_on_move:
            scene.hit = 44
    mouse = SimpleNamespace(move=move,
        press=lambda button, coords: scene.presses.append((button, coords, scene.hit)),
        release=lambda **kwargs: None)
    control = SimpleNamespace()
    monkeypatch.setitem(sys.modules, "pywinauto", SimpleNamespace(
        Desktop=lambda **kwargs: SimpleNamespace(window=lambda **kwargs: SimpleNamespace(wrapper_object=lambda: control)),
        mouse=mouse, keyboard=scene.keyboard))
    scene.window = {"hwnd": 42, "foreground": True, "enabled": True, "focus_hwnd": 43,
                    "pid": 8, "process_started": 1, "rect": [0, 0, 100, 100]}
    scene.state = {"window": scene.window, "image": {"width": 100, "height": 100}}
    scene.element = {"identity": ["win32", 43], "type": "Button", "visible": True,
                     "native_hwnd": 43, "rect": [10, 10, 50, 30]}
    scene.driver = WindowsDriver.__new__(WindowsDriver)
    scene.driver._window = lambda hwnd: scene.window.copy()
    scene.driver._controls = {("win32", 43): 43}
    # 43 is the target, 44 its sibling overlay, and 45 a child of 43.
    scene.driver.gui = SimpleNamespace(WindowFromPoint=lambda point: scene.hit,
        IsChild=lambda parent, child: (parent == 42 and child in {43, 44, 45}) or (parent == 43 and child == 45))
    return scene


@pytest.mark.parametrize("action", ["click", "double_click", "right_click"])
@pytest.mark.parametrize("cover_on_move", [False, True])
def test_native_click_rejects_sibling_overlay_before_press(native_pointer_target, action, cover_on_move):
    scene = native_pointer_target
    scene.cover_on_move = cover_on_move
    scene.hit = 43 if cover_on_move else 44
    with pytest.raises(ValueError, match="covered|control"):
        scene.driver.perform(scene.state, action, scene.element, {"modifiers": ["Ctrl"]})
    assert scene.presses == []
    assert scene.keyboard.held == set()


@pytest.mark.parametrize("kind", ["Button", "CheckBox", "RadioButton", "Edit", "Password", "ComboBox", "ListItem", "TabItem"])
@pytest.mark.parametrize("hit", [43, 45])
def test_native_click_accepts_target_or_descendant(native_pointer_target, kind, hit):
    scene = native_pointer_target
    scene.element["type"] = kind
    scene.hit = hit
    scene.driver.perform(scene.state, "click", scene.element, {})
    assert scene.presses == [("left", (30, 20), hit)]


@pytest.mark.parametrize("kind", ["Pane", "Group", "Text", "MenuItem"])
def test_visual_element_click_keeps_window_hit_semantics(native_pointer_target, kind):
    scene = native_pointer_target
    scene.element["type"] = kind
    scene.hit = 44
    if kind == "MenuItem":
        scene.element.update(identity=["menu", 700, 0], native_hwnd=42)
        scene.driver._controls = {("menu", 700, 0): 42}
    scene.driver.perform(scene.state, "click", scene.element, {})
    assert scene.presses == [("left", (30, 20), 44)]


def test_element_drag_may_cross_a_sibling_inside_target_window(native_pointer_target, monkeypatch):
    import bambu_mcp.input as input_module
    monkeypatch.setattr(input_module.time, "sleep", lambda seconds: None)
    scene = native_pointer_target
    scene.cover_on_move = True
    scene.driver.perform(scene.state, "drag", scene.element, {"to_x": 90, "to_y": 90})
    assert scene.presses == [("left", (30, 20), 44)]
    assert scene.moves[-1] == (90, 90)
