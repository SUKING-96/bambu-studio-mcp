"""Windows-only child of studio_lab. Fixed C1 tests, no general input interface."""
from __future__ import annotations

import ctypes as ct
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bambu_mcp.native import check_version, local_environment
from bambu_mcp.studio_lab import FIXTURE_SHA, SCENARIOS
from bambu_mcp.menus import menu_snapshot


def require(condition, message):
    if not condition:
        raise ValueError(message)


def one(values, purpose):
    found = list(values)
    require(len(found) == 1, f"{purpose}: expected one match, got {len(found)}")
    return found[0]


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def config(folder, version, scenario=None):
    folder.mkdir()
    app = {"version": version, "language": "zh_CN", "region": "China", "single_instance": False,
           "sync_system_preset": False, "sync_user_preset": False, "enable_beta_version_update": False,
           "installed_networking": "0", "update_network_plugin": False, "show_home_page": False,
           "show_hints": False, "show_drop_project_dialog": False, "user_mode": "advanced",
           "backup_switch": False, **{"associate_" + s: False for s in ("stl", "3mf", "step", "gcode")}}
    data = {"app": app, "models": [{"vendor": "BBL", "model": "Bambu Lab A1", "nozzle_diameter": "0.4"}],
            "filaments": ["Bambu PLA Basic @BBL A1"],
            "presets": {"machine": "Bambu Lab A1 0.4 nozzle", "filaments": ["Bambu PLA Basic @BBL A1"]}}
    if scenario == "variable_height":
        # Match the tested viewport's system preset catalog, all local to C1.
        data["models"] = [dict(vendor=v,model=m,nozzle_diameter="0.4") for v,m in (
            ("BBL","Bambu Lab A1"),("BBL","Bambu Lab P2S"),("BBL","Bambu Lab H2D"),
            ("BBL","Bambu Lab H2C"),("Voron","Voron 2.4 250"),("Creality","Creality Ender-3 V2"),("BBL","Bambu Lab A2L"))]
        data["filaments"] = ["Bambu PLA Basic @BBL "+m for m in ("A1","A2L","P2S","H2D","H2C")] + ["Generic PLA"]
        data["presets"]["process"] = "0.20mm Standard @BBL A1"
    with (folder / "BambuStudio.conf").open("x", encoding="utf8") as f:
        json.dump(data, f)
        f.write("\n")


def desktop_name(d):
    return ws.GetUserObjectInformation(d, wc.UOI_NAME)


def input_name():
    entry = ws.OpenInputDesktop(0, False, wc.DESKTOP_READOBJECTS)
    try:
        return desktop_name(entry)
    finally:
        entry.CloseDesktop()


class Experiment:
    def __init__(self, root, exe, scenario):
        self.root = root
        self.exe, self.version = check_version(exe)
        self.scenario = scenario
        self.project = self.root / "C1.3mf"
        self.profile = self.root / "profile"
        self.label = "BambuLabQA_" + uuid.uuid4().hex
        self.pid = None
        self.owner = None
        self.process = None
        self.job = None
        self.main = None
        self.actions = 0
        self.notes = {}
        self.started = time.monotonic()
        require(scenario in SCENARIOS, "scenario not allowed")
        require(self.root.parent.name == "studio-labs" and self.root.is_dir() and
                not any(p.is_symlink() or p.is_junction() for p in (self.root, *self.root.parents)),
                "expected an isolated lab folder")
        require(not self.project.is_symlink() and digest(self.project) == FIXTURE_SHA, "wrong lab fixture")

    def log(self, event, **fields):
        with (self.root / "events.jsonl").open("a", encoding="utf8") as f:
            f.write(json.dumps({"event": event, "time": time.time(), "pid": self.pid,
                                **fields}, ensure_ascii=False) + "\n")

    def desk_check(self):
        require(self.label == desktop_name(self.desktop)
                == desktop_name(ws.GetThreadDesktop(wa.GetCurrentThreadId()))
                and self.label != input_name(), "non-input desktop identity lost")

    def launch(self):
        rights = (wc.DESKTOP_CREATEWINDOW | wc.DESKTOP_CREATEMENU | wc.DESKTOP_ENUMERATE
                  | wc.DESKTOP_READOBJECTS | wc.DESKTOP_WRITEOBJECTS)
        self.desktop = ws.CreateDesktop(self.label, 0, rights, None)
        self.desktop.SetThreadDesktop()
        self.desk_check()
        ct.windll.user32.SetThreadDpiAwarenessContext(ct.c_void_p(-4))
        config(self.profile, self.version, self.scenario)
        si = wp.STARTUPINFO()
        si.lpDesktop = "WinSta0\\" + self.label
        self.argv = [str(self.exe), "--datadir", str(self.profile), str(self.project)]
        env = local_environment(self.root)
        self.job = wj.CreateJobObject(None, "")
        attr = wj.QueryInformationJobObject(self.job, wj.JobObjectExtendedLimitInformation)
        attr["BasicLimitInformation"]["LimitFlags"] |= wj.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        wj.SetInformationJobObject(self.job, wj.JobObjectExtendedLimitInformation, attr)
        flags = wc.CREATE_SUSPENDED | wc.CREATE_NEW_PROCESS_GROUP | wc.CREATE_UNICODE_ENVIRONMENT
        self.process, thread, self.pid, _ = wp.CreateProcess(
            str(self.exe), subprocess.list2cmdline(self.argv), None, None, False, flags, env, str(self.root), si)
        try:
            try:
                wj.AssignProcessToJobObject(self.job, self.process)
                require(wj.IsProcessInJob(self.process, self.job), "no lab job membership")
            except Exception:
                # Only this newly created, still-suspended process can be affected.
                wa.TerminateProcess(self.process, 1)
                raise
            self.owner = psutil.Process(self.pid)
            self.creation = self.owner.create_time()
            require(Path(self.owner.exe()) == self.exe, "different executable")
            self.desk_check()
            require(wp.ResumeThread(thread) == 1, "unexpected child thread state")
        finally:
            thread.Close()
        self.log("private_launch", created=self.creation, desktop=self.label, input=input_name(),
                 version=self.version, executable_sha256=digest(self.exe))
        self.wait(self.ready, "C1 project load", 145)
        self.guard(self.main)
        wg.MoveWindow(self.main, 125, 45, 2200, 1940, True)
        time.sleep(.7)
        self.wait(self.ready, "C1 project stable", 8)
        self.guard(self.main)
        require(ct.windll.user32.GetDpiForWindow(ct.c_void_p(self.main)) == 144, "requires verified 150% DPI")
        self.log("fixture_ready", title=wg.GetWindowText(self.main), canvas=list(wg.GetClientRect(self.canvas)))

    def active(self):
        return self.process is not None and we.WaitForSingleObject(self.process, 0) == wc.WAIT_TIMEOUT

    def handles(self):
        self.desk_check()
        try:
            # pywin32 returns PyHANDLE objects here and ints from EnumChildWindows.
            return [int(window) for window in self.desktop.EnumDesktopWindows()]
        except (OSError, pywintypes.error) as exc:
            if self.main is None and exc.winerror in (0, 6):
                return []
            raise

    def windows(self):
        result = []
        for h in self.handles():
            if (wg.IsWindow(h) and wg.IsWindowVisible(h) and wp.GetWindowThreadProcessId(h)[1] == self.pid
                    and wg.GetClassName(h) not in ("SysShadow", "tooltips_class32")):
                result.append(h)
        return result

    def guard(self, h):
        require(self.active() and self.owner.is_running() and self.owner.create_time() == self.creation,
                "private process identity lost")
        require(wg.IsWindow(h) and wp.GetWindowThreadProcessId(h)[1] == self.pid
                and wg.GetAncestor(h, 2) in self.handles(), "target does not belong to the isolated process")
        require(wg.IsWindowVisible(h) and wg.IsWindowEnabled(h), "hidden or disabled lab target")
        require(wj.IsProcessInJob(self.process, self.job), "worker changed process group")
        if self.main is not None:
            require(wg.GetWindowText(self.main) in ("C1 - BambuStudio", "* C1 - BambuStudio"),
                    "unexpected saved project title")

    def wait(self, test, stage, seconds=10):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            require(self.active(), "private Studio exited during " + stage)
            result = test()
            if result:
                return result
            time.sleep(.14)
        raise TimeoutError("timeout during " + stage)

    def nodes(self, root):
        result = []
        l, t, _, _ = wg.GetWindowRect(root)
        def child(c, _):
            if wg.IsWindowVisible(c) and wp.GetWindowThreadProcessId(c)[1] == self.pid:
                x, y, a, b = wg.GetWindowRect(c)
                if a > x and b > y:
                    result.append((c, wg.GetClassName(c), wg.GetWindowText(c)[:135],
                                   x - l, y - t, a - x, b - y, bool(wg.IsWindowEnabled(c)), wg.GetParent(c)))
            return True
        wg.EnumChildWindows(root, child, None)
        return result

    def ready(self):
        windows = self.windows()
        if len(windows) != 1:
            return False
        h = windows[0]
        if wg.GetWindowText(h) != "C1 - BambuStudio" or not wg.IsWindowEnabled(h):
            return False
        nodes = self.nodes(h)
        titles = {row[2] for row in nodes}
        if not {"Bambu Lab A1", "0.4", "标准", "纹理PEI打印板", " PLA Basic", "质量", "支撑", "层高"} <= titles:
            return False
        panes = [row[0] for row in nodes if row[1:3] == ("wxGLCanvas", "GLCanvas") and row[7]]
        if len(panes) != 1:
            return False
        require(self.owner.cmdline()[1:] == self.argv[1:], "Studio lost isolated command line")
        self.main, self.canvas = h, panes[0]
        return True

    def clean(self):
        self.guard(self.main)
        require(self.windows() == [self.main], "unexpected modal or popup")
        require(self.owner.cmdline()[1:] == self.argv[1:], "project or profile changed")

    def post(self, c, msg, w=0, lp=0):
        self.guard(c)
        require(self.actions < 220, "native message budget exhausted")
        self.actions += 1
        wg.PostMessage(c, msg, w, lp)

    def click(self, c, xy=None, *, right=False, hover=False):
        self.guard(c)
        w, h = wg.GetClientRect(c)[2:]
        x, y = xy or (w // 2, h // 2)
        require(0 <= x < w and 0 <= y < h, "outside the given control")
        pos = wa.MAKELONG(x, y)
        self.post(c, wc.WM_MOUSEMOVE, 0, pos)
        if hover:
            time.sleep(.45)
        down, up, mask = ((wc.WM_RBUTTONDOWN, wc.WM_RBUTTONUP, wc.MK_RBUTTON)
                          if right else (wc.WM_LBUTTONDOWN, wc.WM_LBUTTONUP, wc.MK_LBUTTON))
        self.post(c, down, mask, pos)
        self.post(c, up, 0, pos)

    def key(self, target, code):
        require(code in (wc.VK_ESCAPE, wc.VK_DOWN, wc.VK_RETURN, ord("L"), ord("P"), ord("H"), ord("N"), ord("2")),
                "unexpected lab key")
        require(target == self.canvas or wg.GetClassName(target) == "#32768", "unexpected key target")
        lp = (wa.MapVirtualKey(code, 0) << 16) | 1
        self.post(target, wc.WM_KEYDOWN, code, lp)
        self.post(target, wc.WM_KEYUP, code, lp | 0xC0000000)
        time.sleep(.14)

    def select_object(self):
        self.clean()
        require(wg.GetClassName(self.canvas) == "wxGLCanvas", "wrong canvas")
        require(wg.GetClientRect(self.canvas)[2:] == (1542, 1827), "unsupported private canvas size")
        self.click(self.canvas, hover=True)
        time.sleep(.7)
        self.clean()
        toggle = one((n for n in self.nodes(self.main) if n[1] == "Button"
                      and n[3:7] == (121, 636, 94, 29)), "global/object selector")
        self.click(toggle[0], (70, 14))
        def object_scope():
            nodes = self.nodes(self.main)
            return any(n[1] == "wxWindow" and n[2] == "常用" for n in nodes) and any(
                n[1] == "wxDataView" and n[3:5] == (12, 737) for n in nodes)
        self.wait(object_scope, "selected object settings")
        self.clean()
        self.log("selection", panel="常用", canvas=self.canvas)

    def support(self):
        def support_rows():
            nodes = self.nodes(self.main)
            boxes = [nodes[i+1] for i, row in enumerate(nodes[:-1])
                     if row[1:3] == ("wxWindowNR", "支撑") and nodes[i+1][8] == row[8]
                     and nodes[i+1][2] == "" and nodes[i+1][5] > 300]
            if len(boxes) != 1:
                return None
            box = boxes[0]
            return sorted((q for q in nodes if q[8] == box[0] and q[3] - box[3] >= 230
                           and q[1] in ("Button", "wxWindow", "Edit", "wxWindowNR", "ComboBox")
                           and q[5] >= 20 and q[6] >= 20), key=lambda q: (q[4], q[3]))
        self.clean()
        tab = one((n for n in self.nodes(self.main) if n[1:3] == ("wxWindow", "支撑")
                   and n[3] < 455 and n[4] > 500 and n[5] < 95), "support tab")
        self.click(tab[0])
        self.wait(support_rows, "support parameters")
        time.sleep(.4)
        for step, (count, enabled) in enumerate(((6, False), (7, True), (6, False), (7, True))):
            self.clean()
            rows = support_rows()
            self.log("support_observed", structure=[(r[1],r[2],r[7]) for r in rows] if rows else [])
            require(rows and len(rows) == count and rows[0][1] == "Button" and rows[0][5:7] == (27, 27),
                    "unexpected support group layout")
            require(rows[1][7] == enabled, "support type state did not follow checkbox")
            self.log("support", row_count=len(rows), type_enabled=rows[1][7],
                     controls=[(row[1], row[2], row[7]) for row in rows])
            if step < 3:
                self.click(rows[0][0])
                self.wait(lambda: (live := support_rows()) and len(live) == 13 - count, "support change")
                time.sleep(.5)
        self.notes["support_type_enabled"] = [False, True, False, True]

    def brush(self, letter):
        self.clean()
        self.key(self.canvas, ord(letter))
        time.sleep(1.2 if letter == "N" else .65)
        if letter == "N":
            self.wait(self.two_materials_ready, "color material context", 15)
            self.clean()
            self.key(self.canvas, ord("2"))
            time.sleep(.85)
        self.clean()
        w, h = wg.GetClientRect(self.canvas)[2:]
        x, y = w // 2, h // 2
        p = wa.MAKELONG(x, y)
        self.post(self.canvas, wc.WM_MOUSEMOVE, 0, p)
        time.sleep(.35)
        self.post(self.canvas, wc.WM_LBUTTONDOWN, wc.MK_LBUTTON, p)
        time.sleep(.12)
        for step in range(1, 7):
            p = wa.MAKELONG(x + round(9 * step / 6), y + round(10 * step / 6))
            self.post(self.canvas, wc.WM_MOUSEMOVE, wc.MK_LBUTTON, p)
            time.sleep(.055)
        self.post(self.canvas, wc.WM_LBUTTONUP, 0, p)
        time.sleep(.85)
        self.clean()
        self.key(self.canvas, wc.VK_ESCAPE)
        time.sleep(.55)
        self.clean()
        self.log("brush_attempt", shortcut=letter)

    def two_materials_ready(self):
        rows = self.nodes(self.main)
        materials = sorted(n[3:7] for n in rows if n[1:3]==("wxWindow"," PLA Basic") and n[7])
        return (materials==[(65,555,204,45),(380,555,204,45)]
                and any(n[1:3]==("Button","2") and n[3:7]==(341,562,30,30) for n in rows)
                and any(n[1]=="wxDataView" and n[3:5]==(12,784) for n in rows))

    def paint(self):
        self.select_object()
        # Add before any brush. The slot badge can appear while the material
        # list and selected-object tree are still rebuilding.
        self.clean()
        add = one((q for q in self.nodes(self.main)
                   if q[1] == "Button" and q[3:7] == (551, 507, 24, 32)), "project filament add")
        self.click(add[0])
        self.wait(self.two_materials_ready, "two complete PLA material rows and object tree", 20)
        time.sleep(.9)
        require(self.two_materials_ready(), "unstable two-material context")
        self.log("verified_material_rows", count=2, before_first_brush=True)
        self.clean()
        self.click(self.canvas, hover=True)
        time.sleep(.9)
        for letter in ("L","P","H","N"):
            self.brush(letter)
        self.notes["attempted_shortcuts"] = ["L", "P", "H", "N", "2"]

    def object_snapshot(self, stage):
        import win32ui
        from PIL import Image
        self.guard(self.main)
        l,t,r,b = wg.GetWindowRect(self.main)
        require((r-l,b-t)==(2200,1940), "unexpected private frame size")
        raw = wg.GetWindowDC(self.main)
        src = win32ui.CreateDCFromHandle(raw)
        dest = src.CreateCompatibleDC()
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(src,r-l,b-t)
        old = dest.SelectObject(bmp)
        try:
            require(ct.windll.user32.PrintWindow(ct.c_void_p(self.main), ct.c_void_p(dest.GetSafeHdc()), 2),
                    "private window capture failed")
            frame = Image.frombuffer("RGB", (r-l,b-t), bmp.GetBitmapBits(True), "raw","BGRX",0,1)
            with (self.root/(stage+"-object.png")).open("xb") as file:
                frame.crop((0,625,640,1250)).save(file, "PNG")
        finally:
            dest.SelectObject(old)
            dest.DeleteDC()
            wg.DeleteObject(bmp.GetHandle())
            src.DeleteDC()
            wg.ReleaseDC(self.main,raw)

    def variable_height(self):
        """Pinned C1 only. Independently verify the height profile and emitted layers after exit."""
        # Re-establish the same viewport and let the private GL toolbar finish
        # layout before selecting. An empty object panel indicates a miss.
        self.clean()
        wg.MoveWindow(self.main,125,45,2200,2100,True)
        time.sleep(1.5)
        self.clean()
        wg.MoveWindow(self.main,125,45,2200,1940,True)
        time.sleep(2.5)
        self.wait(self.ready,"stable canvas for layer editing",12)
        self.clean()
        self.select_object()
        time.sleep(2.5)
        for stage, xy in (("height_toolbar", (345, 37)), ("height_curve", (1513, 932))):
            self.clean()
            require(wg.GetClassName(self.canvas) == "wxGLCanvas" and
                    wg.GetClientRect(self.canvas)[2:] == (1542, 1827), "unexpected fixture canvas")
            # Refresh and capture only this private test window. The object
            # list supplies the secondary signal that selection was retained.
            self.object_snapshot(stage)
            time.sleep(.9)
            self.clean()
            pos=wa.MAKELONG(*xy)
            self.post(self.canvas, wc.WM_MOUSEMOVE, 0, pos)
            time.sleep(.38)
            # Validate the complete gesture once. Keep MOVE/DOWN/UP adjacent,
            # as in the observed native toolbar interaction. No global input.
            self.clean()
            self.guard(self.canvas)
            require(self.actions+3<=220 and wg.GetClassName(self.canvas)=="wxGLCanvas"
                    and wg.GetClientRect(self.canvas)[2:]==(1542,1827), "lost isolated canvas")
            self.actions+=3
            wg.PostMessage(self.canvas, wc.WM_MOUSEMOVE, 0, pos)
            wg.PostMessage(self.canvas, wc.WM_LBUTTONDOWN, wc.MK_LBUTTON, pos)
            wg.PostMessage(self.canvas, wc.WM_LBUTTONUP, 0, pos)
            time.sleep(1.9)
            panel = [n[3:7] for n in self.nodes(self.main) if n[2] == "常用"]
            self.log(stage, point=xy, title=wg.GetWindowText(self.main), object_panel=panel,
                     object_trees=[n[3:7] for n in self.nodes(self.main) if n[1]=="wxDataView"])
            self.object_snapshot(stage+"-after")
            require(panel == [(23, 1176, 48, 29)], "lost selected object at " + stage)
        self.clean()

    def dialog(self, title):
        def find():
            wins = self.windows()
            matched = [w for w in wins if wg.GetClassName(w) == "#32770" and wg.GetWindowText(w) == title]
            if len(matched) == 1 and set(wins) == {self.main, matched[0]} and not wg.IsWindowEnabled(self.main):
                return matched[0]
            return None
        dialog = self.wait(find, title, 16)
        self.guard(dialog)
        require(wg.GetWindow(dialog, wc.GW_OWNER) == self.main, "modal owner mismatch")
        self.log("own_dialog", title=title)
        return dialog

    def clone(self):
        self.select_object()
        tree = one((q for q in self.nodes(self.main) if q[1] == "wxDataView"
                    and q[3:5] == (12, 737) and q[6] > 60), "selected object tree")
        self.click(tree[0], (138,43), right=True)
        def menu():
            visible = [w for w in self.windows() if wg.GetClassName(w) == "#32768"]
            return visible[0] if len(visible) == 1 else None
        popup = self.wait(menu, "object popup")
        def hmenu():
            self.guard(popup)
            require(menu() == popup and set(self.windows()) == {popup, self.main}, "popup identity changed")
            return int(wg.SendMessageTimeout(popup, 0x1E1, 0, 0, wc.SMTO_ABORTIFHUNG, 1000)[1])
        time.sleep(.4)
        handle = hmenu()
        caption = "克隆\tCtrl+K"
        def target():
            require(hmenu() == handle, "different menu")
            items = menu_snapshot(wg, handle, self.main)["items"]
            return one((item for item in items if item["text"] == caption and len(item["path_indices"]) == 1
                        and item["enabled"] and not item["submenu_handle"]), "clone entry")
        def focus():
            require(hmenu() == handle, "lost menu")
            states = [ct.windll.user32.GetMenuState(ct.c_void_p(handle), i, wc.MF_BYPOSITION)
                      for i in range(wg.GetMenuItemCount(handle))]
            require(states and -1 not in states, "menu state unavailable")
            return [i for i, flag in enumerate(states) if flag & wc.MF_HILITE]
        row = target()
        for _ in range(6):
            if focus() == row["path_indices"]:
                break
            self.key(popup, wc.VK_DOWN)
        require(target() == row and focus() == row["path_indices"], "clone selection not confirmed")
        self.log("verified_menu", caption=caption, indices=row["path_indices"], item_id=row["item_id"])
        self.key(popup, wc.VK_RETURN)
        dlg = self.dialog("克隆数量：")
        elements = self.nodes(dlg)
        edit = one((n[0] for n in elements if n[1] == "Edit"), "clone count")
        self.guard(edit)
        buf, result = ct.create_unicode_buffer(10), ct.c_size_t()
        require(ct.windll.user32.SendMessageTimeoutW(ct.c_void_p(edit), wc.WM_GETTEXT, len(buf),
                ct.byref(buf), wc.SMTO_ABORTIFHUNG, 1600, ct.byref(result)) and buf.value == "1",
                "clone count is not one")
        ok = one((n[0] for n in elements if n[2] == "确认" and n[1] in ("Button", "wxWindow")), "clone OK")
        self.click(ok)
        self.wait(lambda: self.windows() == [self.main] and wg.IsWindowEnabled(self.main), "clone commit")
        self.notes["menu"] = {"text": caption, "count": 1}

    def save(self):
        self.clean()
        self.wait(lambda: wg.GetWindowText(self.main) == "* C1 - BambuStudio", "modified fixture")
        require(digest(self.project) == FIXTURE_SHA and not self.project.is_symlink(), "fixture path changed")
        self.post(self.main, wc.WM_CLOSE)
        modal = self.dialog("Bambu Studio - 保存")
        nodes = self.nodes(modal)
        require(any(n[1:3] == ("Static", "当前项目包含未保存的修改。是否先保存？") for n in nodes),
                "wrong save prompt")
        yes = one((n[0] for n in nodes if n[1:3] == ("wxWindow", "是")), "save fixture")
        self.click(yes)
        # The verified C1 save can finish well before Studio releases its
        # process on a busy disk. Do not count a file write as normal exit.
        require(we.WaitForSingleObject(self.process, 65000) == 0 and wp.GetExitCodeProcess(self.process) == 0,
                "Studio did not exit normally")
        sha = digest(self.project)
        require(sha != FIXTURE_SHA, "fixture was not saved")
        self.log("native_save_exit", sha256=sha)
        return sha

    def run(self):
        try:
            self.launch()
            {"support": self.support, "clone": self.clone, "paint": self.paint,
             "variable_height": self.variable_height}[self.scenario]()
            time.sleep(1)
            sha = self.save()
            self.desk_check()
            result = {"scenario": self.scenario, "pid": self.pid, "version": self.version,
                      "input_desktop_used": False, "private_desktop": True, "normal_exit": True,
                      "project_sha256": sha, "messages_to_private_windows": self.actions,
                      "worker_seconds": round(time.monotonic() - self.started, 2), **self.notes}
            with (self.root / "worker.json").open("x", encoding="utf8") as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            titles = []
            if self.active():
                try:
                    titles = [wg.GetWindowText(w)[:60] for w in self.windows()]
                except Exception:
                    pass
            self.log("unverified", cause=str(exc)[:260], owned_titles=titles)
            raise
        finally:
            if self.job is not None:
                self.job.Close()
            if self.process is not None:
                we.WaitForSingleObject(self.process, 4000)
                self.process.Close()


if __name__ == "__main__":
    import pywintypes
    import psutil
    import win32api as wa
    import win32con as wc
    import win32event as we
    import win32gui as wg
    import win32job as wj
    import win32process as wp
    import win32service as ws
    require(len(sys.argv) == 4, "worker called without a lab scenario")
    Experiment(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]).run()
