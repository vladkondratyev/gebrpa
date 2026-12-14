"""Компьютерное зрение: работа с интерфейсами без доступных элементов —
Citrix, RDP, VDI, терминальные и устаревшие приложения.

Робот смотрит на экран как человек: ищет фрагмент-образец (кнопку, иконку,
подпись) или текст через OCR и кликает по найденному месту.

Зависимости (ставятся отдельно, extra «vision»):
    pip install opencv-python-headless numpy pillow pyautogui pytesseract
OCR: установленный Tesseract с русским языком
    (Windows: UB-Mannheim installer; macOS: brew install tesseract tesseract-lang;
     Linux: apt install tesseract-ocr tesseract-ocr-rus).

Область — «x,y,ширина,высота» в логических координатах экрана; пусто = весь экран.
"""
from __future__ import annotations

import base64
import io
import os
import platform
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple

from ..context import Context
from ..registry import DIRECTIONS, MOUSE_BUTTON, Output, Param, block

P = Dict[str, Any]
CAT = "Vision · Citrix"

REGION = Param("region", "Область экрана", picker="region", help="x,y,ширина,высота; пусто — весь экран")
IMAGE = Param("image", "Образец", required=True, picker="image",
              help="Укажите кнопку на экране — образец сохранится внутри процесса. Или путь к файлу PNG на роботе")
CONFIDENCE = Param("confidence", "Точность совпадения", "number", default=0.85, help="0..1")
TIMEOUT = Param("timeout", "Ждать, сек", "number", default=10)
LANG = Param("lang", "Языки OCR", default="rus+eng")


def _need(module: str, pip: str) -> Any:
    try:
        return __import__(module)
    except ImportError:
        raise RuntimeError(f"Нужен пакет {pip}: pip install {pip}") from None


def parse_region(region: Any) -> Optional[Tuple[int, int, int, int]]:
    if region in (None, ""):
        return None
    if isinstance(region, (list, tuple)):
        vals = [int(float(v)) for v in region]
    else:
        vals = [int(float(v)) for v in str(region).replace(";", ",").split(",")]
    if len(vals) != 4:
        raise ValueError("Область задаётся четырьмя числами: x,y,ширина,высота")
    return vals[0], vals[1], vals[2], vals[3]


# ---------------------------------------------------------------- экран
_dpi_done = False


def ensure_dpi_aware() -> None:
    """Windows: работать в настоящих пикселях на каждом мониторе. Иначе при масштабе 125–150 % снимок экрана,
    координаты мыши и границы элементов UI Automation расходятся. Вызывать до первого окна и снимка."""
    global _dpi_done
    if _dpi_done or platform.system() != "Windows":
        return
    _dpi_done = True
    import ctypes

    user32 = ctypes.windll.user32
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):  # PER_MONITOR_AWARE_V2
            return
    except Exception:
        pass  # Windows до 10 1703
    try:
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
            return
    except Exception:
        pass
    user32.SetProcessDPIAware()


def screen_origin() -> Tuple[int, int]:
    """Левый верхний угол снимка в координатах мыши. В Windows монитор слева от основного — отрицательные x."""
    if platform.system() != "Windows":
        return 0, 0
    import ctypes

    ensure_dpi_aware()
    metrics = ctypes.windll.user32.GetSystemMetrics
    return metrics(76), metrics(77)  # SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN


def grab(region: Optional[Tuple[int, int, int, int]] = None) -> Tuple[Any, float]:
    """Снимок экрана (PIL.Image) и масштаб пикселей к логическим координатам
    (на Retina/HiDPI снимок в 2 раза больше координат мыши)."""
    _need("PIL", "pillow")
    from PIL import Image, ImageGrab

    ensure_dpi_aware()
    if platform.system() == "Darwin":
        # ImageGrab на macOS тоже вызывает screencapture; делаем явно и без звука
        path = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"rpa-screen-{os.getpid()}.png")
        subprocess.run(["screencapture", "-x", "-C", path], check=True)
        img = Image.open(path)
        img.load()
        os.unlink(path)
    else:
        img = ImageGrab.grab(all_screens=True)
    scale = 1.0
    if platform.system() != "Windows":  # в Windows снимок всех мониторов уже в координатах мыши
        try:
            import pyautogui

            w, _ = pyautogui.size()
            scale = img.width / float(w) if w else 1.0
        except Exception:
            pass
    if region:
        x, y, w, h = region
        ox, oy = screen_origin()
        x, y = x - ox, y - oy
        img = img.crop((int(x * scale), int(y * scale), int((x + w) * scale), int((y + h) * scale)))
    return img.convert("RGB"), scale


def match_template(haystack: Any, needle: Any, confidence: float = 0.85,
                   multi: bool = False) -> List[Tuple[int, int, int, int, float]]:
    """Ищет needle в haystack (PIL-изображения). Возвращает (x, y, w, h, score)
    в пикселях haystack, лучшие первыми."""
    cv2 = _need("cv2", "opencv-python-headless")
    np = _need("numpy", "numpy")
    hay = cv2.cvtColor(np.array(haystack.convert("RGB")), cv2.COLOR_RGB2GRAY)
    ndl = cv2.cvtColor(np.array(needle.convert("RGB")), cv2.COLOR_RGB2GRAY)
    nh, nw = ndl.shape[:2]
    if nh > hay.shape[0] or nw > hay.shape[1]:
        return []
    res = cv2.matchTemplate(hay, ndl, cv2.TM_CCOEFF_NORMED)
    if not multi:
        _, score, _, loc = cv2.minMaxLoc(res)
        return [(loc[0], loc[1], nw, nh, float(score))] if score >= confidence else []
    ys, xs = np.where(res >= confidence)
    found: List[Tuple[int, int, int, int, float]] = []
    for x, y in sorted(zip(xs.tolist(), ys.tolist()), key=lambda t: -res[t[1], t[0]]):
        if all(abs(x - fx) > nw // 2 or abs(y - fy) > nh // 2 for fx, fy, *_ in found):
            found.append((x, y, nw, nh, float(res[y, x])))
    return found


def is_embedded(image: Any) -> bool:
    return str(image or "").startswith("data:image/")


def image_label(image: Any) -> str:
    """Как назвать образец в журнале: имя файла, а не мегабайт base64."""
    return "образец с экрана" if is_embedded(image) else os.path.basename(str(image))


def _load_needle(path: str, scale: float = 1.0) -> Any:
    from PIL import Image

    if is_embedded(path):
        try:
            return Image.open(io.BytesIO(base64.b64decode(path.split(",", 1)[1], validate=True))).convert("RGB")
        except Exception:
            raise ValueError("Образец внутри процесса повреждён — укажите элемент на экране заново") from None
    return Image.open(os.path.expanduser(path)).convert("RGB")


# Образец сняли на компьютере с другим масштабом экрана (100/125/150/175/200 %).
_DPI_RATIOS = (1.25, 0.8, 1.5, 2 / 3, 1.2, 1 / 1.2, 2.0, 0.5)


def _resized(needle: Any, k: float) -> Any:
    return needle.resize((max(1, int(needle.width * k)), max(1, int(needle.height * k))))


def search(screen: Any, image: str, scale: float, confidence: float,
           multi: bool = False) -> Tuple[List[Tuple[int, int, int, int, float]], float]:
    """Совпадения образца на снимке и во сколько раз его пришлось увеличить."""
    needle = _load_needle(image, scale)
    hits = match_template(screen, needle, confidence, multi)
    if hits:
        return hits, 1.0
    if is_embedded(image):
        if min(needle.size) >= 12:
            for k in _DPI_RATIOS:
                hits = match_template(screen, _resized(needle, k), confidence, multi)
                if hits:
                    return hits, k
    elif abs(scale - 1.0) > 0.01:  # файл снят на экране с другим масштабом
        for k in (scale, 1 / scale):
            hits = match_template(screen, _resized(needle, k), confidence, multi)
            if hits:
                return hits, 1.0
    return [], 1.0


def locate(image: str, region: Any = None, confidence: float = 0.85) -> Optional[Dict[str, Any]]:
    found = locate_all(image, region, confidence, multi=False)
    return found[0] if found else None


def locate_all(image: str, region: Any = None, confidence: float = 0.85, multi: bool = True) -> List[Dict[str, Any]]:
    reg = parse_region(region)
    screen, scale = grab(reg)
    hits, ratio = search(screen, image, scale, confidence, multi)
    ox, oy = (reg[0], reg[1]) if reg else screen_origin()
    out = []
    for x, y, w, h, score in hits:
        lx, ly, lw, lh = ox + x / scale, oy + y / scale, w / scale, h / scale
        out.append({"x": round(lx), "y": round(ly), "width": round(lw), "height": round(lh),
                    "center_x": round(lx + lw / 2), "center_y": round(ly + lh / 2), "score": round(score, 3),
                    "ratio": ratio})
    return out


def ocr_words(region: Any = None, lang: str = "rus+eng") -> Tuple[List[Dict[str, Any]], str]:
    pytesseract = _need("pytesseract", "pytesseract")
    reg = parse_region(region)
    img, scale = grab(reg)
    ox, oy = (reg[0], reg[1]) if reg else screen_origin()
    # мелкий шрифт в Citrix распознаётся лучше после увеличения
    if img.width < 2000:
        factor = 2
        img = img.resize((img.width * factor, img.height * factor))
    else:
        factor = 1
    try:
        data = pytesseract.image_to_data(img, lang=lang, output_type=pytesseract.Output.DICT)
        text = pytesseract.image_to_string(img, lang=lang)
    except pytesseract.TesseractNotFoundError:
        raise RuntimeError("Tesseract не установлен: см. описание модуля Vision") from None
    words = []
    for i, word in enumerate(data["text"]):
        if not word.strip() or float(data["conf"][i]) < 0:
            continue
        k = factor * scale
        words.append({"text": word, "x": ox + data["left"][i] / k, "y": oy + data["top"][i] / k,
                      "width": data["width"][i] / k, "height": data["height"][i] / k,
                      "line": (data["block_num"][i], data["par_num"][i], data["line_num"][i]),
                      "conf": float(data["conf"][i])})
    return words, text


def find_text(words: List[Dict[str, Any]], phrase: str, occurrence: int = 0) -> Optional[Dict[str, Any]]:
    """Ищет фразу (можно из нескольких слов) в результатах OCR без учёта регистра."""
    target = phrase.lower().split()
    if not target:
        return None
    hits = []
    for i in range(len(words)):
        chunk = words[i:i + len(target)]
        if len(chunk) < len(target) or len({w["line"] for w in chunk}) > 1:
            continue
        ok = all(t in w["text"].lower() for t, w in zip(target, chunk))
        if ok:
            x0, y0 = chunk[0]["x"], min(w["y"] for w in chunk)
            x1 = chunk[-1]["x"] + chunk[-1]["width"]
            y1 = max(w["y"] + w["height"] for w in chunk)
            hits.append({"x": round(x0), "y": round(y0), "width": round(x1 - x0), "height": round(y1 - y0),
                         "center_x": round((x0 + x1) / 2), "center_y": round((y0 + y1) / 2)})
    return hits[occurrence] if len(hits) > occurrence else None


def mouse_click(x: float, y: float, button: str = "left", clicks: int = 1) -> None:
    ensure_dpi_aware()
    pyautogui = _need("pyautogui", "pyautogui")
    pyautogui.FAILSAFE = False
    pyautogui.click(x=x, y=y, button=button or "left", clicks=clicks, interval=0.08)


def mouse_move(x: float, y: float) -> None:
    ensure_dpi_aware()
    pyautogui = _need("pyautogui", "pyautogui")
    pyautogui.FAILSAFE = False
    # последний шаг — маленьким движением: меню по наведению не замечают мышь, которая «телепортировалась»
    pyautogui.moveTo(x - 2, y - 2)
    pyautogui.moveTo(x, y, duration=0.15)


def mouse_wheel(direction: str = "down", amount: int = 5) -> None:
    """Колесо мыши там, где она стоит. Один щелчок — один шаг колеса (в Windows это 120 единиц)."""
    pyautogui = _need("pyautogui", "pyautogui")
    pyautogui.FAILSAFE = False
    amount = max(1, min(1000, abs(int(amount))))
    if direction not in DIRECTIONS:
        raise ValueError(f"направление: {', '.join(DIRECTIONS)}")
    if direction in ("left", "right") and platform.system() == "Windows":
        _windows_hwheel(amount if direction == "right" else -amount)
        return
    unit = 120 if platform.system() == "Windows" else 1
    for _ in range(amount):  # по одному шагу: большую прокрутку одним событием часть программ пропускает
        if direction in ("down", "up"):
            pyautogui.scroll(unit if direction == "up" else -unit)
        else:
            pyautogui.hscroll(1 if direction == "right" else -1)
        time.sleep(0.02)


def _windows_hwheel(steps: int) -> None:
    """Горизонтальное колесо: pyautogui в Windows вместо него крутит вертикальное."""
    import ctypes

    for _ in range(abs(steps)):
        ctypes.windll.user32.mouse_event(0x01000, 0, 0, ctypes.c_ulong(120 if steps > 0 else -120 & 0xFFFFFFFF), 0)
        time.sleep(0.02)


def type_text(text: str, method: str = "keys") -> None:
    pyautogui = _need("pyautogui", "pyautogui")
    if method == "clipboard" or any(ord(c) > 127 for c in text):
        # кириллицу и спецсимволы надёжнее вставлять через буфер обмена:
        # в Citrix он обычно проброшен в сессию
        import pyperclip

        pyperclip.copy(text)
        pyautogui.hotkey("command" if platform.system() == "Darwin" else "ctrl", "v")
    else:
        pyautogui.write(text, interval=0.02)


def _wait(ctx: Context, timeout: float, probe: Any) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        ctx.check_cancel()
        res = probe()
        if res is not None or time.monotonic() >= deadline:
            return res
        time.sleep(0.4)


def _shot_on_error(ctx: Context) -> None:
    def hook() -> None:
        try:
            img, _ = grab()
            buf = io.BytesIO()
            img.save(buf, "PNG")
            ctx.add_artifact("screen_error.png", buf.getvalue())
        except Exception:
            pass

    hooks = ctx.resources.setdefault("_error_hooks", [])
    if not any(getattr(h, "_vision", False) for h in hooks):
        hook._vision = True  # type: ignore[attr-defined]
        hooks.append(hook)


# ---------------------------------------------------------------- блоки
@block(
    "vision.find_image", "Найти на экране", CAT,
    params=[IMAGE, REGION, CONFIDENCE, TIMEOUT,
            Param("result", "Записать в", "variable", default="found")],
    outputs=[Output("found", "Найдено"), Output("not_found", "Нет")],
    description="Ищет образец на экране. В переменную — координаты {x, y, center_x, center_y, score}.",
)
def find_image(ctx: Context, p: P) -> str:
    _shot_on_error(ctx)
    hit = _wait(ctx, float(p["timeout"] or 0), lambda: locate(p["image"], p["region"], float(p["confidence"] or 0.85)))
    if p["result"]:
        ctx.vars[p["result"]] = hit
    return "found" if hit else "not_found"


@block(
    "vision.click_image", "Клик по картинке", CAT,
    params=[IMAGE, REGION, CONFIDENCE, TIMEOUT,
            MOUSE_BUTTON,
            Param("clicks", "Кликов", "number", default=1),
            Param("offset", "Смещение x,y", help="От центра образца, например 120,0 — поле правее подписи")],
)
def click_image(ctx: Context, p: P) -> None:
    _click_target(ctx, p, p["button"], int(p["clicks"] or 1))


def _find_target(ctx: Context, p: P) -> Dict[str, Any]:
    _shot_on_error(ctx)
    hit = _wait(ctx, float(p["timeout"] or 10), lambda: locate(p["image"], p["region"], float(p["confidence"] or 0.85)))
    if not hit:
        raise RuntimeError(f"Не найдено на экране: {image_label(p['image'])}")
    return hit


def _click_target(ctx: Context, p: P, button: str = "left", clicks: int = 1) -> None:
    hit, label = _find_target(ctx, p), image_label(p["image"])
    dx, dy = (v * hit["ratio"] for v in parse_offset(p["offset"]))
    mouse_click(hit["center_x"] + dx, hit["center_y"] + dy, button, clicks)
    ctx.log(f"Клик: {label} ({hit['center_x'] + dx:.0f}, {hit['center_y'] + dy:.0f}), совпадение {hit['score']}")


def parse_offset(raw: Any) -> Tuple[float, float]:
    if not raw:
        return 0.0, 0.0
    parts = [float(v) for v in str(raw).replace(";", ",").split(",")]
    return (parts + [0.0, 0.0])[0], (parts + [0.0, 0.0])[1]


@block(
    "vision.hover", "Навести на картинку", CAT,
    params=[IMAGE, REGION, CONFIDENCE, TIMEOUT, Param("offset", "Смещение x,y", help="От центра образца")],
    description="Находит образец на экране и наводит на него мышь: меню и подсказки в Citrix и RDP.",
)
def hover_image(ctx: Context, p: P) -> None:
    hit = _find_target(ctx, p)
    dx, dy = (v * hit["ratio"] for v in parse_offset(p["offset"]))
    mouse_move(hit["center_x"] + dx, hit["center_y"] + dy)


@block(
    "vision.scroll", "Прокрутить экран", CAT,
    params=[Param("direction", "Куда", "select", default="down", options=list(DIRECTIONS), labels=DIRECTIONS),
            Param("amount", "Щелчков колеса", "number", default=5),
            Param("point", "Где", help="x,y — над чем крутить; пусто — там, где сейчас мышь"),
            Param("image", "Крутить, пока не появится образец", picker="image", help="Необязательно. Образец с экрана или путь к PNG"),
            Param("times", "Не больше раз", "number", default=30, help="Если ищем образец"), REGION, CONFIDENCE],
    description="Прокрутка (скролл) колесом мыши в Citrix, RDP и любых программах. Может сама остановиться, когда "
                "на экране появится нужное.",
)
def scroll(ctx: Context, p: P) -> None:
    if p["point"]:
        mouse_move(*parse_offset(p["point"]))
    direction, amount = p["direction"] or "down", int(p["amount"] or 5)
    if not p["image"]:
        mouse_wheel(direction, amount)
        return
    _shot_on_error(ctx)
    for i in range(max(1, int(p["times"] or 30)) + 1):
        ctx.check_cancel()
        if locate(p["image"], p["region"], float(p["confidence"] or 0.85)):
            ctx.log(f"Образец появился, прокруток: {i}")
            return
        mouse_wheel(direction, amount)
        time.sleep(0.5)  # удалённая сессия перерисовывается с задержкой
    raise RuntimeError(f"Прокрутили {int(p['times'] or 30)} раз, но на экране нет: {image_label(p['image'])}")


@block(
    "vision.fill", "Ввести в поле на экране", CAT,
    params=[IMAGE, Param("offset", "Смещение x,y", help="От центра образца до поля: образец — подпись, поле — правее"),
            Param("text", "Текст", required=True),
            Param("clear", "Сначала очистить поле", "boolean", default=True, help="Ctrl+A и Delete перед вводом"),
            Param("method", "Способ ввода", "select", default="keys", options=["keys", "clipboard"],
                  help="Кириллица всегда вставляется через буфер обмена"),
            REGION, CONFIDENCE, TIMEOUT],
    description="Citrix, RDP и программы без доступа к элементам: находит поле по образцу, щёлкает и вводит текст.",
)
def fill(ctx: Context, p: P) -> None:
    _click_target(ctx, p)
    time.sleep(0.3)  # фокус в удалённой сессии приходит с задержкой
    if p["clear"]:
        pyautogui = _need("pyautogui", "pyautogui")
        pyautogui.hotkey("command" if platform.system() == "Darwin" else "ctrl", "a")
        pyautogui.press("delete")
    type_text(str(p["text"]), p["method"] or "keys")


@block(
    "vision.wait_image", "Ждать картинку", CAT,
    params=[IMAGE, REGION, CONFIDENCE, Param("timeout", "Ждать, сек", "number", default=30),
            Param("disappear", "Ждать исчезновения", "boolean", default=False)],
)
def wait_image(ctx: Context, p: P) -> None:
    _shot_on_error(ctx)
    conf = float(p["confidence"] or 0.85)
    if p["disappear"]:
        gone = _wait(ctx, float(p["timeout"] or 30),
                     lambda: True if locate(p["image"], p["region"], conf) is None else None)
        if not gone:
            raise RuntimeError("Образец не исчез с экрана")
        return
    if not _wait(ctx, float(p["timeout"] or 30), lambda: locate(p["image"], p["region"], conf)):
        raise RuntimeError(f"Не появилось на экране: {image_label(p['image'])}")


@block(
    "vision.ocr", "Распознать текст (OCR)", CAT,
    params=[REGION, LANG, Param("result", "Записать в", "variable", required=True, default="text")],
)
def ocr(ctx: Context, p: P) -> None:
    _, text = ocr_words(p["region"], p["lang"] or "rus+eng")
    ctx.vars[p["result"]] = text.strip()
    ctx.log(f"Распознано символов: {len(text.strip())}")


@block(
    "vision.click_text", "Клик по тексту", CAT,
    params=[Param("text", "Текст на экране", required=True, picker="text"), REGION, LANG, TIMEOUT,
            Param("occurrence", "Какое вхождение (с 0)", "number", default=0),
            Param("offset", "Смещение x,y"),
            MOUSE_BUTTON,
            Param("clicks", "Кликов", "number", default=1)],
    description="Находит надпись через OCR и кликает по ней (или со смещением — в поле рядом с подписью).",
)
def click_text(ctx: Context, p: P) -> None:
    _shot_on_error(ctx)
    lang = p["lang"] or "rus+eng"
    hit = _wait(ctx, float(p["timeout"] or 10),
                lambda: find_text(ocr_words(p["region"], lang)[0], p["text"], int(p["occurrence"] or 0)))
    if not hit:
        raise RuntimeError(f"Текст «{p['text']}» не найден на экране")
    dx, dy = parse_offset(p["offset"])
    mouse_click(hit["center_x"] + dx, hit["center_y"] + dy, p["button"], int(p["clicks"] or 1))


@block(
    "vision.wait_text", "Ждать текст", CAT,
    params=[Param("text", "Текст на экране", required=True, picker="text"), REGION, LANG,
            Param("timeout", "Ждать, сек", "number", default=30)],
    outputs=[Output("found", "Появился"), Output("not_found", "Нет")],
)
def wait_text(ctx: Context, p: P) -> str:
    lang = p["lang"] or "rus+eng"
    hit = _wait(ctx, float(p["timeout"] or 30), lambda: find_text(ocr_words(p["region"], lang)[0], p["text"]))
    return "found" if hit else "not_found"


@block(
    "vision.click", "Клик по координатам", CAT,
    params=[Param("x", "X", "number", required=True), Param("y", "Y", "number", required=True),
            MOUSE_BUTTON,
            Param("clicks", "Кликов", "number", default=1)],
)
def click_xy(ctx: Context, p: P) -> None:
    mouse_click(float(p["x"]), float(p["y"]), p["button"], int(p["clicks"] or 1))


@block(
    "vision.type", "Ввод в сессию", CAT,
    params=[Param("text", "Текст"), Param("hotkey", "Сочетание клавиш", help="ctrl+s, enter, tab"),
            Param("method", "Способ ввода", "select", default="keys", options=["keys", "clipboard"],
                  help="Кириллица всегда вставляется через буфер обмена")],
    description="Печатает текст и нажимает клавиши — для Citrix/RDP, где нет доступа к элементам окна.",
)
def type_(ctx: Context, p: P) -> None:
    if p["text"]:
        type_text(str(p["text"]), p["method"] or "keys")
    if p["hotkey"]:
        pyautogui = _need("pyautogui", "pyautogui")
        pyautogui.hotkey(*[k.strip().lower().replace("cmd", "command") for k in p["hotkey"].split("+")])


@block(
    "vision.screenshot", "Скриншот экрана", CAT,
    params=[REGION, Param("path", "Сохранить в файл", help="Пусто — только в артефакты запуска"),
            Param("name", "Имя артефакта", default="screen.png")],
    description="Снимок экрана или области — для отчёта и для подготовки образцов.",
)
def screenshot(ctx: Context, p: P) -> None:
    img, _ = grab(parse_region(p["region"]))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    data = buf.getvalue()
    if p["path"]:
        path = os.path.expanduser(p["path"])
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    ctx.add_artifact(p["name"] or "screen.png", data)
