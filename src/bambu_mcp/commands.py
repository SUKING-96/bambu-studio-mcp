"""Named shortcuts verified against pinned Studio source revisions.

Only initiates an operation. A dialog/slice/export must be checked afterwards.
"""
from copy import deepcopy

COMMIT = "f977235e6d736c4c0b650520ac5a5b72cbfe9244"
SOURCE = f"https://github.com/bambulab/BambuStudio/blob/{COMMIT}/src/slic3r/GUI/MainFrame.cpp"


def entry(label, keys, shortcut, line):
    return {"label": label, "keys": keys, "shortcut": shortcut,
            "source": SOURCE + f"#L{line}", "version": "02.08.04.57",
            "acceptance": "source_verified_native_input_unverified"}


COMMANDS = {
    "new_project": entry("新建工程（可能出现未保存提示）", "^n", "Ctrl+N", 2995),
    "open_project_dialog": entry("打开工程对话框", "^o", "Ctrl+O", 3001),
    "save_project_as_dialog": entry("工程另存为对话框", "^+s", "Ctrl+Shift+S", 3043),
    "import_model_dialog": entry("导入模型对话框", "^i", "Ctrl+I", 3072),
    "export_sliced_plate_dialog": entry("导出当前盘切片文件对话框", "^g", "Ctrl+G", 3096),
    "undo": entry("撤销（先确认当前作用域）", "^z", "Ctrl+Z", 3181),
    "redo": entry("重做", "^y", "Ctrl+Y", 3185),
    "select_all": entry("全选模型", "^a", "Ctrl+A", 3318),
    "clone_selection": entry("复制模型实例", "^k", "Ctrl+K", 3302),
    "show_overhang": entry("显示悬垂", "^l", "Ctrl+L", 3442),
    "show_wireframe": entry("显示线框", "^+{ENTER}", "Ctrl+Shift+Enter", 3468),
}
for number, name, label, line in [
    (0, "default", "默认视角", 2940), (1, "top", "顶视角", 2947),
    (2, "bottom", "底视角", 2950), (3, "front", "前视角", 2952),
    (4, "rear", "后视角", 2954), (5, "left", "左视角", 2956),
    (6, "right", "右视角", 2958), (7, "isometric", "等轴视角", 2960),
]:
    COMMANDS["view_" + name] = entry(label, "^" + str(number), "Ctrl+" + str(number), line)

# GLGizmosManager::handle_shortcut compares stored alphabet indices to key-64/key-96.
# These are unmodified letters, despite the source constants being WXK_CONTROL_*.
for name,label,key,source_file,line in [
    ('move','移动工具','m','GLGizmoMove.cpp',132),
    ('rotate','旋转工具','r','GLGizmoRotate.cpp',672),
    ('scale','缩放工具','s','GLGizmoScale.cpp',162),
    ('lay_on_face','选择底面工具','f','GLGizmoFlatten.cpp',31),
    ('cut','切割工具','c','GLGizmoCut.cpp',44),
    ('support_paint','支撑绘画工具','l','GLGizmoFdmSupports.cpp',89),
    ('seam_paint','接缝绘画工具','p','GLGizmoSeam.cpp',30),
    ('color_paint','耗材绘画工具','n','GLGizmoMmuSegmentation.cpp',111),
    ('text','文字工具（可能创建新文字）','t','GLGizmoText.cpp',463),
]:
    COMMANDS['tool_'+name]={**entry(label,key,key.upper(),line),
        'source':f'https://github.com/bambulab/BambuStudio/blob/{COMMIT}/src/slic3r/GUI/Gizmos/{source_file}#L{line}',
        'requires_canvas_focus':True,'requires':'visually confirmed 3D canvas, current selection and tool availability',
        'dispatch_source':f'https://github.com/bambulab/BambuStudio/blob/{COMMIT}/src/slic3r/GUI/Gizmos/GLGizmosManager.cpp#L465'}
for name,label,keys,shortcut,line in [
    ('arrange_all','自动排列全部模型','a','A',4731),
    ('arrange_selected_plates','自动排列所选盘','+a','Shift+A',4735),
    ('orient_all','自动朝向全部模型','r','R',4743),
    ('orient_selected_plates','自动朝向所选盘','+r','Shift+R',4745),
]:
    COMMANDS[name]={**entry(label,keys,shortcut,line),'requires_canvas_focus':True,
        'source':f'https://github.com/bambulab/BambuStudio/blob/{COMMIT}/src/slic3r/GUI/GLCanvas3D.cpp#L{line}',
        'requires':'3D canvas focus; active gizmos may consume letters, verify resulting operation'}


# A second explicit source audit; these are not a wildcard version fallback.
COMMIT_29 = "7aff212e8ab491fb29065973e65de5e5fe0918b8"
_SOURCE_HASHES_29 = {
    "MainFrame.cpp": "5d347d8d41fc60709aca682220c0c0e56495d239aa328ca54c7c629b5bbb278a",
    "GLCanvas3D.cpp": "a48227c6cde3e6297832007ca2afc8b66a2a6988d4310039c41941d215b9f362",
    "Gizmos/GLGizmoMove.cpp": "d838d37037f8faa9ebb644542389e766a4a0a792e1748fa088b6d0a5a789b250",
    "Gizmos/GLGizmoRotate.cpp": "7d67af1b9afac1f1ac0e060139d12a99c171f8551b5707c509145da29149f6df",
    "Gizmos/GLGizmoScale.cpp": "779aea0b4afd569e18deb5725078bde3f10ef41aba9646c7809cbeb5f2c3240f",
    "Gizmos/GLGizmoFlatten.cpp": "d5d7669c02b6e5f31c7d11e0b36ab447d1bfcaaf2e35c9415e1537a0ca99327f",
    "Gizmos/GLGizmoCut.cpp": "ba1913bc665071d418fe76bcbd349fb57c94b3c7518485c6866420926cdc7dc6",
    "Gizmos/GLGizmoFdmSupports.cpp": "3cfebbc439c4be380ce0f004ca8b29c43fbca4b4d5d7feeb381db0c6b29bd4d1",
    "Gizmos/GLGizmoFuzzySkin.cpp": "9bece4a6270bb5355a943f5d6d4fcf82ce9ac9b64e3a4f3aa783e3aa17c69bc2",
    "Gizmos/GLGizmoSeam.cpp": "d3c34d3b092f0f501ca216609d206e8585c9d57f35a74993436b7f3bd8070188",
    "Gizmos/GLGizmoMmuSegmentation.cpp": "6844802e23fedb5b455eb2e8ed1d5e23cb717383f0d377cedb5f6f45b9144572",
    "Gizmos/GLGizmoText.cpp": "db46c129d08ea062547496dcc15741a9d998f976a61db645f876ed60b5ea2f06",
    "Gizmos/GLGizmosManager.cpp": "7eb18a608687162dc66b1fab76828ede06804a6700751915f9bb71d3aff48759",
}


def _entry_29(name, source_file, line, canvas=False, definition=None):
    path = "src/slic3r/GUI/" + source_file
    result = {**(definition if definition is not None else COMMANDS[name]), "version": "02.09.02.65",
              "source": f"https://github.com/bambulab/BambuStudio/blob/{COMMIT_29}/{path}#L{line}",
              "source_file": path, "source_line": line,
              "source_sha256": _SOURCE_HASHES_29[source_file], "source_commit": COMMIT_29}
    if canvas:
        result["requires_canvas_focus"] = True
    if name.startswith("tool_"):
        dispatch = "Gizmos/GLGizmosManager.cpp"
        result.update(dispatch_source=f"https://github.com/bambulab/BambuStudio/blob/{COMMIT_29}/src/slic3r/GUI/{dispatch}#L467",
                      dispatch_source_line=467, dispatch_source_sha256=_SOURCE_HASHES_29[dispatch])
    return result


_COMMANDS_29 = {name: _entry_29(name, "MainFrame.cpp", line) for name, line in [
    ("new_project", 3186), ("open_project_dialog", 3192),
    ("save_project_as_dialog", 3234), ("import_model_dialog", 3263),
    ("export_sliced_plate_dialog", 3300), ("undo", 3423), ("redo", 3435),
    ("clone_selection", 3506), ("select_all", 3522), ("show_overhang", 3661),
    ("view_default", 3131), ("view_top", 3138), ("view_bottom", 3141),
    ("view_front", 3143), ("view_rear", 3145), ("view_left", 3147),
    ("view_right", 3149), ("view_isometric", 3151),
]}
for _name, _file, _line in [
    ("tool_move", "Gizmos/GLGizmoMove.cpp", 133),
    ("tool_rotate", "Gizmos/GLGizmoRotate.cpp", 672),
    ("tool_scale", "Gizmos/GLGizmoScale.cpp", 162),
    ("tool_lay_on_face", "Gizmos/GLGizmoFlatten.cpp", 32),
    ("tool_cut", "Gizmos/GLGizmoCut.cpp", 44),
    ("tool_support_paint", "Gizmos/GLGizmoFdmSupports.cpp", 88),
    ("tool_seam_paint", "Gizmos/GLGizmoSeam.cpp", 30),
    ("tool_color_paint", "Gizmos/GLGizmoMmuSegmentation.cpp", 98),
    ("tool_text", "Gizmos/GLGizmoText.cpp", 474),
    ("arrange_all", "GLCanvas3D.cpp", 5017),
    ("arrange_selected_plates", "GLCanvas3D.cpp", 5013),
    ("orient_all", "GLCanvas3D.cpp", 5026),
    ("orient_selected_plates", "GLCanvas3D.cpp", 5024),
    # MainFrame's wireframe menu is commented out. The real keyboard handler
    # remains in GLCanvas3D, so this version requires explicit canvas focus.
    ("show_wireframe", "GLCanvas3D.cpp", 5228),
]:
    _COMMANDS_29[_name] = _entry_29(_name, _file, _line, canvas=True)


_COMMANDS_29["tool_fuzzy_skin"] = _entry_29(
    "tool_fuzzy_skin", "Gizmos/GLGizmoFuzzySkin.cpp", 74, canvas=True,
    definition={"label": "绒毛表面绘画工具", "keys": "h", "shortcut": "H",
                "requires": "visually confirmed 3D canvas, current selection and tool availability",
                "acceptance": "source_verified_native_input_unverified",
                "private_fixture": "C1 native stroke and saved 3MF verified separately from foreground dispatch"})

SUPPORTED_COMMAND_VERSIONS = ("02.08.04.57", "02.09.02.65")


def native_keys(version, command):
    """Keep the adapter allowlist independent of versioned source metadata."""
    if type(command) is not str or version not in SUPPORTED_COMMAND_VERSIONS:
        raise ValueError("unknown Bambu command or version")
    if command == "tool_fuzzy_skin" and version == "02.09.02.65":
        return "h"
    if command not in COMMANDS:
        raise ValueError("unknown Bambu command")
    return COMMANDS[command]["keys"]


def commands_for_version(version):
    """Return an isolated exact-version map; unknown releases never fall back."""
    if not isinstance(version, str) or version not in SUPPORTED_COMMAND_VERSIONS:
        raise ValueError("named command map requires an explicitly audited Bambu version")
    return deepcopy(COMMANDS if version == "02.08.04.57" else _COMMANDS_29)
