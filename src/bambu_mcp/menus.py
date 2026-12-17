"""Read native HMENU data; no WM_INITMENU, menu opening or command dispatch."""


def _menu_item_rect(value):
    """Accept flat RECTs and pywin32's [success, RECT], failing closed."""
    if not isinstance(value, (tuple, list)):
        return None
    if len(value) == 2:
        success, value = value
        if type(success) is not int or success == 0:
            return None
    if (not isinstance(value, (tuple, list)) or len(value) != 4
            or any(type(coordinate) is not int for coordinate in value)):
        return None
    left, top, right, bottom = value
    if right <= left or bottom <= top:
        return None
    return list(value)


def menu_snapshot(gui, handle, owner, reader=None):
    if reader is None:
        import win32gui_struct
        def reader(menu,index):
            buf,_=win32gui_struct.EmptyMENUITEMINFO()
            gui.GetMenuItemInfo(menu,index,True,buf)
            _,state,ident,sub,_,_,_,text,_=win32gui_struct.UnpackMENUITEMINFO(buf)
            return {'text':text or '', 'state':state,'submenu':sub,'item_id':ident}
    items=[]
    def walk(menu,path,parents,text_path):
        if menu in parents: raise ValueError('native menu cycle')
        if len(path)>8: raise ValueError('menu nesting exceeds 8 levels')
        count=gui.GetMenuItemCount(menu)
        if count<0 or len(items)+count>1000: raise ValueError('native menu exceeds 1000 entries')
        for index in range(count):
            item=reader(menu,index)
            try: rect=_menu_item_rect(gui.GetMenuItemRect(owner if not path else 0,menu,index))
            except OSError: rect=None
            item_path=text_path+[item['text']]
            items.append({'path_indices':path+[index],'path':item_path,'text':item['text'],'item_id':item['item_id'],
                'menu_handle':menu,'submenu_handle':item['submenu'],
                'enabled':not bool(item['state']&3),'checked':bool(item['state']&8),'rect':rect})
            if item['submenu']: walk(item['submenu'],path+[index],parents|{menu},item_path)
    if handle: walk(handle,[],set(),[])
    return {'items':items,'actions_dispatched':0,'evidence':'native_menu_data_not_all_dynamic_or_custom_menus',
            'next_step':'Open or select one visible item with a fresh screenshot; closed menu positions are not actionable references.'}


def menu_selection_target(state, menu_path):
    """Resolve exact raw labels in this observed popup, never open ancestors.

    Paths are relative to the observed HMENU tree. Ampersands and accelerator
    text are retained, so callers use the returned path rather than guessing
    normalized captions. Nested rows are not selectable until their actual
    popup has been opened and freshly observed.
    """
    if (not isinstance(menu_path, list) or not 1 <= len(menu_path) <= 9
            or any(not isinstance(label, str) or not label.strip()
                   or len(label) > 512 for label in menu_path)):
        raise ValueError("menu_path requires 1..9 exact nonempty observed labels, each at most 512 characters")
    window = state["window"]
    version = window.get("app_version")
    if version not in ("02.08.04.57", "02.09.02.65"):
        raise ValueError("menu selection requires verified Bambu version 02.08.04.57 or 02.09.02.65")
    if version == "02.09.02.65":
        identity = window.get("executable_file_identity")
        if (window.get("app_version_source") != "on_disk_PE_metadata_not_loaded_binary_verification"
                or not isinstance(identity, list) or len(identity) != 5
                or any(type(value) is not int for value in identity)
                or window.get("app_version_error") is not None):
            raise ValueError("2.9 menus require fresh executable version metadata")
    owner = window.get("menu_owner_hwnd")
    if (window.get("class_name") != "#32768" or window.get("menu_active") is not True
            or type(owner) is not int or owner <= 0 or window.get("owner_hwnd") != owner):
        raise ValueError("menu selection requires the current verified open native popup and owner")
    if not state.get("image"):
        raise ValueError("menu selection requires a fresh screenshot")
    if state.get("truncated"):
        raise ValueError("incomplete observation cannot qualify menu selection")
    rows = state.get("menus", [])
    matches = [row for row in rows if row.get("path") == menu_path]
    if len(matches) != 1:
        raise ValueError("menu path is missing or ambiguous; use one exact path from a new popup observation")
    row = matches[0]
    indices = row.get("path_indices")
    if (not isinstance(indices, list) or len(indices) != 1
            or type(indices[0]) is not int or indices[0] < 0):
        raise ValueError("nested menu is not exposed in this popup; open its submenu and observe it first")
    if row.get("enabled") is not True:
        raise ValueError("menu item is disabled")
    rect = row.get("rect")
    if not rect or _menu_item_rect(rect) != rect:
        raise ValueError("menu item has no verified visible rectangle")
    handle = row.get("menu_handle")
    if type(handle) is not int or handle <= 0:
        raise ValueError("invalid observed menu identity")
    identity = ["menu", handle, indices[0]]
    elements = [element for element in state["elements"] if element.get("identity") == identity]
    if len(elements) != 1:
        raise ValueError("menu item has no unique current popup element")
    element = elements[0]
    if (element.get("type") != "MenuItem" or element.get("name") != row.get("text")
            or element.get("rect") != rect or element.get("native_hwnd") != window["hwnd"]
            or element.get("parent_hwnd") != window["hwnd"]
            or element.get("enabled") is not True or element.get("visible") is not True
            or element.get("in_viewport") is not True or element.get("center_in_viewport") is not True):
        raise ValueError("menu metadata, identity or visible center does not match the current popup element")
    return element
