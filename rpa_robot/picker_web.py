"""Выбор элемента на странице: браузер открывает нужный адрес, элемент под курсором подсвечивается, щелчок — выбор.

Кандидатов предлагает скрипт в странице, а уникальность проверяет сам Playwright, тем же движком, что и робот:
вариант попадает в список, только если он действительно находит выбранный элемент. Страница щелчка не получает.
Значения полей не читаются. Браузер остаётся открытым между выборами — входить на портал заново не нужно.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from rpa_engine.blocks.web import FRAME_SEP, find, launch_browser

PICK_JS = r"""
(() => {
  if (window.__gebrpaSet || !document) return;
  let active = false, block = '', el = null, chain = [], level = 0, swallow = 0;
  const top = window === window.parent;
  const css = (s) => CSS.escape(s);
  const q = (s) => '"' + s.replace(/\\/g, '\\\\').replace(/"/g, '\\"') + '"';
  const norm = (s) => (s || '').trim().replace(/\s+/g, ' ');
  const volatile = (id) => /\d{4,}|^\d|[0-9a-f]{8}-|^:|:$|^(ember|ext-gen|yui_|react-|radix-|mui-|headlessui)/i.test(id) || /^[a-z]*[_-]?[0-9a-f]{8,}$/i.test(id);
  const ROLE = {A: 'link', BUTTON: 'button', SELECT: 'combobox', TEXTAREA: 'textbox', H1: 'heading', H2: 'heading', H3: 'heading', IMG: 'img', TABLE: 'table'};
  const IROLE = {checkbox: 'checkbox', radio: 'radio', button: 'button', submit: 'button', reset: 'button', image: 'button', search: 'searchbox', number: 'spinbutton', range: 'slider', file: '', password: '', hidden: ''};
  const role = (e) => e.getAttribute('role') || (e.tagName === 'INPUT' ? (IROLE[e.type] ?? 'textbox') : e.tagName === 'A' && !e.hasAttribute('href') ? '' : ROLE[e.tagName]) || '';
  const field = (e) => /^(INPUT|SELECT|TEXTAREA)$/.test(e.tagName);
  const button = (e) => e.tagName === 'INPUT' && /^(button|submit|reset)$/.test(e.type);
  const label = (e) => norm(e.getAttribute('aria-label')) || (e.labels && e.labels[0] ? norm(e.labels[0].innerText) : '');
  const name = (e) => label(e) || (button(e) ? norm(e.value) : field(e) ? '' : norm(e.innerText)) || norm(e.getAttribute('alt')) || norm(e.getAttribute('title')) || norm(e.getAttribute('placeholder'));
  const path = (e) => {
    const parts = [];
    for (; e && e.nodeType === 1 && e !== document.body; e = e.parentElement) {
      if (parts.length && e.id && !volatile(e.id)) { parts.unshift('#' + css(e.id)); return parts.join(' > '); }
      const same = e.parentElement ? [...e.parentElement.children].filter((c) => c.tagName === e.tagName) : [e];
      parts.unshift(e.tagName.toLowerCase() + (same.length > 1 ? `:nth-of-type(${same.indexOf(e) + 1})` : ''));
    }
    return parts.join(' > ');
  };
  const candidates = (e) => {
    const out = [], tag = e.tagName.toLowerCase();
    const add = (selector, score, note) => { if (!out.some((o) => o.selector === selector)) out.push({selector, score, note}); };
    for (const a of ['data-testid', 'data-test', 'data-qa', 'data-test-id', 'data-cy'])
      if (e.getAttribute(a)) add(`[${a}=${q(e.getAttribute(a))}]`, 95, 'метка разработчиков страницы');
    if (e.id && !volatile(e.id)) add('#' + css(e.id), 92, 'постоянный id');
    const nm = e.getAttribute('name');
    if (nm && !volatile(nm)) {
      const val = e.tagName === 'INPUT' && e.type === 'radio' ? `[value=${q(e.getAttribute('value') || '')}]` : '';
      add(`${tag}[name=${q(nm)}]${val}`, 88, 'имя поля формы');
    }
    const r = role(e), n = name(e);
    if (n && n.length <= 80) {
      const what = field(e) && !button(e) ? `по подписи «${n}»` : `по надписи «${n}»`;
      if (/\d/.test(n) && /[^\d\W]|[а-яё]/i.test(n)) {
        const re = '/^' + n.split(/\d+/).map((s) => s.replace(/[.*+?^${}()|[\]\\\/]/g, '\\$&')).join('\\d+') + '$/';
        if (r) add(`role=${r}[name=${re}]`, 70, what + ' без учёта цифр');
        if (r) add(`role=${r}[name=${q(n)}]`, 45, what + '; цифры в ней могут измениться');
      } else if (r) add(`role=${r}[name=${q(n)}]`, 85, what);
      if (!field(e) && e.children.length === 0 && n === norm(e.innerText)) add(`${tag}:text-is(${q(n)})`, /\d/.test(n) ? 40 : 65, what);
    }
    if (e.getAttribute('aria-label')) add(`${tag}[aria-label=${q(e.getAttribute('aria-label'))}]`, 78, 'подпись для экранных дикторов');
    if (e.getAttribute('placeholder')) add(`${tag}[placeholder=${q(e.getAttribute('placeholder'))}]`, 74, 'подсказка внутри поля');
    const href = e.tagName === 'A' && e.getAttribute('href');
    if (href && href.length < 120 && !/^(#|javascript)/i.test(href) && !/\d{4,}/.test(href)) add(`a[href=${q(href)}]`, 60, 'адрес ссылки');
    if (e.tagName === 'INPUT' && e.type) add(`input[type=${q(e.type)}]`, 55, 'тип поля');
    if (tag === 'table') add('table', 50, 'таблица на странице');
    const cls = [...e.classList].filter((c) => !/\d{2,}|^(active|hover|focus|selected|open|disabled)$/i.test(c) && c.length > 2 && !/[A-Za-z0-9]{6,}[_-][A-Za-z0-9]{5,}$/.test(c)).slice(0, 2);
    if (cls.length) add(tag + cls.map((c) => '.' + css(c)).join(''), 42, 'оформление элемента');
    add(path(e), 25, 'место на странице: сломается при изменении вёрстки');
    const scopes = [];
    for (let p = e.parentElement; p && p !== document.body && scopes.length < 5; p = p.parentElement) {
      if (p.tagName === 'TR' || p.getAttribute('role') === 'row') {
        const cell = [...p.children].map((c) => c.contains(e) ? '' : norm(c.innerText)).find((t) => t.length > 2 && t.length < 60 && /[a-zа-яё]{3}/i.test(t))
          || [...p.children].map((c) => c.contains(e) ? '' : norm(c.innerText)).find((t) => t && t.length < 60);
        if (cell) scopes.push({selector: `${p.tagName.toLowerCase()}:has-text(${q(cell)})`, note: `в строке «${cell}»`});
      } else if (p.getAttribute('data-testid')) scopes.push({selector: `[data-testid=${q(p.getAttribute('data-testid'))}]`, note: 'внутри своего блока'});
      else if (p.id && !volatile(p.id)) scopes.push({selector: '#' + css(p.id), note: 'внутри своего блока'});
      else if (p.tagName === 'DIALOG' || p.getAttribute('role') === 'dialog') scopes.push({selector: 'role=dialog', note: 'в открытом окне'});
      else if (p.tagName === 'FIELDSET' && p.querySelector('legend')) { const t = norm(p.querySelector('legend').innerText); if (t) scopes.push({selector: `fieldset:has(legend:text-is(${q(t)}))`, note: `в группе «${t}»`}); }
    }
    return {candidates: out, scopes};
  };
  window.__gebrpaDescribe = (e) => { window.__gebrpaTarget = e; return candidates(e); };

  // ---------- подсветка: свой слой, стили страницы его не трогают
  const host = document.createElement('gebrpa-picker');
  host.style.cssText = 'all:initial;position:fixed;inset:0;z-index:2147483647;pointer-events:none';
  const root = host.attachShadow({mode: 'closed'});
  const div = (style, text) => { const d = document.createElement('div'); d.style.cssText = style; if (text) d.textContent = text; root.appendChild(d); return d; };
  const frame = div('position:fixed;display:none;border:3px solid #f59e0b;border-radius:3px;box-sizing:border-box');
  const tip = div('position:fixed;display:none;background:#0f172a;color:#fff;font:13px/1.4 system-ui,sans-serif;padding:3px 8px;border-radius:4px;max-width:420px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis');
  let bar, text, btn;
  if (top) {
    bar = div('position:fixed;bottom:14px;left:50%;transform:translateX(-50%);display:none;align-items:center;gap:12px;background:#0f172a;color:#fff;font:14px/1.4 system-ui,sans-serif;padding:9px 14px;border-radius:8px;box-shadow:0 6px 24px rgba(0,0,0,.35);pointer-events:auto');
    text = document.createElement('span');
    btn = document.createElement('button');
    btn.style.cssText = 'font:inherit;border:0;border-radius:6px;padding:5px 12px;background:#f59e0b;color:#0f172a;cursor:pointer;white-space:nowrap';
    const flip = document.createElement('button');  // плашка не должна мешать выбрать то, что под ней
    flip.textContent = '⇅';
    flip.title = 'Передвинуть плашку';
    flip.style.cssText = 'font:inherit;border:0;background:none;color:#fff;cursor:pointer;padding:4px';
    flip.addEventListener('click', () => { const up = bar.style.top === '14px'; bar.style.top = up ? 'auto' : '14px'; bar.style.bottom = up ? '14px' : 'auto'; });
    bar.append(text, btn, flip);
    btn.addEventListener('click', () => window.__gebrpa({type: 'mode', active: !active}));
  }
  const mount = () => { if (!host.isConnected && document.documentElement) document.documentElement.appendChild(host); };
  const draw = () => {
    const e = chain[level];
    if (!active || !e || !e.isConnected) { frame.style.display = tip.style.display = 'none'; return; }
    const r = e.getBoundingClientRect();
    Object.assign(frame.style, {display: 'block', left: r.left - 3 + 'px', top: r.top - 3 + 'px', width: r.width + 6 + 'px', height: r.height + 6 + 'px'});
    tip.textContent = (role(e) || e.tagName.toLowerCase()) + (name(e) ? ' «' + name(e).slice(0, 60) + '»' : '');
    Object.assign(tip.style, {display: 'block', left: Math.max(4, r.left) + 'px', top: (r.bottom + 34 < innerHeight ? r.bottom + 7 : Math.max(4, r.top - 32)) + 'px'});
  };
  const parent = (e) => e.parentElement || (e.getRootNode() instanceof ShadowRoot ? e.getRootNode().host : null);
  const aim = (e) => {
    if (e === el) return;
    el = e; chain = []; level = 0;
    for (let p = e; p && p !== document.documentElement; p = parent(p)) chain.push(p);
    const want = block === 'web.extract_table' ? (p) => p.tagName === 'TABLE'
      : block === 'web.upload' ? (p) => p.tagName === 'INPUT' && p.type === 'file'
      : /get_text|wait|exists/.test(block) ? () => false
      : (p) => /^(BUTTON|A|INPUT|SELECT|TEXTAREA)$/.test(p.tagName) || /^(button|link|tab|menuitem|option|checkbox|radio|switch)$/.test(p.getAttribute('role') || '');
    const i = chain.findIndex(want);  // значок внутри кнопки → сама кнопка
    if (i >= 0 && i < 8) level = i;
    draw();
  };
  const choose = () => {
    let e = chain[level];
    if (!e) return;
    if (block === 'web.upload' && !(e.tagName === 'INPUT' && e.type === 'file')) {  // настоящее поле файла обычно спрятано рядом с кнопкой
      for (const p of chain.slice(0, 6)) { const f = p.querySelector && p.querySelector('input[type=file]'); if (f) { e = f; break; } }
    }
    const d = window.__gebrpaDescribe(e);
    window.__gebrpa({type: 'pick', title: ((role(e) || e.tagName.toLowerCase()) + ' «' + (name(e) || 'без подписи').slice(0, 80) + '»'), ...d});
  };
  const own = (ev) => ev.composedPath().includes(host);
  const stop = (ev) => { ev.preventDefault(); ev.stopImmediatePropagation(); };
  addEventListener('pointermove', (ev) => { if (active && !own(ev)) aim(ev.composedPath()[0]); }, true);
  addEventListener('pointerdown', (ev) => {
    if (!active || own(ev)) return;
    stop(ev); swallow = Date.now() + 700;
    if (ev.button === 0) { aim(ev.composedPath()[0]); choose(); }
  }, true);
  for (const t of ['mousedown', 'mouseup', 'pointerup', 'click', 'dblclick', 'contextmenu', 'touchstart', 'touchend'])
    addEventListener(t, (ev) => { if (!own(ev) && (active || Date.now() < swallow)) stop(ev); }, true);
  addEventListener('keydown', (ev) => {
    if (!active) return;
    if (ev.key === 'Escape') { stop(ev); window.__gebrpa({type: 'cancel'}); }
    else if (ev.key === 'ArrowUp' || ev.key === 'ArrowDown') { stop(ev); level = Math.max(0, Math.min(chain.length - 1, level + (ev.key === 'ArrowUp' ? 1 : -1))); draw(); }
  }, true);
  addEventListener('scroll', draw, true);
  document.addEventListener('mouseleave', () => { el = null; chain = []; draw(); });

  window.__gebrpaSet = (s) => {
    active = !!s.active; block = s.block || '';
    el = null; chain = []; level = 0;
    mount(); draw();
    if (!bar) return;
    bar.style.display = s.shown ? 'flex' : 'none';
    text.textContent = active ? 'Щёлкните нужный элемент. ↑ ↓ — крупнее или мельче, Esc — отмена' : 'Войдите и откройте нужную страницу, затем нажмите';
    btn.textContent = active ? 'Поработать со страницей' : '🎯 Выбрать элемент';
  };
  window.__gebrpaFlash = (els) => els.slice(0, 10).forEach((e, i) => {
    if (!i) e.scrollIntoView({block: 'center'});
    const r = e.getBoundingClientRect();
    mount();
    const d = div(`position:fixed;border:4px solid #f59e0b;border-radius:4px;box-sizing:border-box;left:${r.left - 4}px;top:${r.top - 4}px;width:${r.width + 8}px;height:${r.height + 8}px`);
    setTimeout(() => d.remove(), 2500);
  });
  const hello = () => window.__gebrpa({type: 'hello'}).then((s) => window.__gebrpaSet(s)).catch(() => {});
  document.readyState === 'loading' ? addEventListener('DOMContentLoaded', hello) : hello();
})();
"""

_POSITION = "els => [els.length, els.indexOf(window.__gebrpaTarget)]"


def options(scope: Any, described: Dict[str, Any], limit: int = 5) -> List[Dict[str, Any]]:
    """Проверяет кандидатов движком Playwright; неоднозначные уточняет контейнером или номером."""
    def position(sel: str) -> Tuple[int, int]:
        try:
            n, i = scope.locator(sel).evaluate_all(_POSITION)
            return n, i
        except Exception:
            return 0, -1  # движок не понял селектор — вариант не годится

    out: List[Dict[str, Any]] = []
    for c in described["candidates"]:
        n, i = position(c["selector"])
        if i < 0:
            continue
        if n == 1:
            out.append({**c, "count": 1})
            continue
        for s in described["scopes"]:
            sel = f"{s['selector']} >> {c['selector']}"
            if position(sel) == (1, 0):
                out.append({"selector": sel, "score": max(20, c["score"] - 8), "note": f"{c['note']}, {s['note']}", "count": 1})
                break
        else:
            out.append({"selector": f"{c['selector']} >> nth={i}", "score": max(10, c["score"] - 50), "count": n,
                        "note": f"{c['note']}; таких {n}, берётся {i + 1}-й по порядку"})
    out.sort(key=lambda o: -o["score"])
    return out[:limit]


def frame_path(frame: Any) -> str:
    """Путь до вложенного окна (iframe): «iframe[name="main"] |> »; для самой страницы — пусто."""
    prefix = ""
    while frame.parent_frame is not None:
        handle, outer = frame.frame_element(), frame.parent_frame
        described = handle.evaluate("e => window.__gebrpaDescribe(e)")
        best = options(outer, described, 1)
        if not best:
            raise RuntimeError("Не удалось определить вложенное окно (iframe) страницы")
        prefix = best[0]["selector"] + FRAME_SEP + prefix
        frame = outer
    return prefix


class WebPicker:
    """Окно браузера для выбора. Живёт между сессиями, пока его не закроют."""

    def __init__(self, headless: bool = False) -> None:
        self.headless = headless
        self.pw = self.browser = self.context = None
        self.state: Dict[str, Any] = {"active": False, "shown": False, "block": ""}
        self.events: List[Tuple[Any, Dict[str, Any]]] = []
        self.url = ""

    # ---------- браузер ----------
    def _page(self) -> Any:
        pages = [p for p in self.context.pages if not p.is_closed()] if self.context else []
        return pages[-1] if pages else None

    def open(self, url: str, kind: str = "chromium") -> bool:
        """True — браузер уже был открыт на этом адресе, можно выбирать сразу."""
        page = None
        try:
            page = self._page()
            if page is not None:
                page.evaluate("1")  # окно могли закрыть, пока мы ждали
        except Exception:
            page = None
        if page is not None and (not url or url == self.url):
            return True
        if page is None:
            self.close()
            from playwright.sync_api import sync_playwright

            self.pw = sync_playwright().start()
            try:
                self.browser = launch_browser(self.pw, kind, self.headless, ["--start-maximized"])
                self.context = self.browser.new_context(**({} if self.headless else {"no_viewport": True}))
                self.context.expose_binding("__gebrpa", self._on_event)
                self.context.add_init_script(PICK_JS)
                page = self.context.new_page()
            except Exception:
                self.close()
                raise
        self.url = url
        if url:
            try:
                page.goto(url, wait_until="domcontentloaded")
            except Exception as exc:
                if "ERR_ABORTED" not in str(exc):  # вместо страницы началась загрузка файла — не ошибка
                    raise RuntimeError(f"Страница не открылась: {str(exc).splitlines()[0][:200]}") from None
        return False

    def close(self) -> None:
        for obj, method in ((self.browser, "close"), (self.pw, "stop")):
            try:
                if obj is not None:
                    getattr(obj, method)()
            except Exception:
                pass
        self.pw = self.browser = self.context = None

    def _on_event(self, source: Dict[str, Any], event: Dict[str, Any]) -> Dict[str, Any]:
        if event.get("type") != "hello":
            self.events.append((source["frame"], event))
        return self.state

    def _broadcast(self, **state: Any) -> None:
        self.state = {**self.state, **state}
        for page in self.context.pages:
            for frame in page.frames:
                try:
                    frame.evaluate("s => window.__gebrpaSet && window.__gebrpaSet(s)", self.state)
                except Exception:
                    pass  # кадр как раз перезагружается — спросит состояние сам

    # ---------- выбор ----------
    def pick(self, job: Dict[str, Any], alive: Callable[[], bool], timeout: float = 900) -> Optional[Dict[str, Any]]:
        ready = self.open(job.get("url") or "", job.get("browser") or "chromium")
        self.events.clear()
        page = self._page()
        page.bring_to_front()
        self._broadcast(active=ready, shown=True, block=job["block"])
        end, check = time.monotonic() + timeout, time.monotonic()
        try:
            while time.monotonic() < end:
                page = self._page()
                if page is None:
                    return None  # закрыли браузер
                try:
                    page.wait_for_timeout(100)
                except Exception:
                    continue
                while self.events:
                    frame, ev = self.events.pop(0)
                    if ev["type"] == "cancel":
                        return None
                    if ev["type"] == "mode":
                        self._broadcast(active=bool(ev["active"]))
                    elif ev["type"] == "pick":
                        prefix = frame_path(frame)
                        found = options(frame, ev)
                        if not found:
                            raise RuntimeError("Элемент исчез со страницы — укажите его ещё раз")
                        return {"kind": "element", "title": ev["title"][:200], "window": page.title()[:200], "options": [
                            {"block": job["block"], "params": {"selector": prefix + o["selector"]}, "text": prefix + o["selector"],
                             "score": o["score"], "count": o["count"], "note": o["note"]} for o in found]}
                if time.monotonic() - check > 1.5:
                    check = time.monotonic()
                    if not alive():
                        return None
            return None
        finally:
            if self.context is not None:
                self._broadcast(active=False, shown=False)

    def test(self, selector: str) -> Dict[str, Any]:
        page = self._page()
        if page is None:
            return {"count": 0, "rects": [], "message": "Браузер закрыт — укажите элемент заново"}
        loc = find(page, selector)
        n = loc.count()
        if n:
            page.bring_to_front()
            loc.evaluate_all("els => window.__gebrpaFlash(els)")
        return {"count": n, "rects": [], "message": "Не найдено на открытой странице" if not n else
                "Найдено ровно одно место" if n == 1 else f"Найдено мест: {n}. Робот возьмёт первое — лучше выбрать другой вариант"}
