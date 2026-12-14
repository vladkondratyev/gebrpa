"""Выбор элемента мышью: «🎯 Указать на экране» в дизайнере → селектор или образец в блоке.

  python -m rpa_robot pick --server https://rpa.company.ru --code ABCD-EFGH    # свой компьютер
  На машине робота ничего запускать не нужно: агент показывает окно выбора сам.

Порядок: короткий отсчёт (открыть нужное окно или меню) → экран замирает → элементы подсвечиваются под курсором →
щелчок. Выбор идёт по снимку, поэтому меню не закрываются, а сама программа щелчка не получает. Ввод с клавиатуры
и мыши не перехватывается, хуков нет. Значения полей не читаются; снимок экрана компьютер не покидает — в оркестратор
уходят только варианты селектора и небольшой фрагмент вокруг выбранного элемента.
"""
from __future__ import annotations

import logging
import platform
import re
import socket
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from rpa_engine import visual
from rpa_engine.selectors import short_role, stable_title, stack_at, suggest

log = logging.getLogger("rpa.picker")
IDLE_SECONDS = 180  # после выбора ждём «Проверить» из дизайнера, затем освобождаем робота

# Один и тот же шаг в двух видах: по элементу окна и по картинке.
TO_VISION = {"desktop.click": "vision.click_image", "desktop.set_text": "vision.fill", "desktop.wait": "vision.wait_image",
             "desktop.exists": "vision.find_image", "desktop.get_text": "vision.ocr", "desktop.hover": "vision.hover",
             "desktop.scroll": "vision.scroll"}
TO_DESKTOP = {"vision.click_image": "desktop.click", "vision.click_text": "desktop.click", "vision.click": "desktop.click",
              "vision.fill": "desktop.set_text", "vision.wait_image": "desktop.wait", "vision.wait_text": "desktop.wait",
              "vision.find_image": "desktop.exists", "vision.ocr": "desktop.get_text", "vision.hover": "desktop.hover",
              "vision.scroll": "desktop.scroll"}


ROLE_TITLE = {"button": "кнопка", "edit": "поле ввода", "text": "надпись", "checkbox": "флажок", "radio": "переключатель",
              "combobox": "список выбора", "menuitem": "пункт меню", "list": "список", "listitem": "строка", "tab": "вкладка",
              "window": "окно", "link": "ссылка"}


# ================================================================ варианты для дизайнера (без экрана, проверяется тестами)
def element_result(target: Dict[str, Any], items: List[Dict[str, Any]], window: Dict[str, Any], block: str,
                   many_windows: bool = False) -> Dict[str, Any]:
    """Выбран элемент окна → варианты селектора."""
    title = re.escape(stable_title(window.get("title", ""))).replace("\\ ", " ") if many_windows else ""
    options = suggest(target, items, window.get("app", ""), title)
    to = TO_DESKTOP.get(block, block)
    role = short_role(target.get("control_type") or "")
    caption = target.get("name") or next((o["note"] for o in options if "near=" in o["selector"]), "") or "без подписи"
    return {"kind": "element", "title": f"{ROLE_TITLE.get(role, role)} «{caption[:80]}»" if target.get("name") else
            f"{ROLE_TITLE.get(role, role)} {caption}",
            "window": window.get("app", ""),
            "options": [{"block": to, "params": {"selector": o["selector"]}, "text": o["selector"], "score": o["score"],
                         "count": o["count"], "note": o["note"]} for o in options]}


def image_result(img: Any, box: visual.Box, scale: float, origin: Tuple[int, int], block: str) -> Dict[str, Any]:
    """Выбрана область снимка → образец, текст или область для OCR."""
    to = TO_VISION.get(block, block)
    options: List[Dict[str, Any]] = []
    l, t, r, b = box
    region = ",".join(str(round(v)) for v in (origin[0] + l / scale, origin[1] + t / scale, (r - l) / scale, (b - t) / scale))
    if to == "vision.ocr":
        options.append({"block": to, "params": {"region": region}, "text": f"область {region}", "score": 45, "count": 1,
                        "note": "координаты на экране: окно должно открываться на том же месте"})
        return {"kind": "image", "title": "область экрана", "window": "", "options": options}
    a = visual.anchor(img, box, field=to == "vision.fill")
    dx, dy = (round(v / scale) for v in a["offset"])
    note = {"label": "по подписи рядом с полем", "self": "по виду элемента",
            "area": "элемент вместе с соседними: сам по себе он встречается несколько раз"}[a["kind"]]
    has_offset = to in ("vision.click_image", "vision.fill", "vision.hover")
    if a["count"] != 1:
        note = "пустая область: робот её не найдёт, выделите рамкой побольше" if a["count"] == 0 else \
            f"на экране {a['count']}+ таких мест, робот возьмёт самое похожее; выделите рамкой побольше"
    image_to = {"vision.click_text": "vision.click_image", "vision.wait_text": "vision.wait_image"}.get(to, to)
    has_offset = has_offset or image_to == "vision.click_image"
    params: Dict[str, Any] = {"image": visual.data_uri(img, a["crop"])}
    if has_offset:
        params["offset"] = f"{dx},{dy}" if abs(dx) > 2 or abs(dy) > 2 else ""
    image_option = {"block": image_to, "params": params, "text": "образец на экране", "count": a["count"], "note": note,
                    "score": {"self": 75, "label": 80, "area": 65}[a["kind"]] if a["count"] == 1 else 20}
    if a["count"]:
        options.append(image_option)
    text_to = {"vision.click_image": "vision.click_text", "vision.click_text": "vision.click_text",
               "vision.wait_image": "vision.wait_text", "vision.wait_text": "vision.wait_text"}.get(to)
    text = visual.read_text(img, box) if text_to else ""
    if text_to and len(re.findall(r"\w", text)) >= 3 and len(text) <= 80:
        tp: Dict[str, Any] = {"text": text}
        if text_to == "vision.click_text":
            tp["offset"] = ""
        options.append({"block": text_to, "params": tp, "text": f"надпись «{text}»", "count": None,
                        "score": 85 if block == text_to else 60, "note": "поиск по тексту (OCR): переживает смену цвета и шрифта"})
    options.sort(key=lambda o: -o["score"])
    if not options:
        raise ValueError("Здесь пусто — не по чему искать. Выделите рамкой область с текстом или значком")
    return {"kind": "image", "title": f"область «{text[:60]}»" if text else "область экрана", "window": "", "options": options}


def wants_image(target: Optional[Dict[str, Any]], window: Dict[str, Any]) -> bool:
    """Программа не отдаёт элементы: под курсором только само окно или большая панель без содержимого."""
    if target is None:
        return True
    if target.get("control_type") not in ("Pane", "Window", "Custom", "Image", "Document"):
        return False
    (l, t, r, b), (wl, wt, wr, wb) = target["rect"], window["rect"]
    return (r - l) * (b - t) > 0.35 * max(1, (wr - wl) * (wb - wt))


# ================================================================ замороженный экран
class Scene:
    """Снимок экрана + элементы окон на нём. Координаты наружу — «мышиные», внутри снимка — пиксели."""

    def __init__(self, img: Any, scale: float, origin: Tuple[int, int], wins: List[Dict[str, Any]],
                 load: Callable[[int], List[Dict[str, Any]]], remote: Callable[[Dict[str, Any]], bool]) -> None:
        self.img, self.scale, self.origin, self.wins = img, scale, origin, wins
        self._load, self._remote = load, remote
        self._items: Dict[int, List[Dict[str, Any]]] = {}
        self._boxes: Optional[List[visual.Box]] = None

    @classmethod
    def capture(cls) -> "Scene":
        from rpa_engine.blocks.vision import ensure_dpi_aware, grab, screen_origin

        ensure_dpi_aware()
        img, scale = grab()
        wins: List[Dict[str, Any]] = []
        load: Callable[[int], List[Dict[str, Any]]] = lambda hwnd: []
        remote: Callable[[Dict[str, Any]], bool] = lambda w: False
        if platform.system() == "Windows":
            from . import picker_win

            wins, load, remote = picker_win.windows(), picker_win.snapshot, picker_win.is_remote
        scene = cls(img, scale, screen_origin(), wins, load, remote)
        # раскрытые меню и активное окно исчезнут, как только поверх появится окно выбора, — читаем их сразу
        if wins:
            scene.items(wins[0])
            pid = next((w["pid"] for w in wins if w["title"]), wins[0]["pid"])
            for w in [w for w in wins if w["pid"] == pid][:4]:
                scene.items(w)
        return scene

    def items(self, window: Dict[str, Any]) -> List[Dict[str, Any]]:
        hwnd = window["hwnd"]
        if hwnd not in self._items:
            try:
                self._items[hwnd] = [] if self._remote(window) else self._load(hwnd)
            except Exception as exc:
                log.warning("Элементы окна «%s» не прочитаны: %s", window.get("title"), exc)
                self._items[hwnd] = []
        return self._items[hwnd]

    def window_at(self, x: float, y: float) -> Optional[Dict[str, Any]]:
        return next((w for w in self.wins if w["rect"][0] <= x < w["rect"][2] and w["rect"][1] <= y < w["rect"][3]), None)

    def to_pixels(self, x: float, y: float) -> Tuple[float, float]:
        return (x - self.origin[0]) * self.scale, (y - self.origin[1]) * self.scale

    def to_screen(self, box: visual.Box) -> Tuple[int, int, int, int]:
        l, t, r, b = box
        ox, oy, k = *self.origin, self.scale
        return round(ox + l / k), round(oy + t / k), round(ox + r / k), round(oy + b / k)

    def hits(self, x: float, y: float, mode: str) -> List[Dict[str, Any]]:
        """Что под курсором, от мелкого к крупному. mode: auto — элементы, а где их нет — картинка; element; image."""
        w = self.window_at(x, y) if mode != "image" else None
        if w is not None:
            stack = [i for i in stack_at(self.items(w), x, y) if i["is_control"]]
            if stack and (mode == "element" or not wants_image(stack[0], w)):
                return [{"kind": "element", "rect": i["rect"], "item": i, "window": w,
                         "label": f"{short_role(i['control_type'])} «{(i['name'] or i['id'] or '')[:60]}»"} for i in stack]
            if mode == "element":
                return []
        if self._boxes is None:
            self._boxes = visual.boxes(self.img)
        px, py = self.to_pixels(x, y)
        return [{"kind": "image", "box": b, "rect": self.to_screen(b), "label": "картинка"}
                for b in visual.box_at(self._boxes, px, py)]

    def result(self, hit: Dict[str, Any], block: str) -> Dict[str, Any]:
        if hit["kind"] == "element":
            w = hit["window"]
            many = sum(1 for o in self.wins if o["pid"] == w["pid"] and o["title"]) > 1 and bool(w["title"])
            return element_result(hit["item"], self.items(w), w, block, many)
        return image_result(self.img, hit["box"], self.scale, self.origin, block)


# ================================================================ окна (Tk)
ACCENT, IMAGE_COLOR = "#f59e0b", "#db2777"


class Screen:
    """Окна выбора. Всё в одном потоке; методы возвращаются, когда пользователь закончил."""

    def __init__(self, root: Any = None) -> None:
        from rpa_engine.blocks.vision import ensure_dpi_aware

        ensure_dpi_aware()
        try:
            import tkinter as tk
        except ImportError:
            raise RuntimeError("Нет модуля tkinter: установите Python с tcl/tk или возьмите сборку GebRPA") from None
        self.tk = tk
        try:
            self.root = root or tk.Tk()
        except tk.TclError as exc:
            raise RuntimeError(f"Нет доступа к рабочему столу: {exc}") from None
        self.own = root is None
        if self.own:
            self.root.withdraw()

    def close(self) -> None:
        if self.own:
            self.root.destroy()

    # ---------- отсчёт ----------
    def countdown(self, text: str, seconds: int, alive: Callable[[], bool]) -> bool:
        """Плашка «экран замрёт через N с». False — пользователь отменил."""
        tk = self.tk
        top = tk.Toplevel(self.root)
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        frame = tk.Frame(top, bg="#0f172a", padx=16, pady=12)
        frame.pack()
        tk.Label(frame, text=text, bg="#0f172a", fg="white", justify="left", wraplength=420).grid(row=0, column=0, columnspan=4, sticky="w")
        left = tk.StringVar()
        tk.Label(frame, textvariable=left, bg="#0f172a", fg=ACCENT).grid(row=1, column=0, padx=(0, 12), pady=(8, 0), sticky="w")
        st: Dict[str, Any] = {"end": time.monotonic() + seconds, "ok": None, "check": 0.0}
        done = tk.BooleanVar(value=False)

        def finish(ok: bool) -> None:
            st["ok"] = ok
            done.set(True)

        def more() -> None:
            st["end"] = max(st["end"], time.monotonic()) + 10

        for i, (title, cmd) in enumerate((("Сейчас", lambda: finish(True)), ("+10 с", more), ("Отмена", lambda: finish(False))), 1):
            tk.Button(frame, text=title, command=cmd, takefocus=0).grid(row=1, column=i, padx=3, pady=(8, 0))
        top.update_idletasks()
        top.geometry(f"+{(top.winfo_screenwidth() - top.winfo_reqwidth()) // 2}+24")

        def tick() -> None:
            if st["ok"] is not None:
                return
            now = time.monotonic()
            if now - st["check"] > 1.5:
                st["check"] = now
                if not alive():
                    return finish(False)
            rest = st["end"] - now
            if rest <= 0:
                return finish(True)
            left.set(f"Экран замрёт через {int(rest) + 1} с")
            top.after(100, tick)

        top.after(10, tick)  # не сразу: wait_variable ждёт изменения и пропустит то, что случилось до него
        top.wait_variable(done)
        top.destroy()
        self.root.update()
        time.sleep(0.15)  # плашка не должна попасть на снимок
        return bool(st["ok"])

    # ---------- выбор ----------
    def choose(self, scene: Scene, mode: str = "auto") -> Optional[Dict[str, Any]]:
        """Показывает снимок на весь экран; возвращает выбранное или None (Esc)."""
        from PIL import ImageTk

        tk = self.tk
        ox, oy = scene.origin
        w, h = round(scene.img.width / scene.scale), round(scene.img.height / scene.scale)
        shown = scene.img if abs(scene.scale - 1) < 0.01 else scene.img.resize((w, h))
        top = tk.Toplevel(self.root)
        top.overrideredirect(True)
        top.geometry(f"{w}x{h}+{ox}+{oy}")
        top.attributes("-topmost", True)
        photo = ImageTk.PhotoImage(shown, master=top)
        cv = tk.Canvas(top, width=w, height=h, highlightthickness=0, cursor="crosshair")
        cv.pack()
        cv.create_image(0, 0, image=photo, anchor="nw")
        frame = cv.create_rectangle(0, 0, 0, 0, width=3, outline=ACCENT, state="hidden")
        tip_bg = cv.create_rectangle(0, 0, 0, 0, fill="#0f172a", outline="", state="hidden")
        tip = cv.create_text(0, 0, anchor="nw", fill="white", state="hidden")
        st: Dict[str, Any] = {"mode": mode, "hits": [], "level": 0, "pos": (0, 0), "down": None, "drag": None, "result": None}
        done = tk.BooleanVar(value=False)
        names = {"auto": "авто", "element": "только элементы", "image": "только картинка"}

        def help_text() -> str:
            return (f"Щелчок — выбрать · колёсико или ↑↓ — крупнее/мельче · потянуть мышью — своя область · "
                    f"Tab — режим: {names[st['mode']]} · Esc — отмена")

        head = cv.create_text(-ox + 16, -oy + 14, anchor="nw", fill="white", text=help_text())
        x0, y0, x1, y1 = cv.bbox(head)
        head_bg = cv.create_rectangle(x0 - 10, y0 - 7, x1 + 10, y1 + 7, fill="#0f172a", outline="")
        cv.tag_raise(head)

        def show(rect: Any, text: str, color: str) -> None:
            l, t, r, b = rect[0] - ox, rect[1] - oy, rect[2] - ox, rect[3] - oy
            cv.coords(frame, l, t, r, b)
            cv.itemconfigure(frame, outline=color, state="normal")
            cv.itemconfigure(tip, text=text, state="normal")
            cv.coords(tip, max(8, min(l, w - 320)) + 6, b + 10 if b + 34 < h else max(4, t - 26))
            bx = cv.bbox(tip)
            cv.coords(tip_bg, bx[0] - 6, bx[1] - 4, bx[2] + 6, bx[3] + 4)
            cv.itemconfigure(tip_bg, state="normal")
            cv.tag_raise(tip_bg)
            cv.tag_raise(tip)

        def redraw() -> None:
            if not st["hits"]:
                for i in (frame, tip, tip_bg):
                    cv.itemconfigure(i, state="hidden")
                return
            hit = st["hits"][st["level"]]
            show(hit["rect"], hit["label"], ACCENT if hit["kind"] == "element" else IMAGE_COLOR)

        def refresh() -> None:
            st["hits"], st["level"] = scene.hits(*st["pos"], st["mode"]), 0
            redraw()

        def move(e: Any) -> None:
            if st["down"] is not None:
                dx, dy = st["down"]
                if st["drag"] or abs(e.x - dx) > 6 or abs(e.y - dy) > 6:
                    st["drag"] = (min(dx, e.x) + ox, min(dy, e.y) + oy, max(dx, e.x) + ox, max(dy, e.y) + oy)
                    show(st["drag"], "своя область", IMAGE_COLOR)
                return
            pos = (e.x + ox, e.y + oy)
            if pos != st["pos"]:
                st["pos"] = pos
                refresh()

        def level(step: int) -> None:
            if st["hits"]:
                st["level"] = max(0, min(len(st["hits"]) - 1, st["level"] + step))
                redraw()

        def down(e: Any) -> None:
            st["down"], st["drag"] = (e.x, e.y), None

        def up(e: Any) -> None:
            drag, st["down"], st["drag"] = st["drag"], None, None
            if drag:
                if drag[2] - drag[0] < 8 or drag[3] - drag[1] < 8:
                    return refresh()
                (l, t), (r, b) = scene.to_pixels(*drag[:2]), scene.to_pixels(*drag[2:])
                st["result"] = {"kind": "image", "box": (round(l), round(t), round(r), round(b)), "rect": drag}
                return done.set(True)
            st["pos"] = (e.x + ox, e.y + oy)
            if not st["hits"]:
                refresh()
            if st["hits"]:
                st["result"] = st["hits"][st["level"]]
                done.set(True)

        def toggle(_: Any) -> str:
            order = list(names)
            st["mode"] = order[(order.index(st["mode"]) + 1) % 3]
            cv.itemconfigure(head, text=help_text())
            a, b, c, d = cv.bbox(head)
            cv.coords(head_bg, a - 10, b - 7, c + 10, d + 7)
            refresh()
            return "break"

        cv.bind("<Motion>", move)
        cv.bind("<B1-Motion>", move)
        cv.bind("<ButtonPress-1>", down)
        cv.bind("<ButtonRelease-1>", up)
        cv.bind("<MouseWheel>", lambda e: level(1 if e.delta > 0 else -1))
        for key, step in (("<Button-4>", 1), ("<Button-5>", -1), ("<Up>", 1), ("<Down>", -1)):
            top.bind(key, lambda e, s=step: level(s))
        top.bind("<Tab>", toggle)
        top.bind("<Escape>", lambda e: done.set(True))
        top.update()
        top.focus_force()
        limit = top.after(IDLE_SECONDS * 1000, lambda: done.set(True))  # отошли от компьютера — не держим экран
        top.wait_variable(done)
        top.after_cancel(limit)
        top.destroy()
        self.root.update()
        return st["result"]

    # ---------- подсветка найденного ----------
    def flash(self, rects: List[Tuple[int, int, int, int]], seconds: float = 2.0) -> None:
        tk, tops = self.tk, []
        for l, t, r, b in rects[:10]:
            for x, y, w, h in ((l - 3, t - 3, r - l + 6, 3), (l - 3, b, r - l + 6, 3), (l - 3, t, 3, b - t), (r, t, 3, b - t)):
                top = tk.Toplevel(self.root, bg=ACCENT)
                top.overrideredirect(True)
                top.attributes("-topmost", True)
                top.geometry(f"{max(1, int(w))}x{max(1, int(h))}+{int(x)}+{int(y)}")
                tops.append(top)
        done = tk.BooleanVar(value=False)
        self.root.after(int(seconds * 1000), lambda: done.set(True))
        self.root.wait_variable(done)
        for top in tops:
            top.destroy()
        self.root.update()


# ================================================================ проверка варианта на живом экране
def test_option(block: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """Ищет тем же кодом, что и робот. {count, rects, message}."""
    if block.startswith("desktop."):
        from rpa_engine.blocks.desktop import locate_all

        rects = [tuple(h["rect"]) for h in locate_all(str(params.get("selector") or ""))]
    else:
        from rpa_engine.blocks import vision

        if params.get("image"):
            hits = vision.locate_all(params["image"], params.get("region"), float(params.get("confidence") or 0.85))
        elif params.get("text"):
            words, _ = vision.ocr_words(params.get("region"), str(params.get("lang") or "rus+eng"))
            hits = []
            while len(hits) < 10:
                hit = vision.find_text(words, str(params["text"]), len(hits))
                if hit is None:
                    break
                hits.append(hit)
        else:
            reg = vision.parse_region(params.get("region"))
            hits = [{"x": reg[0], "y": reg[1], "width": reg[2], "height": reg[3]}] if reg else []
        rects = [(h["x"], h["y"], h["x"] + h["width"], h["y"] + h["height"]) for h in hits]
    n = len(rects)
    message = "Не найдено. Открыто ли нужное окно?" if not n else "Найдено ровно одно место" if n == 1 else \
        f"Найдено мест: {n}. Робот возьмёт первое — лучше выбрать другой вариант"
    return {"count": n, "rects": rects, "message": message}


# ================================================================ сессия с оркестратором
class PickSession:
    """screen и web передают, чтобы окна жили дольше одной сессии (свой компьютер); иначе — закрываются в конце."""

    def __init__(self, http: Any, sid: str, screen: Any = None, capture: Callable[[], Scene] = Scene.capture,
                 web: Any = None) -> None:
        self.http, self.sid, self._screen, self._web, self.capture = http, sid, screen, web, capture
        self.closed = False

    def sync(self, body: Dict[str, Any], wait: float = 0) -> List[Dict[str, Any]]:
        r = self.http.post(f"/api/picker/{self.sid}/sync", params={"wait": wait}, json=body)
        if r.status_code in (401, 403, 404):
            self.closed = True
            return []
        r.raise_for_status()
        data = r.json()
        self.closed = bool(data.get("closed"))
        return data.get("commands") or []

    def alive(self) -> bool:
        try:
            self.sync({})
        except Exception:
            pass  # короткий обрыв связи — не повод прерывать выбор
        return not self.closed

    def run(self) -> None:
        screen, web = self._screen, self._web
        try:
            job = self.http.get(f"/api/picker/{self.sid}/job").raise_for_status().json()
            if str(job["block"]).startswith("web."):
                if web is None:
                    from .picker_web import WebPicker

                    web = WebPicker()
                pick, test = (lambda j: self._pick_web(web, j)), (lambda c: self._test_web(web, c))
            else:
                screen = screen or Screen()
                pick, test = (lambda j: self._pick(screen, j)), (lambda c: self._test(screen, c))
            pick(job)
            idle = time.monotonic() + IDLE_SECONDS
            while not self.closed and time.monotonic() < idle:
                for cmd in self.sync({}, wait=2):
                    if cmd.get("action") == "repick":
                        pick({**job, **{k: cmd[k] for k in ("mode", "delay") if cmd.get(k) is not None}})
                    elif cmd.get("action") == "test":
                        test(cmd)
                    idle = time.monotonic() + IDLE_SECONDS
        except Exception as exc:
            log.warning("Выбор элемента: %s", exc)
            self._report({"state": "error", "error": str(exc)[:500]})
        finally:
            if screen is not None and self._screen is None:
                screen.close()
            if web is not None and self._web is None:
                web.close()

    def _pick_web(self, web: Any, job: Dict[str, Any]) -> None:
        self._report({"state": "picking"})
        try:
            result = web.pick(job, self.alive)
            self._report({"state": "picked", "result": result} if result else {"state": "cancelled"})
        except Exception as exc:
            log.warning("Выбор элемента: %s", exc)
            self._report({"state": "error", "error": str(exc)[:500]})

    def _test_web(self, web: Any, cmd: Dict[str, Any]) -> None:
        try:
            res = web.test(str((cmd.get("params") or {}).get("selector") or ""))
        except Exception as exc:
            res = {"count": 0, "message": str(exc)[:300]}
        self._report({"test": {"count": res["count"], "message": res["message"]}})

    def _report(self, body: Dict[str, Any]) -> None:
        try:
            self.sync(body)
        except Exception as exc:
            log.warning("Выбор элемента: нет связи с оркестратором (%s)", exc)

    def _pick(self, screen: Any, job: Dict[str, Any]) -> None:
        self._report({"state": "preparing"})
        ok = screen.countdown("Выбор элемента для робота. Перейдите в нужную программу и, если надо, раскройте меню или список.",
                              int(job.get("delay", 5)), self.alive)
        if not ok:
            return self._report({"state": "cancelled"})
        self._report({"state": "picking"})
        try:
            scene = self.capture()
            hit = screen.choose(scene, job.get("mode") or "auto")
            if hit is None:
                return self._report({"state": "cancelled"})
            self._report({"state": "picked", "result": scene.result(hit, job["block"])})
        except Exception as exc:
            log.warning("Выбор элемента: %s", exc)
            self._report({"state": "error", "error": str(exc)[:500]})

    def _test(self, screen: Any, cmd: Dict[str, Any]) -> None:
        if not screen.countdown("Проверка: покажите окно, в котором робот должен найти элемент.", int(cmd.get("delay", 3)), self.alive):
            return self._report({"test": {"count": 0, "message": "Проверка отменена"}})
        try:
            res = test_option(cmd["block"], cmd.get("params") or {})
        except Exception as exc:
            res = {"count": 0, "rects": [], "message": str(exc)[:300]}
        self._report({"test": {"count": res["count"], "message": res["message"]}})
        if res["rects"]:
            screen.flash(res["rects"])


# ================================================================ свой компьютер: python -m rpa_robot pick
def pair(server: str, code: str) -> Dict[str, str]:
    import httpx

    r = httpx.post(f"{server.rstrip('/')}/api/picker/pair", timeout=20,
                   json={"code": code, "host": socket.gethostname(), "os": platform.system().lower()})
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = f"HTTP {r.status_code}"
        raise RuntimeError(str(detail))
    return r.json()


def client(server: str, token: str) -> Any:
    import httpx

    return httpx.Client(base_url=server.rstrip("/"), headers={"Authorization": f"Bearer {token}"}, timeout=30)


def serve(http: Any, screen: Any = None, stop: Optional[Callable[[], bool]] = None, wait: float = 20) -> None:
    """Ждёт запросов «Указать на экране» от своего пользователя, пока не истечёт подключение."""
    from .picker_web import WebPicker

    web = WebPicker()  # один браузер на всё подключение: вход на портал сохраняется
    while not (stop and stop()):
        try:
            r = http.get("/api/picker/next", params={"wait": wait})
        except Exception as exc:
            log.warning("Нет связи с оркестратором (%s), повтор через 3 с", exc)
            time.sleep(3)
            continue
        if r.status_code == 401:
            raise RuntimeError("Подключение закончилось — получите новый код в дизайнере")
        if r.status_code == 200:
            PickSession(http, r.json()["id"], screen, web=web).run()
        elif r.status_code != 204:
            log.warning("Оркестратор ответил %s, повтор через 3 с", r.status_code)
            time.sleep(3)


def main(args: Any) -> int:
    if not args.code:
        return window(args.server)
    try:
        info = pair(args.server, args.code)
        print(f"Подключено: {info['user']}. Нажмите «🎯 Указать на экране» в дизайнере. Завершить — Ctrl+C.", flush=True)
        serve(client(args.server, info["token"]))
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


def window(server: str = "") -> int:
    """Небольшое окно: адрес, код, «Подключить» — так запускается сборка GebRPA Picker.exe."""
    import queue
    import threading

    from rpa_engine.blocks.vision import ensure_dpi_aware

    ensure_dpi_aware()
    import tkinter as tk

    from .picker_web import WebPicker

    web = WebPicker()
    root = tk.Tk()
    root.title("GebRPA — выбор элементов")
    root.resizable(False, False)
    box = tk.Frame(root, padx=18, pady=16)
    box.pack()
    addr, code, status = tk.StringVar(value=server or ""), tk.StringVar(), tk.StringVar(
        value="Код — в дизайнере: блок → «🎯 Указать на экране» → «Мой компьютер».")
    for i, (title, var) in enumerate((("Адрес GebRPA", addr), ("Код подключения", code))):
        tk.Label(box, text=title).grid(row=i, column=0, sticky="w", pady=4)
        tk.Entry(box, textvariable=var, width=36).grid(row=i, column=1, padx=(12, 0), pady=4)
    button = tk.Button(box, text="Подключить")
    button.grid(row=2, column=1, sticky="e", pady=(8, 4))
    tk.Label(box, textvariable=status, wraplength=400, justify="left").grid(row=3, column=0, columnspan=2, sticky="w")
    # сеть — в отдельном потоке, окна — только в главном: поток кладёт сюда номер сессии, главный её показывает
    events: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
    idle = threading.Event()
    idle.set()

    def listen(http: Any) -> None:
        while True:
            idle.wait()
            try:
                r = http.get("/api/picker/next", params={"wait": 20})
            except Exception:
                events.put(("status", "Нет связи с GebRPA, пробую ещё раз…"))
                time.sleep(3)
                continue
            if r.status_code == 401:
                return events.put(("end", "Подключение закончилось — получите новый код."))
            if r.status_code == 200:
                idle.clear()
                events.put(("pick", (http, r.json()["id"])))
            elif r.status_code == 204:
                events.put(("status", "Подключено. Окно можно свернуть и работать в дизайнере."))
            else:
                time.sleep(3)

    def connect() -> None:
        url = addr.get().strip()
        if url and "://" not in url:
            url = "https://" + url
        try:
            info = pair(url, code.get().strip())
        except Exception as exc:
            return status.set(f"Не получилось: {exc}")
        button.configure(state="disabled")
        status.set(f"Подключено: {info['user']}. Окно можно свернуть и работать в дизайнере.")
        threading.Thread(target=listen, args=(client(url, info["token"]),), daemon=True).start()

    def pump() -> None:
        try:
            kind, data = events.get_nowait()
        except queue.Empty:
            pass
        else:
            if kind == "pick":
                root.iconify()  # своё окно не должно закрывать нужную программу
                try:
                    PickSession(data[0], data[1], Screen(root), web=web).run()
                finally:
                    idle.set()
            else:
                status.set(data)
                if kind == "end":
                    button.configure(state="normal")
                    root.deiconify()
        root.after(150, pump)

    button.configure(command=connect)
    root.bind("<Return>", lambda e: connect() if str(button["state"]) == "normal" else None)
    pump()
    root.mainloop()
    web.close()
    return 0
