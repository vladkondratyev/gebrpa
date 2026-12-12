"""Элементы окон Windows для визуального выбора: быстрый снимок дерева UI Automation.

Дерево читается одним запросом с кэшем (BuildUpdatedCache), а не по элементу: на больших формах это секунды
против минут. Значения полей не читаются вовсе, только тип, подпись, идентификаторы и границы.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

CONTROL_TYPES = dict(enumerate((
    "Button", "Calendar", "CheckBox", "ComboBox", "Edit", "Hyperlink", "Image", "ListItem", "List", "Menu", "MenuBar",
    "MenuItem", "ProgressBar", "RadioButton", "ScrollBar", "Slider", "Spinner", "StatusBar", "Tab", "TabItem", "Text",
    "ToolBar", "ToolTip", "Tree", "TreeItem", "Custom", "Group", "Thumb", "DataGrid", "DataItem", "Document",
    "SplitButton", "Window", "Pane", "Header", "HeaderItem", "Table", "TitleBar", "Separator", "SemanticZoom",
    "AppBar"), 50000))
P_RECT, P_PID, P_TYPE, P_NAME, P_ID, P_CLASS, P_IS_CONTROL, P_PASSWORD, P_OFFSCREEN = (
    30001, 30002, 30003, 30005, 30011, 30012, 30016, 30019, 30022)
SCOPE_SUBTREE = 7
LIMIT = 20000

# Окна удалённых рабочих столов: внутри только картинка.
REMOTE_APPS = {"wfica32", "cdviewer", "mstsc", "msrdc", "msrdcw", "vmware-view", "horizon-client", "vncviewer",
               "tvnviewer", "teamviewer", "anydesk", "wksprt", "virt-viewer", "remote-viewer"}


def windows() -> List[Dict[str, Any]]:
    """Видимые окна верхнего уровня (и раскрытые меню), верхние — первыми. Окна самого GebRPA пропускаются."""
    import ctypes
    from ctypes import wintypes

    import psutil

    user32, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
    out: List[Dict[str, Any]] = []
    names: Dict[int, str] = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd: int, _: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        cloaked = wintypes.DWORD()
        dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), 4)  # окна других рабочих столов
        r = wintypes.RECT()
        user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if cloaked.value or r.right - r.left < 4 or r.bottom - r.top < 4 or pid.value == os.getpid():
            return True
        # прозрачные для мыши накладки (оверлеи видеокарт, панели записи) не загораживают окна под ними
        if user32.GetWindowLongW(wintypes.HWND(hwnd), -20) & 0x20:  # WS_EX_TRANSPARENT
            return True
        title = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(wintypes.HWND(hwnd), title, 512)
        if pid.value not in names:
            try:
                names[pid.value] = psutil.Process(pid.value).name()
            except Exception:
                names[pid.value] = ""
        exe = names[pid.value]
        out.append({"hwnd": hwnd, "title": title.value, "pid": pid.value,
                    "app": exe[:-4] if exe.lower().endswith(".exe") else exe,
                    "rect": (r.left, r.top, r.right, r.bottom)})
        return True

    user32.EnumWindows(visit, 0)
    return out


def is_remote(window: Dict[str, Any]) -> bool:
    return window.get("app", "").lower() in REMOTE_APPS


def snapshot(hwnd: int) -> List[Dict[str, Any]]:
    """Плоский список элементов окна в порядке обхода — том же, в каком их видит робот."""
    from pywinauto.uia_defines import IUIA

    uia = IUIA().iuia
    req = uia.CreateCacheRequest()
    for prop in (P_RECT, P_TYPE, P_NAME, P_ID, P_CLASS, P_IS_CONTROL, P_PASSWORD, P_OFFSCREEN):
        req.AddProperty(prop)
    req.TreeScope = SCOPE_SUBTREE
    req.TreeFilter = uia.RawViewCondition
    root = uia.ElementFromHandle(hwnd).BuildUpdatedCache(req)
    out: List[Dict[str, Any]] = []

    def walk(el: Any, parents: List[Dict[str, Any]], top: bool) -> None:
        if len(out) >= LIMIT:
            return
        item = _item(el, parents)
        if not top:
            out.append(item)
        chain = [item, *parents] if item["is_control"] else parents
        try:
            kids = el.GetCachedChildren()
            n = kids.Length if kids else 0
        except Exception:  # элемент исчез или детей нет (NULL)
            return
        for i in range(n):
            walk(kids.GetElement(i), chain, False)

    walk(root, [], True)
    return out


def _item(el: Any, parents: List[Dict[str, Any]]) -> Dict[str, Any]:
    def prop(pid: int, default: Any) -> Any:
        try:
            v = el.GetCachedPropertyValue(pid)
            return default if v is None else v
        except Exception:
            return default

    try:
        r = el.CachedBoundingRectangle
        rect: Optional[tuple] = (r.left, r.top, r.right, r.bottom)
    except Exception:
        rect = None
    if rect and (rect[2] - rect[0] < 2 or rect[3] - rect[1] < 2 or prop(P_OFFSCREEN, False)):
        rect = None  # есть в дереве, но на экране не видно — указать на него нельзя
    return {"control_type": CONTROL_TYPES.get(int(prop(P_TYPE, 0) or 0), "Custom"), "name": str(prop(P_NAME, "")),
            "id": str(prop(P_ID, "")), "class": str(prop(P_CLASS, "")), "rect": rect, "parents": parents,
            "is_control": bool(prop(P_IS_CONTROL, True)), "is_password": bool(prop(P_PASSWORD, False))}
