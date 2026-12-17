"""Windows adapter; import is passive and does not connect to an app."""
import ctypes
from ctypes import wintypes
from io import BytesIO
import ntpath
from pathlib import Path
import sys

from .core import NAV_KEYS, POINTER_ACTIONS, GuardError


def native_type(class_name, style):
    if class_name.casefold() == "edit":
        return "Password" if style & 0x20 else "Edit"
    if class_name.casefold() == "combobox":
        return "ComboBox"
    if class_name.casefold() == "static":
        return "Text"
    if class_name.casefold() == "button":
        return {2: "CheckBox", 3: "CheckBox", 5: "CheckBox", 6: "CheckBox",
                4: "RadioButton", 9: "RadioButton", 7: "Group"}.get(style & 15, "Button")
    return "Pane"


def decode_native_text(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("mbcs", errors="replace")


def same_executable(actual, expected):
    return ntpath.normcase(ntpath.normpath(actual)) == ntpath.normcase(ntpath.normpath(expected))


def screen_point(state, x, y):
    image = state.get("image")
    left, top, right, bottom = image.get("screen_rect", state["window"]["rect"]) if image else state["window"]["rect"]
    if not image or (image["width"], image["height"]) != (right - left, bottom - top):
        raise ValueError("image/window pixel mapping differs; observe again without resizing the window")
    if not (type(x) is int and type(y) is int and 0 <= x < image["width"] and 0 <= y < image["height"]):
        raise ValueError("point outside image")
    return left + x, top + y


def clip_rect(rect, ancestors):
    left,top,right,bottom=rect
    for a,b,c,d in ancestors:
        left,top,right,bottom=max(left,a),max(top,b),min(right,c),min(bottom,d)
    return [left,top,right,bottom] if right>left and bottom>top else None


class WindowsDriver:
    """Construct and use on one dedicated thread. Never launches Bambu Studio."""

    def __init__(self, executable):
        if sys.platform != "win32":
            raise RuntimeError("Windows is required")
        self.exe = str(Path(executable).resolve())
        if Path(self.exe).name.casefold() != "bambu-studio.exe" or not Path(self.exe).is_file():
            raise ValueError("executable must be an existing official bambu-studio.exe path")
        # Keep physical screenshot and mouse pixels consistent across mixed-DPI displays.
        # Process-local only; this changes no Windows or Bambu preference.
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        import win32gui
        import win32process
        import psutil
        self.gui, self.process, self.psutil = win32gui, win32process, psutil
        self.version = None
        self._version_key = None
        self._version_identity = None
        self._version_error = None
        self._refresh_version()
        self._controls = {}

    def _executable_identity(self):
        """On-disk file identity, not a hash or loaded-image attestation."""
        info = Path(self.exe).stat()
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

    def _get_version(self):
        import win32api
        version = win32api.GetFileVersionInfo(self.exe, "\\")
        ms, ls = version["FileVersionMS"], version["FileVersionLS"]
        if any(type(value) is not int or not 0 <= value <= 0xffffffff for value in (ms, ls)):
            raise ValueError("invalid PE file version metadata")
        return ".".join(f"{value:02}" for value in (ms >> 16, ms & 65535, ls >> 16, ls & 65535))

    def _refresh_version(self, pid=None, process_started=None):
        """Refresh on process/file changes; never retain an old value on failure.

        This reads the configured executable's PE metadata. It does not prove
        that a running process has loaded those exact file bytes.
        """
        identity = None
        try:
            identity = self._executable_identity()
            key = (pid, process_started, identity)
            if key == getattr(self, "_version_key", None) and self.version is not None:
                return
            version = self._get_version()
            if not isinstance(version, str) or not version:
                raise ValueError("PE file version metadata unavailable")
            if self._executable_identity() != identity:
                raise ValueError("executable changed while reading PE file version")
        except Exception as exc:
            self.version = None
            self._version_key = None
            self._version_identity = identity
            self._version_error = str(exc)[:256]
            return
        self.version = version
        self._version_key = key
        self._version_identity = identity
        self._version_error = None

    def _read_message(self, hwnd, message, wparam=0, lparam=0):
        function = ctypes.windll.user32.SendMessageTimeoutW if ctypes.windll.user32.IsWindowUnicode(wintypes.HWND(hwnd)) else ctypes.windll.user32.SendMessageTimeoutA
        function.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t,
                             wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
        function.restype = ctypes.c_ssize_t
        result = ctypes.c_size_t()
        if not function(hwnd, message, wparam, lparam, 2, 150, ctypes.byref(result)):
            raise RuntimeError("control read timed out; no input sent")
        return result.value

    def _text(self, hwnd):
        length = min(self._read_message(hwnd, 0x000E), 32768)  # WM_GETTEXTLENGTH
        if not length:
            return ""
        unicode = ctypes.windll.user32.IsWindowUnicode(wintypes.HWND(hwnd))
        buf = ctypes.create_unicode_buffer(length + 1) if unicode else ctypes.create_string_buffer(length + 1)
        self._read_message(hwnd, 0x000D, length + 1, ctypes.addressof(buf))  # WM_GETTEXT
        return buf.value if unicode else decode_native_text(buf.value)

    def _thread_context(self, hwnd):
        class GUIThreadInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                        ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                        ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
                        ("rcCaret", wintypes.RECT)]
        info = GUIThreadInfo()
        info.cbSize = ctypes.sizeof(info)
        thread_id, _ = self.process.GetWindowThreadProcessId(hwnd)
        if not ctypes.windll.user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)):
            return {'focus':0,'menu_owner':0,'menu_active':False}
        return {'focus':int(info.hwndFocus or 0),'menu_owner':int(info.hwndMenuOwner or 0),
                'menu_active':bool(info.flags & 0x1c)}

    def _window_lineage(self, hwnd, pid):
        """Snapshot the real parent chain, without treating owners as parents."""
        root = self.gui.GetAncestor(hwnd, 2)  # GA_ROOT, not GA_ROOTOWNER
        if type(root) is not int or not root:
            raise GuardError("native window root is unavailable")
        lineage, seen = [], set()
        current = hwnd
        while current:
            if current in seen or len(seen) >= 64 or not self.gui.IsWindow(current):
                raise GuardError("invalid native ancestor chain")
            seen.add(current)
            if self.process.GetWindowThreadProcessId(current)[1] != pid:
                raise GuardError("native ancestor belongs to a different process")
            if not self.gui.IsWindowVisible(current):
                raise GuardError("native ancestor is not visible")
            a, b, c, d = self.gui.GetClientRect(current)
            x, y = self.gui.ClientToScreen(current, (a, b))
            lineage.append({"hwnd": current, "pid": pid,
                "rect": list(self.gui.GetWindowRect(current)),
                "client_rect": [x, y, x + c - a, y + d - b],
                "enabled": bool(self.gui.IsWindowEnabled(current)),
                "minimized": bool(self.gui.IsIconic(current))})
            if current == root:
                return lineage
            current = self.gui.GetAncestor(current, 1)  # GA_PARENT excludes owners
        raise GuardError("native ancestor chain does not reach its reported root")

    def _window(self, hwnd):
        if type(hwnd) is not int or not self.gui.IsWindow(hwnd):
            raise GuardError("window no longer exists")
        _, pid = self.process.GetWindowThreadProcessId(hwnd)
        proc = self.psutil.Process(pid)
        actual = proc.exe()
        if not same_executable(actual, self.exe):
            raise GuardError("window does not belong to configured Bambu Studio executable")
        process_started = proc.create_time()
        self._refresh_version(pid, process_started)
        if not self.gui.IsWindowVisible(hwnd):
            raise GuardError("window is not visible")
        lineage = self._window_lineage(hwnd, pid)
        target, root = lineage[0], lineage[-1]
        context=self._thread_context(hwnd)
        class_name=self.gui.GetClassName(hwnd)
        foreground=self.gui.GetForegroundWindow()
        owner=self.gui.GetWindow(hwnd,4)
        menu_root=0
        if class_name=='#32768' and context['menu_active'] and context['menu_owner']:
            candidate=self.gui.GetAncestor(context['menu_owner'],2)
            if candidate==foreground and self.process.GetWindowThreadProcessId(candidate)[1]==pid:
                menu_root=candidate
        return {"hwnd": hwnd, "pid": pid, "process_started": process_started,
                "app_version": self.version,
                "app_version_source": "on_disk_PE_metadata_not_loaded_binary_verification",
                "executable_file_identity": list(self._version_identity) if self._version_identity is not None else None,
                "app_version_error": self._version_error,
                "exe": actual, "title": self.gui.GetWindowText(hwnd), "focus_hwnd": context['focus'],
                "class_name": class_name, "owner_hwnd": owner or menu_root,
                "menu_active":context['menu_active'],"menu_owner_hwnd":menu_root,
                "rect": target["rect"], "client_rect": target["client_rect"],
                "root_hwnd": root["hwnd"], "root_rect": root["rect"],
                "root_client_rect": root["client_rect"], "ancestor_chain": lineage[1:],
                "enabled": all(entry["enabled"] for entry in lineage),
                "foreground": foreground == root["hwnd"] or bool(menu_root),
                "minimized": any(entry["minimized"] for entry in lineage)}

    def windows(self):
        windows = []
        def visit(hwnd, _):
            try:
                windows.append(self._window(hwnd))
            except (GuardError, self.psutil.Error, OSError):
                pass
        self.gui.EnumWindows(visit, None)
        return sorted(windows, key=lambda w: w["hwnd"])

    def read_menu(self, hwnd):
        from .menus import menu_snapshot
        window=self._window(hwnd)
        popup=window.get('class_name')=='#32768'
        if popup:
            handle=self._read_message(hwnd,0x01e1)
        elif window.get('root_hwnd',hwnd) != hwnd:
            handle=0  # GetMenu(child) is undefined and may return a control ID.
        else:
            handle=self.gui.GetMenu(hwnd)
        result=menu_snapshot(self.gui,handle,0 if popup else hwnd)
        if self._window(hwnd)!=window: raise GuardError('window changed during menu read')
        return {'window':window,**result}

    def scan_controls(self, hwnd, query="", offset=0, limit=100):
        """Inventory includes instantiated hidden controls, never action references/values."""
        window = self._window(hwnd)
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 200:
            raise GuardError("inventory offset >= 0; limit 1..200")
        handles = [hwnd]
        self.gui.EnumChildWindows(hwnd, lambda h, _: handles.append(h), None)
        controls, warnings = [], []
        for handle in handles[offset:offset+limit]:
            try:
                _, pid = self.process.GetWindowThreadProcessId(handle)
                if pid != window["pid"]: continue
                class_name = self.gui.GetClassName(handle)
                kind = native_type(class_name, self.gui.GetWindowLong(handle, -16))
                text = "[input value omitted from inventory]" if kind in {"Edit", "Password", "ComboBox"} else self._text(handle)
                if query.casefold() not in (text + " " + class_name).casefold(): continue
                controls.append({"native_hwnd": handle, "parent_hwnd": self.gui.GetParent(handle),
                                 "type": kind, "class_name": class_name, "text": text,
                                 "visible": bool(self.gui.IsWindowVisible(handle)), "enabled": bool(self.gui.IsWindowEnabled(handle))})
            except Exception as exc:
                warnings.append(str(exc))
        return {"window": window, "controls": controls, "total_native_handles": len(handles),
                "offset": offset, "next_offset": offset+limit if offset+limit < len(handles) else None,
                "inventory_only": True, "warnings": list(dict.fromkeys(warnings)),
                "meaning": "Hidden instantiated controls are discovery evidence; values/active conditions are not inferred. These handles cannot replace actionable observation element_ids."}

    def observe(self, hwnd, screenshot=False):
        window = self._window(hwnd)
        if window["minimized"]:
            raise GuardError("window is minimized; this driver does not restore it automatically")
        elements, warnings, image = [], [], None
        menus=[]
        client_rects={}
        ancestor_clients=[entry['client_rect'] for entry in window.get('ancestor_chain',[])]
        self._controls = {}
        handles = [hwnd]
        self.gui.EnumChildWindows(hwnd, lambda h, _: handles.append(h) if self.gui.IsWindowVisible(h) else None, None)
        truncated = len(handles) > 1200
        for handle in handles[:1200]:
            if not self.gui.IsWindowVisible(handle):
                continue
            try:
                _, pid = self.process.GetWindowThreadProcessId(handle)
                if pid != window["pid"]:
                    continue
                class_name = self.gui.GetClassName(handle)
                kind = native_type(class_name, self.gui.GetWindowLong(handle, -16))
                # Top-level captions were already read with GetWindowText. Sending
                # WM_GETTEXT again can time out on a busy shell dialog and shift IDs.
                name = ("[password redacted]" if kind == "Password" else
                        window.get("title", "") if handle == hwnd else self._text(handle))
                value = name if kind in {"Edit", "ComboBox"} else None
                if kind == "CheckBox":
                    toggle = self._read_message(handle, 0x00F0)  # BM_GETCHECK, read only
                    value = bool(toggle) if toggle in (0, 1) else "indeterminate"
                identity = ["win32", handle]
                entry = {"id": str(len(elements)), "identity": identity, "name": name,
                         "type": kind, "native_hwnd": handle, "class_name": class_name,
                         "parent_hwnd": self.gui.GetParent(handle),
                         "rect": list(self.gui.GetWindowRect(handle)),
                         "enabled": bool(self.gui.IsWindowEnabled(handle)), "visible": True,
                         "focused": handle == window["focus_hwnd"], "value": value}
                clipping=self._clip_control(handle,hwnd,entry["rect"],client_rects)
                if clipping: clipping=clip_rect(clipping,ancestor_clients)
                center=((entry['rect'][0]+entry['rect'][2])//2,(entry['rect'][1]+entry['rect'][3])//2)
                entry.update(clip_rect=clipping,in_viewport=clipping is not None,
                    center_in_viewport=clipping is not None and clipping[0]<=center[0]<clipping[2] and clipping[1]<=center[1]<clipping[3],
                    multiline=kind=='Edit' and bool(self.gui.GetWindowLong(handle,-16)&4),
                    value_truncated=kind in {'Edit','ComboBox'} and len(name)>=32768)
                elements.append(entry)
                self._controls[tuple(identity)] = handle
                if len(elements) >= 400:
                    truncated = True
                    break
            except Exception as exc:
                warnings.append("Native control read incomplete: " + str(exc))
                truncated = True
        warnings.append("Win32 control view: custom-drawn controls require visual inspection; this is not an exhaustive parameter map")
        try:
            menus=self.read_menu(hwnd)['items']
            if window.get('class_name')=='#32768':
                for item in menus:
                    rect=item['rect']
                    if len(item['path_indices'])!=1 or not rect: continue
                    clipping=self._clip_control(hwnd,hwnd,rect,client_rects)
                    if clipping: clipping=clip_rect(clipping,ancestor_clients)
                    if not clipping: continue
                    identity=['menu',item['menu_handle'],item['path_indices'][0]]
                    center=((rect[0]+rect[2])//2,(rect[1]+rect[3])//2)
                    elements.append({'id':str(len(elements)),'identity':identity,'name':item['text'],
                        'type':'MenuItem','native_hwnd':hwnd,'parent_hwnd':hwnd,'rect':rect,
                        'clip_rect':clipping,'in_viewport':True,
                        'center_in_viewport':clipping[0]<=center[0]<clipping[2] and clipping[1]<=center[1]<clipping[3],
                        'visible':True,'enabled':item['enabled'],'focused':False,'value':None})
                    self._controls[tuple(identity)]=hwnd
        except (ValueError,RuntimeError,OSError) as exc:
            warnings.append('Native menu read incomplete: '+str(exc))
        if screenshot:
            try:
                from PIL import ImageGrab, ImageStat
                # window=HWND requests this window only; there is no full-desktop fallback.
                shot = ImageGrab.grab(window=hwnd)
                extrema = ImageStat.Stat(shot).extrema
                if all(hi - lo < 2 for lo, hi in extrema):
                    raise RuntimeError("capture is blank/uniform; custom GPU content may be unavailable")
                stream = BytesIO()
                shot.save(stream, format="PNG")
                client = self.gui.GetClientRect(hwnd)
                origin = self.gui.ClientToScreen(hwnd, (0, 0))
                image = {"png": stream.getvalue(), "width": shot.width, "height": shot.height,
                         "screen_rect": [origin[0], origin[1], origin[0] + client[2], origin[1] + client[3]],
                         "method": "Pillow ImageGrab(window=HWND), client DC",
                         "caution": "GPU viewport completeness requires visual inspection"}
            except Exception as exc:
                warnings.append("Window capture unavailable: " + str(exc))
        if truncated:
            warnings.append("Control tree is incomplete; missing controls must not be guessed")
        # Catch a window switch/move or handle reuse during the observation.
        if self._window(hwnd) != window:
            raise GuardError("window changed during observation; observe again")
        return {"window": window, "elements": elements, "image": image,"menus":menus,
                "backend": "win32", "truncated": truncated, "warnings": list(dict.fromkeys(warnings))}

    def _clip_control(self, handle, root, rect, cache):
        ancestors=[]
        current=root if handle==root else self.gui.GetParent(handle)
        seen=set()
        while current:
            if current in seen or len(seen)>64: raise GuardError('invalid native ancestor chain')
            seen.add(current)
            if current not in cache:
                a,b,c,d=self.gui.GetClientRect(current)
                x,y=self.gui.ClientToScreen(current,(a,b))
                cache[current]=[x,y,x+c-a,y+d-b]
            ancestors.append(cache[current])
            if current==root: return clip_rect(rect,ancestors)
            current=self.gui.GetParent(current)
        raise GuardError('native control has no verified target ancestor')

    def _check_point(self, hwnd, point):
        hit = self.gui.WindowFromPoint(point)
        if hit != hwnd and not self.gui.IsChild(hwnd, hit):
            raise GuardError("point is covered by another window; no input sent")

    def _check_control_hit(self, hwnd, control_hwnd, rect):
        left, top, right, bottom = rect
        point = ((left+right)//2, (top+bottom)//2)
        self._check_point(hwnd, point)
        hit = self.gui.WindowFromPoint(point)
        if hit != control_hwnd and not self.gui.IsChild(control_hwnd, hit):
            raise GuardError("native control is covered by a different control; no input sent")

    def perform(self, state, action, element, args):
        window = state["window"]
        hwnd = window["hwnd"]
        if self._window(hwnd) != window:
            raise GuardError("window changed immediately before input")
        # Import automation only when input is explicitly enabled and requested.
        from pywinauto import Desktop, keyboard, mouse
        desktop = Desktop(backend="win32")
        if args.get("_cancelled", lambda: False)():
            raise GuardError("request was cancelled before native input")
        if self._window(hwnd) != window:
            raise GuardError("window changed while native input runtime initialized")
        if action == "activate":
            desktop.window(handle=hwnd).set_focus()
            return
        if not window["foreground"] or not window["enabled"]:
            raise GuardError("target must be foreground and enabled")
        control_hwnd = self._controls.get(tuple(element["identity"])) if element else None
        if element and (control_hwnd is None or not element.get("visible", True)):
            raise GuardError("element is no longer available/visible")
        if element and (not element.get('in_viewport',True) or not element.get('center_in_viewport',True)):
            raise GuardError('control center is outside ancestor viewport')
        if control_hwnd and control_hwnd != hwnd and not self.gui.IsChild(hwnd, control_hwnd):
            raise GuardError("control is no longer inside target window")
        control = desktop.window(handle=control_hwnd).wrapper_object() if control_hwnd else None
        if args.get("_cancelled", lambda: False)() or self._window(hwnd) != window:
            raise GuardError("request cancelled or window changed while resolving native control")
        if action in {"set_text", "set_multiline", "type_text", "select", "set_toggle"}:
            self._check_control_hit(hwnd, control_hwnd, element["rect"])
        if action in POINTER_ACTIONS:
            if element:
                l, t, r, b = element["rect"]
                point = ((l + r) // 2, (t + b) // 2)
                wl, wt, wr, wb = window["rect"]
                if not (wl <= point[0] < wr and wt <= point[1] < wb and r > l and b > t):
                    raise GuardError("element center is outside target window")
            else:
                point = screen_point(state, args["x"], args["y"])
            def check(point):
                current = self._window(hwnd)
                if (not current["foreground"] or not current["enabled"] or current.get("minimized")
                        or any(current.get(k) != window.get(k) for k in ["pid", "process_started", "rect", "client_rect",
                            "root_hwnd", "root_rect", "root_client_rect", "ancestor_chain"])):
                    raise GuardError("target changed during pointer input")
                selection = args.get("_menu_selection")
                if selection is not None:
                    # A menu may rebuild without changing its HWND or bounds.
                    # Re-read the same native popup immediately before pointer
                    # input; never dispatch by command ID or reuse old geometry.
                    from .menus import menu_selection_target
                    if (current.get("class_name") != "#32768"
                            or any(current.get(k) != window.get(k) for k in (
                                "app_version", "app_version_source", "app_version_error", "executable_file_identity"))
                            or current.get("menu_active") is not True
                            or current.get("menu_owner_hwnd") != window.get("menu_owner_hwnd")
                            or current.get("owner_hwnd") != window.get("owner_hwnd")
                            or self.read_menu(hwnd)["items"] != selection["menus"]):
                        raise GuardError("native menu changed immediately before input")
                    if menu_selection_target(state, selection["path"])["identity"] != element["identity"]:
                        raise GuardError("native menu selection no longer matches the guarded element")
                self._check_point(hwnd, point)
                if element and action in {"click", "double_click", "right_click"} and element["type"] in {
                        "Button", "CheckBox", "RadioButton", "Edit", "Password", "ComboBox", "ListItem", "TabItem"}:
                    self._check_control_hit(hwnd, control_hwnd, element["rect"])
            end = screen_point(state, args["to_x"], args["to_y"]) if action == "drag" else None
            path=[screen_point(state,*p) for p in args['points']] if action=='stroke' else None
            from .input import pointer_action
            pointer_action(mouse, keyboard, action, point, end=end, button=args.get("button") or "left",
                           modifiers=args.get("modifiers") or [], steps=args.get("steps") or 1,
                           check=check, cancelled=args.get("_cancelled", lambda: False),path=path)
        elif action in {"set_text", "set_multiline"}:
            # Native Edit API only: no clipboard or arbitrary keyboard-text fallback.
            control.set_edit_text(args["value"])
        elif action == "type_text":
            def check_text():
                current = self._window(hwnd)
                if not current["foreground"] or current["focus_hwnd"] != control_hwnd:
                    raise GuardError("native Edit lost keyboard focus")
            check_text()
            if args.get("replace", True):
                # Native Edit selection avoids assuming separate send_keys calls
                # preserve Ctrl, which inserted a literal 'a' in native acceptance.
                control.select()
                if not args["value"]:
                    check_text()
                    keyboard.send_keys("{BACKSPACE}", turn_off_numlock=False)
            from .input import inject_unicode
            inject_unicode(args["value"], check=check_text, cancelled=args.get("_cancelled", lambda: False))
        elif action == "select":
            if element["type"] == "ComboBox":
                control.select(args["value"])
            else:
                if args["value"] != element["name"]:
                    raise GuardError("selection value must match observed item name")
                control.click()
        elif action == "set_toggle":
            current = control.get_check_state()
            if current not in (0, 1):
                raise GuardError("indeterminate checkbox; no automatic toggle")
            if bool(current) != args["checked"]:
                control.click()
        elif action in {"key", "command"}:
            focus = window["focus_hwnd"]
            focus_root=window.get('menu_owner_hwnd') or hwnd
            if not focus or (focus != focus_root and not self.gui.IsChild(focus_root, focus)):
                raise GuardError("keyboard focus is outside target window")
            if action == "command":
                from .commands import native_keys
                keys = native_keys(window.get("app_version"), args["command"])
            else:
                keys = NAV_KEYS[args["key"]]
            keyboard.send_keys(keys, pause=0.02, turn_off_numlock=False)
        else:
            raise GuardError("unsupported action")
