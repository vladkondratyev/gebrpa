"""Визуальный автоподбор: границы кнопок и полей на снимке экрана и устойчивый образец для поиска.

Нужен там, где программа не отдаёт элементы: Citrix, RDP, VDI, старые АБС. Всё считается на месте (OpenCV),
наружу ничего не отправляется.
"""
from __future__ import annotations

import base64
import io
from typing import Any, Dict, List, Optional, Tuple

Box = Tuple[int, int, int, int]  # слева, сверху, справа, снизу — пиксели снимка
CONFIDENCE = 0.85
MAX_W, MAX_H = 640, 240


def boxes(img: Any) -> List[Box]:
    """Прямоугольники, похожие на элементы интерфейса: рамки кнопок и полей, строки текста, значки."""
    import cv2
    import numpy as np

    gray = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    edges = cv2.Canny(gray, 30, 90)
    out = set()
    # 1) рамки как есть; 2) буквы, склеенные в слова и подписи
    for kernel in ((3, 3), (max(9, w // 160), 3)):
        blob = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((kernel[1], kernel[0]), np.uint8))
        contours, _ = cv2.findContours(blob, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            x, y, bw, bh = cv2.boundingRect(c)
            if 10 <= bw <= w * 0.7 and 8 <= bh <= h * 0.5:
                out.add((x, y, x + bw, y + bh))
    # внутренний и внешний контуры одной рамки отличаются на пару пикселей — оставляем внешний
    result: List[Box] = []
    grid: Dict[Tuple[int, int], List[Box]] = {}
    for b in sorted(out, key=lambda b: -(b[2] - b[0]) * (b[3] - b[1])):
        cell = (b[0] // 8, b[1] // 8)
        near = [o for dx in (-1, 0, 1) for dy in (-1, 0, 1) for o in grid.get((cell[0] + dx, cell[1] + dy), [])]
        if any(all(abs(p - q) <= 4 for p, q in zip(b, o)) for o in near):
            continue
        result.append(b)
        grid.setdefault(cell, []).append(b)
    return result


def box_at(found: List[Box], x: float, y: float) -> List[Box]:
    """Рамки под точкой от мелкой к крупной."""
    return sorted((b for b in found if b[0] <= x < b[2] and b[1] <= y < b[3]),
                  key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))


def count_matches(hay_gray: Any, crop: Box, limit: int = 3) -> int:
    """Сколько раз фрагмент встречается на снимке (не больше limit); 0 — фрагмент пустой, искать нечего."""
    import cv2
    import numpy as np

    l, t, r, b = crop
    needle = hay_gray[t:b, l:r]
    if needle.size == 0 or float(np.std(needle)) < 6:
        return 0
    res = cv2.matchTemplate(hay_gray, needle, cv2.TM_CCOEFF_NORMED)
    n = 0
    while n < limit:
        _, score, _, (x, y) = cv2.minMaxLoc(res)
        if score < CONFIDENCE:
            break
        n += 1
        dy, dx = max(1, (b - t) // 2), max(1, (r - l) // 2)
        res[max(0, y - dy):y + dy + 1, max(0, x - dx):x + dx + 1] = -1
    return n


def _ink(gray: Any, area: Box) -> Optional[Box]:
    """Границы содержимого (текста) внутри области; None — пусто."""
    import numpy as np

    l, t, r, b = area
    part = gray[t:b, l:r].astype(int)
    if part.size == 0:
        return None
    mask = np.abs(part - int(np.median(part))) > 40
    ys, xs = np.where(mask)
    if len(xs) < 12:
        return None
    box = (l + int(xs.min()), t + int(ys.min()), l + int(xs.max()) + 1, t + int(ys.max()) + 1)
    return box if box[2] - box[0] >= 8 and box[3] - box[1] >= 6 else None


def anchor(img: Any, target: Box, field: bool = False) -> Dict[str, Any]:
    """Образец, по которому робот найдёт target: {crop, offset, count, kind}; offset — в пикселях снимка.

    Кнопка — сама кнопка. Поле ввода — подпись слева или сверху: содержимое поля меняется. Если фрагмент
    встречается несколько раз, он расширяется, пока не станет единственным.
    """
    import cv2
    import numpy as np

    gray = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
    h, w = gray.shape

    def clip(b: Box) -> Box:
        return max(0, b[0]), max(0, b[1]), min(w, b[2]), min(h, b[3])

    l, t, r, b = clip(target)
    cx, cy = (l + r) / 2, (t + b) / 2
    tries: List[Tuple[str, Box]] = []
    if field:
        for area in ((l - 260, t, l - 3, b), (l, t - 34, min(r, l + 300), t - 2)):
            ink = _ink(gray, clip(area))
            if ink:
                tries.append(("label", clip((ink[0] - 3, ink[1] - 3, ink[2] + 3, ink[3] + 3))))
    tries.append(("self", clip((l - 2, t - 2, r + 2, b + 2))))
    for left, up in ((60, 0), (140, 0), (240, 0), (0, 40), (140, 40), (240, 80), (320, 140)):
        tries.append(("area", clip((l - left, t - up, r + 4, b + 4))))
    best: Optional[Tuple[int, str, Box]] = None
    for kind, crop in tries:
        if crop[2] - crop[0] > max(MAX_W, r - l + 4) or crop[3] - crop[1] > max(MAX_H, b - t + 4):
            continue
        n = count_matches(gray, crop)
        if n == 1:
            best = (1, kind, crop)
            break
        if n and (best is None or n < best[0]):
            best = (n, kind, crop)
    count, kind, crop = best or (0, "self", clip((l - 2, t - 2, r + 2, b + 2)))
    off = (cx - (crop[0] + crop[2]) / 2, cy - (crop[1] + crop[3]) / 2)
    return {"crop": crop, "offset": off, "count": count, "kind": kind}


def data_uri(img: Any, crop: Box) -> str:
    buf = io.BytesIO()
    img.crop(crop).convert("RGB").save(buf, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def read_text(img: Any, crop: Box) -> str:
    """Надпись внутри рамки (Tesseract); пусто — если OCR не установлен или текста нет."""
    try:
        import pytesseract

        part = img.crop(crop)
        part = part.resize((part.width * 2, part.height * 2))
        for lang in ("rus+eng", "eng"):
            try:
                text = pytesseract.image_to_string(part, lang=lang, config="--psm 7", timeout=5)
                return " ".join(text.split())
            except pytesseract.TesseractNotFoundError:
                return ""
            except Exception:
                continue
    except ImportError:
        pass
    return ""
