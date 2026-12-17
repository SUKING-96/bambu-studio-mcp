"""Literal Unicode and bounded pointer event sequences, with release on failure."""
import ctypes
from ctypes import wintypes
import time


MODIFIER_KEYS = {"Ctrl": "VK_CONTROL", "Shift": "VK_SHIFT", "Alt": "VK_MENU"}


def pointer_action(mouse, keyboard, action, start, end=None, button="left", modifiers=(),
                   steps=1, check=lambda point: None, cancelled=lambda: False, path=None):
    held, pressed, last = [], False, start
    if action == "right_click": button = "right"
    def validate(point):
        if cancelled(): raise RuntimeError("input request cancelled")
        check(point)
    try:
        validate(start)
        for modifier in modifiers:
            token = MODIFIER_KEYS[modifier]
            held.append(token)
            keyboard.send_keys("{" + token + " down}", turn_off_numlock=False)
        mouse.move(coords=start)
        if action == "hover": return
        if action == "scroll":
            mouse.scroll(coords=start, wheel_dist=steps)
            return
        repeat = 2 if action == "double_click" else 1
        for _ in range(repeat):
            validate(start)
            pressed = True
            mouse.press(button=button, coords=start)
            if action == "drag":
                for i in range(1, 25):
                    point = (round(start[0] + (end[0] - start[0]) * i / 24),
                             round(start[1] + (end[1] - start[1]) * i / 24))
                    validate(point)
                    mouse.move(coords=point)
                    last = point
                    time.sleep(0.01)
            elif action == 'stroke':
                for point in path[1:]:
                    validate(point)
                    mouse.move(coords=point)
                    last=point
                    time.sleep(0.01)
            mouse.release(button=button, coords=last)
            pressed = False
    finally:
        try:
            if pressed: mouse.release(button=button, coords=last)
        finally:
            failures = []
            for token in reversed(held):
                try:
                    keyboard.send_keys("{" + token + " up}", turn_off_numlock=False)
                except Exception as exc:
                    failures.append(str(exc))
            if failures:
                raise RuntimeError("modifier release failed; inspect keyboard state: " + "; ".join(failures))


def inject_unicode(text, send_input=None, check=lambda: None, cancelled=lambda: False):
    Input, KeyboardInput = input_structures()
    if send_input is None:
        send_input = ctypes.windll.user32.SendInput
        send_input.argtypes = [wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int]
        send_input.restype = wintypes.UINT
    raw = text.encode("utf-16-le")
    units = [int.from_bytes(raw[i:i+2], "little") for i in range(0, len(raw), 2)]
    for start in range(0, len(units), 16):
        if cancelled(): raise RuntimeError("text request cancelled; partial text may be present")
        check()
        packets = []
        for unit in units[start:start+16]:
            for flag in [4, 6]:
                item = Input()
                item.type, item.ki = 1, KeyboardInput(0, unit, flag, 0, 0)
                packets.append(item)
        array = (Input * len(packets))(*packets)
        if send_input(len(array), array, ctypes.sizeof(Input)) != len(array):
            raise RuntimeError("SendInput partial delivery; reobserve before any retry")


def input_structures():
    class KeyboardInput(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]
    class MouseInput(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]
    class InputUnion(ctypes.Union):
        _fields_ = [("ki", KeyboardInput), ("mi", MouseInput)]
    class Input(ctypes.Structure):
        _anonymous_ = ("payload",)
        _fields_ = [("type", wintypes.DWORD), ("payload", InputUnion)]
    return Input, KeyboardInput
