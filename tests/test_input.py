"""Exercise real input sequencing against an external-desktop substitute."""
import ctypes
import pytest
from bambu_mcp.input import pointer_action, inject_unicode, input_structures


class Mouse:
    def __init__(self):
        self.pressed = set()
        self.points = []
    def move(self, coords):
        self.points.append(coords)
    def press(self, button, coords):
        self.pressed.add(button)
    def release(self, button, coords):
        self.pressed.discard(button)
    def scroll(self, coords, wheel_dist):
        self.points.append(coords)


class Keyboard:
    def __init__(self):
        self.held = set()
    def send_keys(self, keys, **kwargs):
        name, state = keys.strip("{}").split()
        if state == "down": self.held.add(name)
        if state == "up": self.held.discard(name)


@pytest.mark.parametrize("failure", ["covered", "cancelled"])
def test_drag_releases_mouse_and_modifiers_when_interrupted(failure):
    mouse, keyboard = Mouse(), Keyboard()
    checks = [0]
    def check(point):
        checks[0] += 1
        if failure == "covered" and checks[0] > 3:
            raise RuntimeError("covered by another app")
    def cancelled():
        return failure == "cancelled" and len(mouse.points) > 2
    with pytest.raises(RuntimeError):
        pointer_action(mouse, keyboard, "drag", (10, 10), end=(50, 50),
                       modifiers=["Ctrl", "Shift"], check=check, cancelled=cancelled)
    assert mouse.pressed == set()
    assert keyboard.held == set()
    assert len(mouse.points) > 1  # proves the drag began before interruption


def test_right_button_drag_reaches_endpoint_and_does_not_leave_button_down():
    mouse, keyboard = Mouse(), Keyboard()
    pointer_action(mouse, keyboard, "drag", (1, 2), end=(20, 30), button="right")
    assert mouse.points[-1] == (20, 30)
    assert not mouse.pressed


def test_unicode_text_is_literal_and_has_correct_surrogate_pairs():
    recorded = []
    def send(count, packets, size):
        for p in packets:
            recorded.append((p.type, p.ki.wVk, p.ki.wScan, p.ki.dwFlags))
        return count
    inject_unicode("层高{^}%😀", send_input=send)
    expected = [0x5C42, 0x9AD8, ord('{'), ord('^'), ord('}'), ord('%'), 0xD83D, 0xDE00]
    assert recorded == [entry for n in expected for entry in [(1, 0, n, 4), (1, 0, n, 6)]]


def test_sendinput_partial_delivery_reports_unknown_outcome():
    with pytest.raises(RuntimeError, match="partial"):
        inject_unicode("ab", send_input=lambda count, packets, size: count - 1)


def test_windows_input_union_has_correct_abi_size():
    Input, KeyboardInput = input_structures()
    assert ctypes.sizeof(Input) == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)
    assert ctypes.sizeof(KeyboardInput) == (24 if ctypes.sizeof(ctypes.c_void_p) == 8 else 16)


def test_brush_stroke_follows_each_point_and_releases_on_interruption():
    mouse,keyboard=Mouse(),Keyboard()
    points=[(1,2),(3,7),(8,4),(10,11)]
    def check(point):
        if point==(10,11): raise RuntimeError('covered')
    with pytest.raises(RuntimeError,match='covered'):
        pointer_action(mouse,keyboard,'stroke',points[0],path=points,check=check,modifiers=['Shift'])
    assert (3,7) in mouse.points and (8,4) in mouse.points
    assert not mouse.pressed and not keyboard.held
