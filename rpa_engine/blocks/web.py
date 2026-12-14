"""Блоки веб-автоматизации на Playwright.

Селекторы — синтаксис Playwright: CSS (`#login`), XPath (`xpath=//button`),
по тексту (`text=Войти`), по роли (`role=button[name="Войти"]`).
Элемент во вложенном окне: `iframe[name="main"] |> #login` — сначала iframe, затем элемент в нём.
Набирать селектор не обязательно: кнопка «🎯 Указать на странице» в дизайнере подберёт его сама.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from ..context import Context
from ..registry import DIRECTIONS, MOUSE_BUTTON, Output, Param, block

P = Dict[str, Any]
CAT = "Web"

FRAME_SEP = " |> "

SELECTOR = Param("selector", "Селектор", required=True, picker="element",
                 help="CSS, xpath=..., text=..., role=button[name=\"...\"]")
TIMEOUT = Param("timeout", "Таймаут, сек", "number", default=30)


def _web(ctx: Context) -> Dict[str, Any]:
    web = ctx.resources.get("web")
    if not web:
        raise RuntimeError("Браузер не открыт: добавьте блок «Открыть браузер»")
    return web


def _page(ctx: Context) -> Any:
    return _web(ctx)["page"]


def find(page: Any, selector: str) -> Any:
    """Locator по селектору; части через « |> » — вложенные iframe."""
    *frames, last = str(selector).split(FRAME_SEP)
    for f in frames:
        page = page.frame_locator(f.strip())
    return page.locator(last.strip() if frames else last)


def launch_browser(pw: Any, kind: str = "chromium", headless: bool = False, args: Optional[List[str]] = None) -> Any:
    """Запуск браузера. Если Chromium от Playwright не установлен (сборка для Windows, закрытый контур) —
    берём Microsoft Edge или Chrome, которые уже есть на компьютере."""
    options: Dict[str, Any] = {"headless": headless, **({"args": args} if args and kind not in ("firefox", "webkit") else {})}
    if kind in ("chrome", "msedge"):
        return pw.chromium.launch(channel=kind, **options)
    try:
        return getattr(pw, kind).launch(**options)
    except Exception as exc:
        if kind != "chromium" or "Executable doesn't exist" not in str(exc):
            raise
        for channel in ("msedge", "chrome"):
            try:
                return pw.chromium.launch(channel=channel, **options)
            except Exception:
                continue
        raise


def _ms(p: P) -> float:
    return float(p.get("timeout") or 30) * 1000


def _is_timeout(exc: Exception) -> bool:
    return "Timeout" in type(exc).__name__ or "Timeout" in str(exc)[:200]


def _act(ctx: Context, p: P, action: str, fn: Any) -> Any:
    """Выполняет fn(selector, timeout_ms). Если элемент не найден и в процессе включено
    самовосстановление — подбирает новый селектор и повторяет действие."""
    from .. import healing

    timeout = float(p.get("timeout") or 30)
    if not healing.enabled(ctx):
        return fn(p["selector"], timeout * 1000)
    first = healing.heal_after(ctx, timeout)
    try:
        return fn(p["selector"], first * 1000)
    except Exception as exc:
        if not _is_timeout(exc):
            raise
        found = healing.heal_web(ctx, _page(ctx), p["selector"], action)
        if not found:
            if timeout > first:  # даём старому селектору оставшееся время
                return fn(p["selector"], (timeout - first) * 1000)
            raise
        new, reason = found
        result = fn(new, max(5.0, timeout - first) * 1000)
        ctx.report_selector_fix(ctx.current_node, p["selector"], new, reason)
        return result


@block(
    "web.open", "Открыть браузер", CAT,
    params=[
        Param("browser", "Браузер", "select", default="chromium",
              options=["chromium", "chrome", "msedge", "firefox", "webkit"]),
        Param("headless", "Без окна (headless)", "boolean", default=False),
        Param("url", "Адрес"),
    ],
)
def open_browser(ctx: Context, p: P) -> None:
    from playwright.sync_api import sync_playwright

    if ctx.resources.get("web"):
        raise RuntimeError("Браузер уже открыт")
    pw = sync_playwright().start()
    kind = p["browser"] or "chromium"
    try:
        browser = launch_browser(pw, kind, bool(p["headless"]))
    except Exception:
        pw.stop()
        raise
    from .. import recording

    context = browser.new_context(accept_downloads=True, **recording.browser_context_options(ctx))
    page = context.new_page()
    entry = {"pw": pw, "browser": browser, "context": context, "page": page}
    ctx.resources["web"] = entry

    def close() -> None:
        if ctx.resources.get("web") is not entry:
            return  # уже закрыт блоком «Закрыть браузер»
        ctx.resources.pop("web", None)
        try:
            recording.collect_browser(ctx, context)  # видео дописывается при закрытии контекста
            browser.close()
        finally:
            pw.stop()

    def screenshot_on_error() -> None:
        web = ctx.resources.get("web")
        if web:
            from .. import pii

            ctx.add_artifact("error.png", pii.screenshot(web["page"]))

    ctx.on_cleanup(close)
    ctx.resources.setdefault("_error_hooks", []).append(screenshot_on_error)
    if p.get("url"):
        page.goto(p["url"])


@block("web.goto", "Перейти по адресу", CAT, params=[Param("url", "Адрес", required=True), TIMEOUT])
def goto(ctx: Context, p: P) -> None:
    _page(ctx).goto(p["url"], timeout=_ms(p))


@block("web.click", "Клик", CAT,
       params=[SELECTOR, MOUSE_BUTTON, Param("double", "Двойной клик", "boolean", default=False), TIMEOUT])
def click(ctx: Context, p: P) -> None:
    def do(sel: str, ms: float) -> None:
        loc = find(_page(ctx), sel).first
        button = p["button"] or "left"
        loc.dblclick(button=button, timeout=ms) if p["double"] else loc.click(button=button, timeout=ms)
    _act(ctx, p, "click", do)


@block("web.hover", "Навести мышь", CAT, params=[SELECTOR, TIMEOUT],
       description="Чтобы открылось меню или подсказка, которые появляются при наведении.")
def hover(ctx: Context, p: P) -> None:
    _act(ctx, p, "hover", lambda sel, ms: find(_page(ctx), sel).first.hover(timeout=ms))


# Прокручиваем сам элемент, если в нём есть что прокручивать, иначе — ближайший прокручиваемый блок вокруг него.
_SCROLL_JS = """(el, a) => {
  const root = document.scrollingElement || document.documentElement;
  const horizontal = a.mode === 'left' || a.mode === 'right';
  const can = (e) => { if (e === root) return true;
    const s = getComputedStyle(e), o = horizontal ? s.overflowX : s.overflowY;
    return /(auto|scroll|overlay)/.test(o) && (horizontal ? e.scrollWidth > e.clientWidth : e.scrollHeight > e.clientHeight); };
  let box = el || root;
  while (box && !can(box)) box = box.parentElement;
  box = box || root;
  const page = box === root;
  const h = page ? window.innerHeight : box.clientHeight, w = page ? window.innerWidth : box.clientWidth;
  const step = a.amount || Math.round((horizontal ? w : h) * 0.8);
  const go = (o) => box.scrollTo(Object.assign({behavior: 'instant'}, o));
  if (a.mode === 'top') go({top: 0});
  else if (a.mode === 'bottom') go({top: box.scrollHeight});
  else go({top: box.scrollTop + (a.mode === 'down' ? step : a.mode === 'up' ? -step : 0),
           left: box.scrollLeft + (a.mode === 'right' ? step : a.mode === 'left' ? -step : 0)});
  return {height: box.scrollHeight, top: box.scrollTop};
}"""


@block("web.scroll", "Прокрутить", CAT,
       params=[Param("mode", "Куда", "select", default="down", options=["down", "up", "bottom", "top", "element", "load_all", "right", "left"],
                     labels={**DIRECTIONS, "bottom": "в самый низ", "top": "в самый верх", "element": "до элемента",
                             "load_all": "вниз, пока подгружаются данные"}),
               Param("selector", "Селектор", picker="element",
                     help="Для «до элемента» — сам элемент. Иначе — список или окно с прокруткой; пусто — вся страница"),
               Param("amount", "На сколько, пикселей", "number", help="Пусто — почти на целый экран"),
               Param("times", "Сколько раз", "number", help="Пусто — один раз; для «пока подгружаются данные» — не больше 50 подгрузок"),
               TIMEOUT],
       description="Прокрутка (скролл) страницы или списка внутри неё, в том числе бесконечной ленты.")
def scroll(ctx: Context, p: P) -> None:
    page, mode = _page(ctx), p["mode"] or "down"
    if mode == "element":
        if not p["selector"]:
            raise ValueError("укажите селектор элемента, до которого прокрутить")
        _act(ctx, p, "scroll", lambda sel, ms: find(page, sel).first.scroll_into_view_if_needed(timeout=ms))
        return
    if p["selector"]:
        box = _act(ctx, p, "scroll", lambda sel, ms: (find(page, sel).first.wait_for(state="attached", timeout=ms), sel)[1])

    def step(where: str) -> Dict[str, Any]:
        args = {"mode": where, "amount": float(p["amount"] or 0)}
        if p["selector"]:
            return find(page, box).first.evaluate(_SCROLL_JS, args)
        return page.evaluate(f"(a) => ({_SCROLL_JS})(null, a)", args)

    times = max(1, int(p["times"] or 1))
    if mode != "load_all":
        for i in range(times):
            ctx.check_cancel()
            if i:
                page.wait_for_timeout(150)
            step(mode)
        return
    limit = int(p["times"] or 50)
    height = step("bottom")["height"]
    for i in range(limit):
        waited = 0
        while waited < 3000:  # новые данные приходят не сразу: ждём до 3 секунд
            ctx.check_cancel()
            page.wait_for_timeout(250)
            waited += 250
            new = step("bottom")["height"]
            if new > height:
                height = new
                break
        else:
            ctx.log(f"Прокручено до конца, подгрузок: {i}")
            return
    ctx.log(f"Остановились после {limit} подгрузок — данные могли загрузиться не все", "warning")


@block("web.fill", "Ввести текст", CAT,
       params=[SELECTOR, Param("value", "Текст"), TIMEOUT],
       description="Очищает поле и вводит текст.")
def fill(ctx: Context, p: P) -> None:
    value = "" if p["value"] is None else str(p["value"])
    _act(ctx, p, "fill", lambda sel, ms: find(_page(ctx), sel).first.fill(value, timeout=ms))


@block("web.press", "Нажать клавишу", CAT,
       params=[Param("key", "Клавиша", required=True, default="Enter", help="Enter, Tab, Control+A ..."),
               Param("selector", "Селектор", picker="element", help="Пусто = активный элемент"), TIMEOUT])
def press(ctx: Context, p: P) -> None:
    page = _page(ctx)
    if p.get("selector"):
        _act(ctx, p, "press", lambda sel, ms: find(page, sel).first.press(p["key"], timeout=ms))
    else:
        page.keyboard.press(p["key"])


@block("web.select", "Выбрать в списке", CAT,
       params=[SELECTOR, Param("value", "Значение или текст", required=True), TIMEOUT])
def select(ctx: Context, p: P) -> None:
    def do(sel: str, ms: float) -> None:
        loc = find(_page(ctx), sel).first
        loc.wait_for(timeout=ms)
        try:
            loc.select_option(value=str(p["value"]), timeout=ms)
        except Exception:
            loc.select_option(label=str(p["value"]), timeout=ms)
    _act(ctx, p, "select", do)


@block("web.get_text", "Получить текст", CAT,
       params=[SELECTOR, Param("result", "Записать в", "variable", required=True, default="text"), TIMEOUT])
def get_text(ctx: Context, p: P) -> None:
    ctx.vars[p["result"]] = _act(ctx, p, "read", lambda sel, ms: find(_page(ctx), sel).first.inner_text(timeout=ms))


@block("web.get_value", "Получить значение поля", CAT,
       params=[SELECTOR, Param("result", "Записать в", "variable", required=True, default="value"), TIMEOUT])
def get_value(ctx: Context, p: P) -> None:
    ctx.vars[p["result"]] = _act(ctx, p, "read", lambda sel, ms: find(_page(ctx), sel).first.input_value(timeout=ms))


@block("web.get_attribute", "Получить атрибут", CAT,
       params=[SELECTOR, Param("attribute", "Атрибут", required=True, default="href"),
               Param("result", "Записать в", "variable", required=True, default="value"), TIMEOUT])
def get_attribute(ctx: Context, p: P) -> None:
    ctx.vars[p["result"]] = _act(ctx, p, "read", lambda sel, ms: find(_page(ctx), sel).first.get_attribute(
        p["attribute"], timeout=ms))


@block("web.wait", "Ждать элемент", CAT,
       params=[SELECTOR, Param("state", "Состояние", "select", default="visible",
                               options=["visible", "hidden", "attached", "detached"]), TIMEOUT])
def wait(ctx: Context, p: P) -> None:
    state = p["state"] or "visible"
    if state in ("hidden", "detached"):  # ждём исчезновения — восстанавливать нечего
        find(_page(ctx), p["selector"]).first.wait_for(state=state, timeout=_ms(p))
    else:
        _act(ctx, p, "wait", lambda sel, ms: find(_page(ctx), sel).first.wait_for(state=state, timeout=ms))


@block("web.exists", "Элемент есть?", CAT,
       params=[SELECTOR, Param("timeout", "Ждать, сек", "number", default=3)],
       outputs=[Output("true", "Да"), Output("false", "Нет")])
def exists(ctx: Context, p: P) -> str:
    try:
        find(_page(ctx), p["selector"]).first.wait_for(state="visible", timeout=_ms(p))
        return "true"
    except Exception as exc:
        if "Timeout" in type(exc).__name__ or "Timeout" in str(exc):
            return "false"
        raise


@block("web.extract_table", "Извлечь таблицу", CAT,
       params=[Param("selector", "Селектор таблицы", required=True, picker="element", default="table"),
               Param("result", "Записать в", "variable", required=True, default="rows"), TIMEOUT],
       description="HTML-таблица в список словарей; ключи — заголовки th (или первая строка).")
def extract_table(ctx: Context, p: P) -> None:
    loc = find(_page(ctx), _act(ctx, p, "table", lambda sel, ms: (
        find(_page(ctx), sel).first.wait_for(timeout=ms), sel)[1])).first
    ctx.vars[p["result"]] = loc.evaluate(
        """t => {
            const rows = Array.from(t.querySelectorAll('tr'));
            if (!rows.length) return [];
            let head = Array.from(rows[0].querySelectorAll('th'));
            let start = 1;
            if (!head.length) head = Array.from(rows[0].querySelectorAll('td'));
            const keys = head.map((c, i) => c.innerText.trim() || ('col' + (i + 1)));
            return rows.slice(start).map(r => {
                const cells = Array.from(r.querySelectorAll('td,th'));
                const o = {};
                keys.forEach((k, i) => { o[k] = cells[i] ? cells[i].innerText.trim() : null; });
                return o;
            }).filter(o => Object.values(o).some(v => v !== null && v !== ''));
        }"""
    )


@block("web.evaluate", "Выполнить JavaScript", CAT,
       params=[Param("script", "Скрипт", "text", required=True, default="() => document.title"),
               Param("result", "Записать в", "variable", default="value")])
def evaluate(ctx: Context, p: P) -> None:
    value = _page(ctx).evaluate(p["script"])
    if p.get("result"):
        ctx.vars[p["result"]] = value


@block("web.download", "Скачать файл", CAT,
       params=[Param("selector", "Кнопка/ссылка скачивания", required=True, picker="element"),
               Param("folder", "Папка", required=True),
               Param("result", "Путь к файлу в", "variable", default="downloaded"), TIMEOUT])
def download(ctx: Context, p: P) -> None:
    page = _page(ctx)
    with page.expect_download(timeout=_ms(p)) as info:
        find(page, p["selector"]).first.click(timeout=_ms(p))
    d = info.value
    folder = os.path.expanduser(p["folder"])
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, d.suggested_filename)
    d.save_as(path)
    if p.get("result"):
        ctx.vars[p["result"]] = path


@block("web.upload", "Загрузить файл", CAT,
       params=[Param("selector", "Поле input[type=file]", required=True, picker="element"),
               Param("files", "Файл(ы)", required=True, help="Путь или {{ список путей }}"), TIMEOUT])
def upload(ctx: Context, p: P) -> None:
    _act(ctx, p, "upload", lambda sel, ms: find(_page(ctx), sel).first.set_input_files(p["files"], timeout=ms))


@block("web.screenshot", "Скриншот", CAT,
       params=[Param("path", "Файл", help="Пусто = приложить к журналу запуска")])
def screenshot(ctx: Context, p: P) -> None:
    page = _page(ctx)
    if p.get("path"):
        page.screenshot(path=os.path.expanduser(p["path"]), full_page=True)
    else:
        from .. import pii

        ctx.add_artifact("screenshot.png", pii.screenshot(page))


@block("web.close", "Закрыть браузер", CAT)
def close(ctx: Context, p: P) -> None:
    web = ctx.resources.pop("web", None)
    if web:
        from .. import recording

        try:
            recording.collect_browser(ctx, web["context"])
            web["browser"].close()
        finally:
            web["pw"].stop()
