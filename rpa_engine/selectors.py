"""Селекторы окон: разбор, сопоставление и автоподбор.

Модуль не зависит от ОС. Элемент окна — объект с методом get(ключ):
  control_type — родной тип (Button, AXButton…), name, id, class, value,
  rect — (слева, сверху, справа, снизу), parents — предки, ближайший первым.
Одна и та же функция match() работает и в роботе, и при подборе, поэтому «совпадений: 1»
в окне выбора означает то же самое, что найдёт робот.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

Rect = Tuple[int, int, int, int]
KEYS = {"app", "window", "role", "name", "name~", "id", "class", "parent", "near", "value", "index"}

# Синонимы ролей: короткое имя → роли macOS (AX…) и типы элементов UIA.
ROLES = {
    "button": (["AXButton"], ["Button"]),
    "edit": (["AXTextField", "AXTextArea", "AXComboBox"], ["Edit", "Document"]),
    "text": (["AXStaticText"], ["Text"]),
    "checkbox": (["AXCheckBox"], ["CheckBox"]),
    "radio": (["AXRadioButton"], ["RadioButton"]),
    "combobox": (["AXComboBox", "AXPopUpButton"], ["ComboBox"]),
    "menuitem": (["AXMenuItem", "AXMenuBarItem"], ["MenuItem"]),
    "list": (["AXList", "AXTable", "AXOutline"], ["List", "Table", "DataGrid", "Tree"]),
    "listitem": (["AXRow", "AXCell"], ["ListItem", "DataItem", "TreeItem"]),
    "tab": (["AXRadioButton", "AXTab"], ["TabItem"]),
    "window": (["AXWindow"], ["Window"]),
    "link": (["AXLink"], ["Hyperlink"]),
}
ACTIONABLE = {"button", "edit", "checkbox", "radio", "combobox", "menuitem", "listitem", "tab", "link"}


def short_role(native: str, platform_index: int = 1) -> str:
    for short, roles in ROLES.items():
        if native in roles[platform_index]:
            return short
    return native


def native_roles(role: str, platform_index: int = 1) -> List[str]:
    if not role:
        return []
    return ROLES.get(role.lower(), ([role], [role]))[platform_index]


# ---------------------------------------------------------------- текст селектора
def parse_selector(selector: str) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for part in re.split(r"(?<!\\);\s*", selector.strip()):
        if not part.strip():
            continue
        key, sep, value = part.partition("=")
        if not sep:
            raise ValueError(f"Часть селектора без «=»: {part!r}")
        result[key.strip().lower()] = value.strip().replace("\\;", ";")
    unknown = set(result) - KEYS
    if unknown:
        raise ValueError(f"Неизвестные ключи селектора: {', '.join(sorted(unknown))}")
    return result


def format_selector(sel: Dict[str, Any]) -> str:
    return "; ".join(f"{k}={str(v).replace(';', chr(92) + ';')}" for k, v in sel.items() if v not in (None, ""))


# ---------------------------------------------------------------- сопоставление
def _label(text: Any) -> str:
    """Подпись поля без двоеточия и звёздочки обязательности: «Сумма *:» → «Сумма»."""
    return re.sub(r"[\s:*]+$", "", str(text or "")).strip()


def _is_parent(value: str, item: Any) -> bool:
    return any(value in (p.get("name") or None, p.get("id") or None, p.get("class") or None)
               for p in item.get("parents") or [])


def label_distance(label: Rect, field: Rect) -> Optional[float]:
    """Насколько поле «относится» к подписи: справа на той же строке или сразу под ней. None — не относится."""
    ll, lt, lr, lb = label
    fl, ft, fr, fb = field
    if min(lb, fb) - max(lt, ft) > 0.4 * min(lb - lt, fb - ft) and fl >= lr - 6:
        return float(max(0, fl - lr))
    if ft >= lb - 6 and min(lr, fr) - max(ll, fl) > 0:
        return float(max(0, ft - lb)) * 2 + 20 + abs(fl - ll) * 0.2  # под подписью — чуть менее вероятно
    return None


def match(sel: Dict[str, str], items: Sequence[Any], platform_index: int = 1) -> List[Any]:
    """Элементы, подходящие под селектор (без учёта app, window и index), в порядке обхода окна."""
    types = native_roles(sel.get("role", ""), platform_index)
    pattern = re.compile(sel["name~"]) if "name~" in sel else None
    found = []
    for it in items:
        if types and it.get("control_type") not in types:
            continue
        if "name" in sel and (it.get("name") or "") != sel["name"]:
            continue
        if pattern and not pattern.search(it.get("name") or ""):
            continue
        if "id" in sel and (it.get("id") or "") != sel["id"]:
            continue
        if "class" in sel and (it.get("class") or "") != sel["class"]:
            continue
        if "value" in sel and (it.get("value") or "") != sel["value"]:
            continue
        if "parent" in sel and not _is_parent(sel["parent"], it):
            continue
        found.append(it)
    if "near" not in sel:
        return found
    want = _label(sel["near"])
    labels = [it.get("rect") for it in items
              if it.get("control_type") in ("Text", "AXStaticText") and _label(it.get("name")) == want]
    out = []
    for lab in labels:
        best = None
        for it in found:
            if not types and short_role(it.get("control_type") or "", platform_index) not in ACTIONABLE:
                continue
            d = label_distance(lab, it.get("rect")) if lab and it.get("rect") else None
            if d is not None and (best is None or d < best[0]):
                best = (d, it)
        if best and not any(best[1] is o for o in out):
            out.append(best[1])
    return out


# ---------------------------------------------------------------- автоподбор
def volatile_id(aid: str) -> bool:
    """id, который, скорее всего, изменится при следующем запуске программы."""
    return bool(re.fullmatch(r"[\d.,\- ]*", aid) or re.search(r"\d{5,}", aid)
                or re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-", aid, re.I) or re.fullmatch(r"(0x)?[0-9a-f]{8,}", aid, re.I))


def name_pattern(name: str) -> Optional[str]:
    """«Счёт № 1245 от 12.03.2026» → «^Счёт № \\d+ от \\d+\\.\\d+\\.\\d+$»; None — если цифр нет."""
    if not re.search(r"\d", name) or not re.search(r"[^\W\d]", name):
        return None
    return "^" + r"\d+".join(re.escape(p).replace("\\ ", " ") for p in re.split(r"\d+", name)) + "$"


def stable_title(title: str) -> str:
    """«реестр_29.11.xlsx — Excel» → «Excel»: имя документа меняется, название программы — нет."""
    parts = re.split(r"\s+[-—–]\s+", title or "")
    return parts[-1] if len(parts) > 1 else (title or "")


def suggest(target: Any, items: Sequence[Any], app: str = "", window: str = "", limit: int = 5,
            platform_index: int = 1) -> List[Dict[str, Any]]:
    """Варианты селектора для target, от надёжного к хрупкому: {selector, score, count, note}.

    score — насколько селектор переживёт перезапуск и обновление программы (0…100), count — сколько
    элементов окна под него подходит сейчас. Неоднозначные варианты дополняются контейнером или номером.
    """
    role = short_role(target.get("control_type") or "", platform_index)
    name, aid, cls = (str(target.get(k) or "") for k in ("name", "id", "class"))
    if len(name) > 120 or "\n" in name:
        name = ""  # это содержимое, а не подпись
    raw: List[Tuple[Dict[str, str], int, str]] = []
    if aid and not volatile_id(aid):
        raw.append(({"role": role, "id": aid}, 95, "постоянный идентификатор элемента"))
    pattern = name_pattern(name)
    if name:
        if pattern:
            raw.append(({"role": role, "name~": pattern}, 72, "подпись без учёта цифр"))
            raw.append(({"role": role, "name": name}, 45, "в подписи есть цифры — они могут измениться"))
        else:
            raw.append(({"role": role, "name": name}, 85, "подпись элемента"))
    if role in ("edit", "combobox", "checkbox", "list", "button", "SplitButton") and target.get("rect"):
        for lab in _labels_for(target, items):
            raw.append(({"role": role, "near": lab}, 78, f"рядом с подписью «{lab}»"))
    if aid and volatile_id(aid):
        raw.append(({"role": role, "id": aid}, 50, "числовой идентификатор: в старых программах постоянный, "
                                                   "в некоторых меняется при запуске"))
    if cls:
        raw.append(({"role": role, "class": cls}, 48, "класс элемента"))
    raw.append(({"role": role}, 40, "единственный элемент такого типа"))

    parents = []
    for p in target.get("parents") or []:
        pid, pname = str(p.get("id") or ""), str(p.get("name") or "")
        key = pid if pid and not volatile_id(pid) else pname if pname and not re.search(r"\d", pname) else ""
        if key and len(key) < 80 and p.get("control_type") not in ("Window", "AXWindow") and key not in parents:
            parents.append(key)

    out: List[Dict[str, Any]] = []
    head = {k: v for k, v in (("app", app), ("window", window)) if v}

    def add(sel: Dict[str, str], score: int, note: str, count: int) -> None:
        text = format_selector({**head, **sel})
        if all(o["selector"] != text for o in out):
            out.append({"selector": text, "score": score, "count": count, "note": note})

    for sel, score, note in raw:
        hits = match(sel, items, platform_index)
        if not any(h is target for h in hits):
            continue
        if len(hits) == 1:
            add(sel, score, note, 1)
            continue
        for p in parents[:3]:
            inner = match({**sel, "parent": p}, items, platform_index)
            if len(inner) == 1 and inner[0] is target:
                add({**sel, "parent": p}, score - 8, f"{note}, внутри «{p}»", 1)
                break
        else:
            i = next(k for k, h in enumerate(hits) if h is target)
            add({**sel, "index": str(i)}, max(10, score - 45),
                f"{note}; таких {len(hits)}, берётся {i + 1}-й по порядку", len(hits))
    out.sort(key=lambda o: -o["score"])
    return out[:limit]


def _labels_for(target: Any, items: Sequence[Any]) -> List[str]:
    best = []
    for it in items:
        if it.get("control_type") not in ("Text", "AXStaticText") or not it.get("rect"):
            continue
        text = _label(it.get("name"))
        if not text or len(text) > 60 or re.search(r"\d{3,}", text):
            continue
        d = label_distance(it.get("rect"), target.get("rect"))
        if d is not None and d < 300:
            best.append((d, text))
    return [t for _, t in sorted(best)[:2]]


def contains(rect: Optional[Rect], x: float, y: float) -> bool:
    return bool(rect) and rect[0] <= x < rect[2] and rect[1] <= y < rect[3]


def stack_at(items: Sequence[Any], x: float, y: float) -> List[Any]:
    """Элементы под точкой: от самого мелкого к крупным (колесо мыши переключает)."""
    def area(it: Any) -> int:
        l, t, r, b = it.get("rect")
        return (r - l) * (b - t)

    hits = [(area(it), -i, it) for i, it in enumerate(items) if contains(it.get("rect"), x, y)]
    hits.sort(key=lambda h: h[:2])
    return [h[2] for h in hits]
