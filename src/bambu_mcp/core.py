"""Single-step input with window, freshness and readback checks.

This is a UI race guard, not a physical printer safety controller.
"""
from copy import deepcopy
from io import BytesIO
import hashlib
import json
import math
import secrets
import time


class GuardError(ValueError):
    pass


NAV_KEYS = {
    "Tab": "{TAB}", "Shift+Tab": "+{TAB}", "Enter": "{ENTER}",
    "Escape": "{ESC}", "Up": "{UP}", "Down": "{DOWN}",
    "Left": "{LEFT}", "Right": "{RIGHT}", "Home": "{HOME}",
    "End": "{END}", "PageUp": "{PGUP}", "PageDown": "{PGDN}",
}
POINTER_ACTIONS = {"click", "double_click", "right_click", "hover", "drag", "stroke", "scroll"}
INPUT_ACTIONS = POINTER_ACTIONS | {"activate", "set_text", "set_multiline", "type_text", "select", "set_toggle", "key", "command", "menu_select"}


def fingerprint(state):
    data = {"window": state["window"], "elements": state["elements"],
            "truncated": state.get("truncated", False)}
    if state.get("image"):
        data["image_hash"] = hashlib.sha256(state["image"]["png"]).hexdigest()
    if state.get('menus'): data['menus']=state['menus']
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Session:
    def __init__(self, driver, mode="read-only", clock=None):
        if mode not in {"read-only", "interactive"}:
            raise ValueError("mode must be read-only or interactive")
        self.driver, self.mode, self.clock = driver, mode, clock or time.monotonic
        self._current = None

    def windows(self):
        return self.driver.windows()

    def scan_controls(self, hwnd, query="", offset=0, limit=100):
        return self.driver.scan_controls(hwnd, query, offset, limit)

    def read_menu(self,hwnd):
        return self.driver.read_menu(hwnd)

    def select_menu_item(self, observation_id, menu_path, **kwargs):
        """Select one exact visible popup path through the ordinary click guard."""
        return self.act(observation_id, "menu_select", menu_path=menu_path, **kwargs)

    def locate_parameter(self, hwnd, key, labels, scope):
        from .bindings import locate_controls
        observation = self.observe(hwnd, screenshot=True)
        return {"parameter_key": key, "expected_scope": scope,
                "binding": locate_controls(observation["elements"], labels), "observation": observation}

    def observe(self, hwnd, screenshot=False):
        self._current = None
        state = self.driver.observe(hwnd, screenshot=screenshot)
        token = secrets.token_urlsafe(18)
        self._current = (token, self.clock(), deepcopy(state), screenshot)
        return {**state, "observation_id": token, "expires_in_seconds": 60,
                "mode": self.mode, "coordinate_space": "original_window_image_pixels"}

    def compare_view(self, hwnd, region=None, interval_seconds=1, _cancelled=lambda: False):
        """Two read-only captures of one exact target; never infer camera health."""
        if (type(interval_seconds) not in {int, float} or not 0 <= interval_seconds <= 3
                or not math.isfinite(interval_seconds)):
            raise GuardError("capture interval must be a finite number in 0..3 seconds")

        def check_cancelled():
            if _cancelled():
                self._current = None
                raise GuardError("capture comparison request was cancelled")

        started = self.clock()
        observations = []
        for stage in ("first_capture", "second_capture"):
            check_cancelled()
            try:
                observation = self.observe(hwnd, screenshot=True)
            except (ValueError, RuntimeError, OSError) as exc:
                self._current = None
                check_cancelled()
                return {"comparison_status": "unknown", "reason": str(exc), "stage": stage,
                        "observation": None, "interval_seconds": interval_seconds,
                        "evidence": "bounded_window_capture_unavailable_no_input_or_retry"}
            observations.append(observation)
            check_cancelled()
            if stage == "first_capture":
                time.sleep(interval_seconds)
                check_cancelled()

        first, second = observations
        identity_keys = ("pid", "process_started", "exe", "hwnd", "app_version", "client_rect")
        missing_or_changed = [key for key in identity_keys
                              if first["window"].get(key) is None or second["window"].get(key) is None
                              or first["window"][key] != second["window"][key]]
        result = {"interval_seconds": interval_seconds, "elapsed_seconds": self.clock() - started,
                  "observation": second,
                  "evidence": "two_window_captures_not_camera_liveness_or_print_quality"}
        if missing_or_changed:
            return {**result, "comparison_status": "unknown",
                    "reason": "window identity/geometry metadata missing or changed: " + ", ".join(missing_or_changed)}
        from .visual import compare_frames
        comparison = compare_frames(first.get("image"), second.get("image"), region=region)
        check_cancelled()
        return {**result, "comparison_status": comparison.get("comparison_status", "unknown"),
                "comparison": comparison}

    def crop(self, observation_id, x, y, width, height, scale=2):
        prior = self._current
        if prior is None or prior[0] != observation_id or self.clock() - prior[1] > 60:
            raise GuardError("unknown, consumed or expired observation")
        state = prior[2]
        image = state.get("image")
        if not image:
            raise GuardError("crop requires a screenshot observation")
        if not (all(type(v) is int for v in [x, y, width, height, scale]) and
                x >= 0 and y >= 0 and width > 0 and height > 0 and 1 <= scale <= 4 and
                x + width <= image["width"] and y + height <= image["height"] and
                width * height * scale * scale <= 4000000):
            raise GuardError("crop bounds/scale exceed original image or 4 megapixels")
        from PIL import Image
        with Image.open(BytesIO(image["png"])) as source:
            cropped = source.crop((x, y, x + width, y + height))
            cropped = cropped.resize((width * scale, height * scale))
            stream = BytesIO()
            cropped.save(stream, "PNG")
        return {"observation_id": observation_id, "original_offset": [x, y], "scale": scale,
                "coordinate_mapping": "original_x = crop_x / scale + offset_x; same for y",
                "image": {"png": stream.getvalue(), "width": width * scale, "height": height * scale}}

    def wait_for_text(self, hwnd, text, timeout_seconds=5):
        if not text or len(text) > 256 or not 0 <= timeout_seconds <= 10:
            raise GuardError("text is required and timeout must be 0..10 seconds")
        deadline = self.clock() + timeout_seconds
        while True:
            result = self.observe(hwnd)
            matches = [e["id"] for e in result["elements"]
                       if text.casefold() in (str(e.get("name", "")) + " " + str(e.get("value", ""))).casefold()]
            if matches or self.clock() >= deadline:
                return {"matched": bool(matches), "element_ids": matches, "observation": result,
                        "evidence": "native_text_match_only_not_print_or_slice_acceptance"}
            time.sleep(min(0.25, max(0, deadline - self.clock())))

    def act(self, observation_id, action, **args):
        if self.mode != "interactive":
            raise GuardError("read-only mode: restart with --mode interactive to allow UI input")
        prior, self._current = self._current, None  # consume on every attempted input
        if prior is None or prior[0] != observation_id:
            raise GuardError("unknown or consumed observation; observe again")
        _, created, state, had_screenshot = prior
        if self.clock() - created > 60:
            raise GuardError("observation expired; observe again")
        if action not in INPUT_ACTIONS:
            raise GuardError("unsupported action")
        fresh = self.driver.observe(state["window"]["hwnd"], screenshot=had_screenshot)
        if self.clock() - created > 60:
            raise GuardError("observation expired during refresh; observe again")
        if args.get("_cancelled", lambda: False)():
            raise GuardError("request was cancelled; no input sent")
        if fingerprint(state) != fingerprint(fresh):
            raise GuardError("window, UI or image changed; observe again")
        window = fresh["window"]
        if not window["enabled"] or window["minimized"]:
            raise GuardError("window is disabled or minimized; inspect its dialog/window first")
        if action != "activate" and not window["foreground"]:
            raise GuardError("window must be foreground; activate with a new observation first")
        if action == "menu_select":
            from .menus import menu_selection_target
            try:
                target = menu_selection_target(fresh, args.get("menu_path"))
            except ValueError as exc:
                raise GuardError(str(exc)) from exc
            # Reuse the actual one-click path; no WM_COMMAND, menu opening,
            # keyboard accelerator or alternate focus/occlusion path exists.
            args = {"element_id": target["id"], "_cancelled": args.get("_cancelled", lambda: False),
                    "_menu_selection": {"path": list(args["menu_path"]), "menus": deepcopy(fresh["menus"])}}
            action = "click"
        element_id = args.get("element_id")
        element = None
        if element_id is not None:
            element = next((e for e in fresh["elements"] if e["id"] == element_id), None)
            if element is None or not element["enabled"]:
                raise GuardError("element missing or disabled")
            if not element.get("in_viewport",True) or not element.get("center_in_viewport",True):
                raise GuardError("element center is clipped outside ancestor viewport; scroll and observe again")
        if action == "click" and element and element["type"] in {"Pane", "Group", "Text", "MenuItem"} and not fresh.get("image"):
            raise GuardError("custom-drawn/container click requires a fresh screenshot")
        if args.get("button", "left") not in {"left", "middle", "right"}:
            raise GuardError("invalid pointer button")
        modifiers = args.get("modifiers") or []
        if not isinstance(modifiers, list) or len(modifiers) > 3 or len(set(modifiers)) != len(modifiers) or any(m not in {"Ctrl", "Shift", "Alt"} for m in modifiers):
            raise GuardError("invalid pointer modifiers")
        if action in {"set_text", "set_multiline", "type_text", "select", "set_toggle"} and element is None:
            raise GuardError("this action needs an observed element_id")
        if action in {"set_text", "type_text"}:
            if element["type"] != "Edit":
                raise GuardError("set_text only supports Edit controls")
            if not isinstance(args.get("value"), str) or len(args["value"]) > 2048 or any(ord(c) < 32 for c in args["value"]):
                raise GuardError("value must be a single line of at most 2048 characters")
            if action == "type_text" and (not element.get("focused") or not element.get("native_hwnd") or element["native_hwnd"] != window.get("focus_hwnd")):
                raise GuardError("type_text requires the observed native Edit to have keyboard focus")
        if action == "set_multiline":
            if element["type"] != "Edit" or not element.get("multiline"):
                raise GuardError("set_multiline requires an observed native multiline Edit")
            value=args.get("value")
            if not isinstance(value,str) or len(value)>32768 or any(ord(c)<32 and c not in '\r\n\t' for c in value):
                raise GuardError("multiline value must be at most 32768 characters with only newline/tab controls")
        if action == "select" and (element["type"] not in {"ComboBox", "ListItem", "TabItem", "RadioButton"} or not isinstance(args.get("value"), str)):
            raise GuardError("select needs a supported selection control and a string value")
        if action == "set_toggle" and (element["type"] != "CheckBox" or not isinstance(args.get("checked"), bool)):
            raise GuardError("set_toggle needs a CheckBox and boolean checked")
        if action == "key" and args.get("key") not in NAV_KEYS:
            raise GuardError("key is not an allowed navigation key")
        if action == "command":
            from .commands import native_keys, commands_for_version
            version = window.get("app_version")
            try:
                commands = commands_for_version(version)
                keys = native_keys(version, args.get("command"))
            except ValueError as exc:
                raise GuardError(str(exc)) from exc
            if version == "02.09.02.65":
                identity = window.get("executable_file_identity")
                if (window.get("app_version_source") != "on_disk_PE_metadata_not_loaded_binary_verification"
                        or not isinstance(identity, list) or len(identity) != 5
                        or any(type(value) is not int for value in identity)
                        or window.get("app_version_error") is not None):
                    raise GuardError("2.9 commands require fresh executable version metadata")
            # The native adapter's fixed key dispatch is retained. A future
            # version with different keys needs its own reviewed adapter too.
            if args["command"] not in commands or commands[args["command"]]["keys"] != keys:
                raise GuardError("versioned command requires a different native key adapter")
            if not fresh.get("image"):
                raise GuardError("named application commands require a screenshot")
            if element or any(e.get("focused") and e["type"] in {"Edit", "Password", "ComboBox"} for e in fresh["elements"]):
                raise GuardError("application command must not run while a text field is focused")
            if window.get('menu_active'): raise GuardError('close active menu before an application command')
            if commands[args['command']].get('requires_canvas_focus') and not any(
                e['type']=='Pane' and e.get('focused') and e.get('native_hwnd')==window.get('focus_hwnd')
                and e.get('native_hwnd')!=window['hwnd'] for e in fresh['elements']):
                raise GuardError('model tool requires an observed focused canvas Pane; visually verify canvas and selection')
        if action in POINTER_ACTIONS - {"click"} or (action == "click" and element is None):
            image = fresh.get("image")
            if image is None:
                raise GuardError("coordinate input requires a successful fresh screenshot")
            x, y = args.get("x"), args.get("y")
            if action=='stroke':
                if element is not None: raise GuardError('stroke uses screenshot points, not element_id')
                points=args.get('points')
                if not isinstance(points,list) or not 2<=len(points)<=200 or any(
                    not isinstance(p,list) or len(p)!=2 or any(type(v) is not int for v in p)
                    or not 0<=p[0]<image['width'] or not 0<=p[1]<image['height'] for p in points):
                    raise GuardError('stroke requires 2..200 integer point pairs inside the current image')
                x,y=points[0]
                args.update(x=x,y=y)
            if not (type(x) is int and type(y) is int and 0 <= x < image["width"] and 0 <= y < image["height"]):
                raise GuardError("coordinates outside original image bounds")
            if action == "scroll" and (type(args.get("steps")) is not int or not 1 <= abs(args["steps"]) <= 8):
                raise GuardError("scroll steps must be -8..-1 or 1..8")
            if action == "drag":
                ex, ey = args.get("to_x"), args.get("to_y")
                if not (type(ex) is int and type(ey) is int and 0 <= ex < image["width"] and 0 <= ey < image["height"]):
                    raise GuardError("drag endpoint outside original image bounds")
        try:
            if args.get("_cancelled", lambda: False)():
                raise GuardError("request was cancelled; no input sent")
            self.driver.perform(fresh, action, element, args)
            result,available = self._after_action(window,had_screenshot,args.get("_cancelled",lambda:False))
        except Exception as exc:
            self._current = None
            return {"outcome": "unknown", "error": str(exc),
                    "next_step": "Reobserve. Input may have occurred; never automatically retry."}
        outcome = "observed_after_action"
        if action in {"set_text", "set_multiline", "set_toggle"} or (action == "type_text" and args.get("replace", True)):
            after = next((e for e in result["elements"] if e["identity"] == element["identity"]), None)
            expected = args.get("value") if action != "set_toggle" else args["checked"]
            actual = after.get("value") if after else None
            if action == "set_multiline" and isinstance(actual,str):
                actual=actual.replace('\r\n','\n').replace('\r','\n')
                expected=expected.replace('\r\n','\n').replace('\r','\n')
            outcome = "value_verified" if actual == expected and not (after or {}).get("value_truncated") else "verification_failed"
        return {"outcome": outcome, "observation": result, "available_windows": available,
                "previous_hwnd": window["hwnd"],
                "meaning": "UI observation only; not a print, slice or physical-quality acceptance"}

    def _after_action(self, window, screenshot, cancelled):
        """Retry observation briefly during dialog creation, never replay input."""
        error=None
        for attempt in range(11):
            if cancelled(): raise GuardError("request cancelled after input; reobserve")
            available=self.driver.windows()
            family = {window["hwnd"]}
            if window.get("owner_hwnd"): family.add(window["owner_hwnd"])
            for _ in range(8):
                before = len(family)
                family.update(w["hwnd"] for w in available if w.get("pid") == window["pid"] and w.get("owner_hwnd") in family)
                if len(family) == before: break
            foreground = [w for w in available if w.get("pid") == window["pid"] and w["hwnd"] in family
                          and w.get("foreground") and w.get("enabled") and not w.get("minimized")]
            target = foreground[0]["hwnd"] if len(foreground) == 1 else window["hwnd"]
            try:
                result=self.observe(target,screenshot=screenshot)
                if not result['window']['enabled']: raise GuardError('owner disabled while dialog is being created')
                return result,available
            except (ValueError,RuntimeError,OSError) as exc:
                error=exc
                if attempt<10: time.sleep(0.1)
        raise error
