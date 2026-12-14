"""Политика личных роботов: что роботу, который собрал сам сотрудник, можно на его компьютере.

Одни и те же правила работают в двух местах:
  • assess(definition, rules) — на сервере до публикации: «светофор» риска и список нарушений;
  • Guard(rules) — на компьютере сотрудника перед каждым блоком, уже с вычисленными параметрами: адрес или папка,
    собранные выражением на ходу, проверяются так же, как написанные явно.

Светофор:
  green  — файлы, Excel, чтение, расчёты: можно запускать сразу после автопроверки;
  yellow — отправка наружу, удаление, персональные данные: нужно согласование;
  red    — код, платежи, запись в учётные системы и базы: только если администратор явно разрешил блок (allow),
           и тогда тоже через согласование.

Правила (все поля необязательны):
  deny         ["email.*"]          блоки, запрещённые всегда
  allow        ["db.execute"]       «красные» блоки, которые можно согласовывать
  hosts        ["corp.ru"]          только эти сайты и серверы (с поддоменами); пусто — любые
  apps         ["excel", "outlook"] только эти программы; пусто — любые
  folders      ["~/Documents"]      только эти папки (со вложенными); пусто — любые
  critical     ["abs.corp.ru", "1cv8"]  сайты и программы, в которые личным роботам нельзя
  max_sends    50                   писем и сообщений за один запуск; 0 — без ограничения
  max_minutes  60                   предельное время запуска; 0 — без ограничения
  approval     "risky" | "always"   согласовывать рискованных или каждого нового робота и каждую версию
  grant_days   30                   сколько робот работает без связи с сервером

Граница возможного: политика управляет роботами GebRPA, а не самим сотрудником — он и так может открыть сайт или
программу руками. Защитой от злонамеренных действий остаются права в системах, DLP и антивирус.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

from .safe_expr import UnsafeExpression, check, evaluate

LEVELS = ("green", "yellow", "red")
DEFAULTS: Dict[str, Any] = {"deny": [], "allow": [], "hosts": [], "apps": [], "folders": [], "critical": [],
                            "max_sends": 50, "max_minutes": 60, "approval": "risky", "grant_days": 30}


class PolicyViolation(RuntimeError):
    """Робот попытался сделать то, что запрещает политика. Ветка «ошибка» процесса её не перехватывает."""


@dataclass(frozen=True)
class Rule:
    level: str = "green"
    why: str = ""                       # пояснение к жёлтому и красному
    hosts: Tuple[str, ...] = ()         # параметры с адресом
    folders: Tuple[str, ...] = ()       # параметры с путём к файлу или папке
    apps: Tuple[str, ...] = ()          # параметры с программой или селектором окна
    fixed_host: str = ""                # блок всегда ходит на этот адрес
    send: bool = False                  # отправка человеку — считается в max_sends
    server: bool = False                # работает только через оркестратор
    screen: bool = False                # действует в активном окне, программа в параметрах не указана


_SENDS = "отправляет данные за пределы компьютера"
_SERVER = Rule("red", "работает только на серверном роботе: ключи и очереди компании на личный компьютер не передаются", server=True)
_PLAIN = ("data.", "date.", "dict.", "list.", "number.", "table.", "text.")  # расчёты: ни файлов, ни сети

RULES: Dict[str, Rule] = {
    **{f"core.{n}": Rule() for n in ("delay", "end", "fail", "for_each", "if", "log", "set_variable", "start", "while")},
    "core.python": Rule("red", "выполняет произвольный код"),
    # файлы и документы
    "excel.open": Rule(folders=("path",)), "excel.save": Rule(folders=("path",)),
    **{f"excel.{n}": Rule() for n in ("append_row", "read_cell", "read_range", "read_table", "sheets", "write_cell", "write_table")},
    "files.copy": Rule(folders=("source", "target")), "files.move": Rule(folders=("source", "target")),
    "files.create_folder": Rule(folders=("path",)), "files.exists": Rule(folders=("path",)), "files.list": Rule(folders=("folder",)),
    "files.delete": Rule("yellow", "удаляет файлы или папку целиком", folders=("path",)),
    **{f"files.{n}": Rule(folders=("path",)) for n in ("read_csv", "read_text", "write_csv", "write_text")},
    "docs.pdf_text": Rule(folders=("path",)), "docs.word_text": Rule(folders=("path",)),
    "docs.word_fill": Rule(folders=("template", "output")),
    "ocr.recognize": Rule(folders=("file",)), "ocr.extract": Rule(folders=("file",)), "ocr.classify": Rule(folders=("file",)),
    # банк и подпись
    "bank.amount_words": Rule(), "bank.validate": Rule(), "bank.screen": Rule(),
    "bank.cbr_key_rate": Rule(fixed_host="cbr.ru"), "bank.cbr_rates": Rule(fixed_host="cbr.ru"),
    "bank.egrul": Rule(fixed_host="egrul.nalog.ru"), "bank.read_1c": Rule(folders=("path",)),
    "bank.write_1c": Rule("red", "формирует платёжные документы", folders=("path",)),
    "crypto.hash": Rule(folders=("file",)), "crypto.verify": Rule(folders=("file", "signature")),
    "crypto.sign": Rule("red", "подписывает документы электронной подписью", folders=("file", "out_dir")),
    # базы и учётные системы
    "db.query": Rule("yellow", "читает базу данных", hosts=("connection",)),
    "db.execute": Rule("red", "меняет данные в базе", hosts=("connection",)),
    "onec.query": Rule("yellow", "читает данные 1С", hosts=("base_url",)),
    "onec.create": Rule("red", "создаёт и меняет документы в 1С", hosts=("base_url",)),
    "smev.request": Rule("red", "отправляет запросы в СМЭВ", folders=("out_dir", "in_dir")),
    # программы и экран
    "desktop.launch": Rule(apps=("app",)), "desktop.activate": Rule(apps=("app",)), "desktop.close": Rule(apps=("app",)),
    "desktop.inspect": Rule(apps=("app",)), "desktop.type": Rule(screen=True),
    **{f"desktop.{n}": Rule(apps=("selector",)) for n in ("click", "exists", "get_text", "hover", "scroll", "set_text", "wait")},
    **{f"vision.{n}": Rule(screen=True) for n in (
        "click", "click_image", "click_text", "fill", "find_image", "hover", "ocr", "scroll", "type", "wait_image", "wait_text")},
    "vision.screenshot": Rule(folders=("path",), screen=True),
    # сайты
    "web.open": Rule(hosts=("url",)), "web.goto": Rule(hosts=("url",)),
    "web.evaluate": Rule("red", "выполняет произвольный код на странице"),
    "web.upload": Rule("yellow", "загружает файлы на сайт", folders=("files",)),
    "web.download": Rule(folders=("folder",)), "web.screenshot": Rule(folders=("path",)),
    **{f"web.{n}": Rule() for n in ("click", "close", "exists", "extract_table", "fill", "get_attribute", "get_text",
                                    "get_value", "hover", "press", "scroll", "select", "wait")},
    "http.request": Rule(hosts=("url",), folders=("save_to",)),
    "http.soap": Rule("yellow", _SENDS, hosts=("url",)),
    # почта и сообщения
    "email.read": Rule(hosts=("host",), folders=("attachments_dir",)),
    "email.send": Rule("yellow", _SENDS, hosts=("host",), folders=("attachments",), send=True),
    "notify.telegram": Rule("yellow", _SENDS, hosts=("api",), folders=("file",), fixed_host="api.telegram.org", send=True),
    "notify.webhook": Rule("yellow", _SENDS, hosts=("url",), send=True),
    "max.send": Rule("yellow", _SENDS, folders=("file",), fixed_host="max.ru", send=True),
    "max.wait_button": Rule("yellow", "получает ответы из мессенджера", fixed_host="max.ru"),
    "yandex.messenger": Rule("yellow", _SENDS, fixed_host="yandex.net", send=True),
    "yandex.tracker_issue": Rule("yellow", _SENDS, fixed_host="yandex.net", send=True),
    # внешние сервисы
    "kontur.focus": Rule("yellow", _SENDS, hosts=("base_url",), fixed_host="kontur.ru"),
    "spark.company": Rule("yellow", _SENDS, hosts=("url",), fixed_host="interfax.ru"),
    "sbis.documents": Rule("yellow", "читает документы СБИС", fixed_host="sbis.ru"),
    "sbis.download": Rule("yellow", "читает документы СБИС", folders=("folder",), fixed_host="sbis.ru"),
    "sbis.call": Rule("red", "вызывает любые методы СБИС", fixed_host="sbis.ru"),
    "s3.upload": Rule("yellow", _SENDS, hosts=("endpoint",), folders=("file",)),
    "s3.delete": Rule("yellow", "удаляет файлы в хранилище", hosts=("endpoint",)),
    "s3.link": Rule("yellow", "открывает файл по ссылке", hosts=("endpoint",)),
    "s3.download": Rule(hosts=("endpoint",), folders=("file",)), "s3.list": Rule(hosts=("endpoint",)),
    "yadisk.upload": Rule("yellow", _SENDS, folders=("file",), fixed_host="yandex.net"),
    "yadisk.publish": Rule("yellow", "открывает файл всем, у кого есть ссылка", fixed_host="yandex.net"),
    "yadisk.download": Rule(folders=("file",), fixed_host="yandex.net"),
    "yadisk.list": Rule(fixed_host="yandex.net"), "yadisk.mkdir": Rule(fixed_host="yandex.net"),
    # только через оркестратор
    **{t: _SERVER for t in (
        "ai.ask", "ai.classify", "ai.extract", "ai.summarize", "yandex.gpt", "yandex.speech_to_text", "yandex.translate",
        "yandex.vision_ocr", "diadoc.boxes", "diadoc.documents", "diadoc.download", "human.task", "process.run",
        "queue.add", "queue.complete", "queue.fail", "queue.next")},
}
_PACKAGE = Rule("red", "блок из дополнительного пакета: на личные компьютеры пакеты не ставятся", server=True)

# Через эти программы запускается что угодно — для робота это то же самое, что «Python-код».
_SHELLS = {"cmd", "powershell", "powershell_ise", "pwsh", "wt", "windowsterminal", "wscript", "cscript", "mshta", "rundll32",
           "regsvr32", "msbuild", "certutil", "bitsadmin", "wmic", "schtasks", "python", "pythonw", "python3", "py", "node",
           "bash", "sh", "zsh", "fish", "osascript", "terminal", "iterm", "script editor", "wsl", "explorer", "open", "start"}
_SQL_WRITE = re.compile(r"\b(insert|update|delete|drop|alter|create|truncate|merge|exec|execute|call|grant|revoke|copy|into)\b", re.I)
_PII_HINT = re.compile(r"паспорт|снилс|passport|snils|дата рождения", re.I)
_TEMPLATE = re.compile(r"\{\{(.+?)\}\}", re.S)


def rule_for(block_type: str) -> Rule:
    if block_type in RULES:
        return RULES[block_type]
    from .registry import get_block, loaded_packages

    if block_type.startswith(_PLAIN) and not any(block_type in p["types"] for p in loaded_packages().values()):
        try:
            get_block(block_type)
            return Rule()
        except KeyError:
            pass
    return _PACKAGE  # неизвестное считаем опасным


def normalize(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Приводит правила к полному виду; ValueError с понятным текстом, если что-то не так."""
    raw = raw or {}
    unknown = set(raw) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"Неизвестные правила: {', '.join(sorted(unknown))}")
    out: Dict[str, Any] = {}
    for key, default in DEFAULTS.items():
        value = raw.get(key, default)
        if isinstance(default, list):
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise ValueError(f"{key}: нужен список строк")
            value = sorted({v.strip() for v in value if v.strip()})
        elif isinstance(default, int):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{key}: нужно целое число не меньше нуля")
        out[key] = value
    if out["approval"] not in ("risky", "always"):
        raise ValueError("approval: risky или always")
    if not 1 <= out["grant_days"] <= 365:
        raise ValueError("grant_days: от 1 до 365 дней")
    for h in out["hosts"]:
        if "/" in h or ":" in h:
            raise ValueError(f"hosts: «{h}» — укажите только имя сайта или сервера, без https:// и порта")
    return out


def _matches(value: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(value.lower(), p.lower()) for p in patterns)


# ---------------------------------------------------------------- проверка отдельных значений
def host_of(value: str) -> str:
    """Имя сервера из адреса, строки подключения или «host:port». '' — адреса нет (about:blank)."""
    text = str(value).strip()
    if text in ("", "about:blank"):
        return ""
    # «https://злой.рф\@corp.ru» и адреса с управляющими символами браузер и Python читают по-разному
    if "\\" in text or any(ord(c) <= 32 for c in text):
        raise PolicyViolation(f"подозрительный адрес: {text[:100]!r}")
    if "://" not in text:
        scheme = text.split(":", 1)[0].lower()
        if scheme in ("javascript", "data", "file", "vbscript", "view-source", "blob", "chrome", "about"):
            raise PolicyViolation(f"адреса вида «{scheme}:» недоступны личным роботам")
        text = "//" + text
    try:
        parts = urlsplit(text)
        host = parts.hostname
    except ValueError:
        host, parts = None, None
    if parts is None or not host or parts.scheme in ("file", "javascript", "data", "chrome"):
        raise PolicyViolation(f"не удалось определить сервер в адресе «{str(value)[:100]}»")
    return host.lower().rstrip(".")


def _host_in(host: str, patterns: Iterable[str]) -> bool:
    for p in patterns:
        p = p.lower().strip().lstrip("*").lstrip(".").rstrip(".")
        if p and (host == p or host.endswith("." + p)):
            return True
    return False


def check_host(rules: Dict[str, Any], value: str) -> None:
    host = host_of(value)
    if not host:
        return
    if _host_in(host, rules["critical"]):
        raise PolicyViolation(f"«{host}» — критичная система, с ней работают только роботы центра роботизации")
    if rules["hosts"] and not _host_in(host, rules["hosts"]):
        raise PolicyViolation(f"сайт или сервер «{host}» не входит в список разрешённых")


def app_name(value: str) -> str:
    name = re.split(r"[\\/]", str(value).strip().strip('"'))[-1].lower()
    return re.sub(r"\.(exe|app|com|bat|cmd|lnk)$", "", name)


def check_app(rules: Dict[str, Any], name: str) -> None:
    app = app_name(name)
    if app and _matches(app, [app_name(p) for p in rules["critical"]]):
        raise PolicyViolation(f"«{app}» — критичная система, с ней работают только роботы центра роботизации")
    if rules["apps"] and not _matches(app, [app_name(p) for p in rules["apps"]]):
        raise PolicyViolation(f"программа «{app or 'не указана'}» не входит в список разрешённых")


def _expand(path: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.expandvars(os.path.expanduser(str(path)))))


def check_folder(rules: Dict[str, Any], value: str) -> None:
    if not rules["folders"] or not str(value).strip():
        return
    path = _expand(value)
    for folder in rules["folders"]:
        root = _expand(folder)
        if path == root or path.startswith(root.rstrip(os.sep) + os.sep):
            return
    raise PolicyViolation(f"путь «{value}» вне разрешённых папок")


def _paths(value: Any) -> List[str]:
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if v]
    return [str(value)]


def _split_paths(value: Any) -> List[str]:
    return [p.strip() for v in _paths(value) for p in re.split(r"[,;]", v) if p.strip()]


def _check_values(rules: Dict[str, Any], type_: str, rule: Rule, params: Dict[str, Any], static: bool) -> Iterable[str]:
    """Проверяет адреса, программы и папки; static — выражения {{ … }} пропускаются до запуска."""
    def dynamic(v: Any) -> bool:
        return static and any("{{" in s for s in _paths(v))

    def guard(fn: Any, v: Any) -> Iterable[str]:
        try:
            fn(rules, v)
        except PolicyViolation as exc:
            yield str(exc)

    for name in rule.hosts:
        v = params.get(name)
        if v and not dynamic(v):
            if type_.startswith("db.") and str(v).startswith("sqlite"):
                yield from guard(check_folder, re.sub(r"^sqlite[^:]*:/{0,3}", "", str(v)))
            elif not type_.startswith("db.") or rules["hosts"] or rules["critical"]:
                yield from guard(check_host, v)
    if rule.fixed_host and not any(params.get(n) for n in rule.hosts):
        yield from guard(check_host, rule.fixed_host)
    for name in rule.folders:
        v = params.get(name)
        if v and not dynamic(v):
            for path in (_split_paths(v) if type_ == "email.send" else _paths(v)):
                yield from guard(check_folder, path)
    if type_ == "http.request" and params.get("body_type") == "file" and params.get("body") and not dynamic(params["body"]):
        yield from guard(check_folder, params["body"])
    for name in rule.apps:
        v = str(params.get(name) or "")
        if dynamic(v):
            continue
        if name == "selector":
            from .selectors import parse_selector

            try:
                v = parse_selector(v).get("app", "")
            except ValueError:
                v = ""
            if not v and not rules["apps"] and not rules["critical"]:
                continue
            if not v:
                yield "в селекторе не указана программа (app=…), а политика ограничивает программы"
                continue
        elif not v:
            continue
        yield from guard(check_app, v)
    if type_ == "desktop.launch":
        app, args = str(params.get("app") or ""), str(params.get("args") or "")
        if not dynamic(app) and app_name(app) in _SHELLS:
            yield f"«{app_name(app)}» запускает произвольные команды"
        for v in (app, args):
            if not dynamic(v) and re.search(r"[&|<>^\r\n`]", v):
                yield "в команде запуска есть служебные символы командной строки"
                break
    if type_ == "http.request" and str(params.get("curl_args") or "").strip():
        yield "дополнительные ключи curl недоступны личным роботам"


# ---------------------------------------------------------------- проверка до публикации
def assess(definition: Dict[str, Any], raw_rules: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """→ {level, reasons: [{node, title, level, text}], violations: [{node, title, text}]}"""
    from .registry import get_block

    rules = normalize(raw_rules)
    reasons: List[Dict[str, Any]] = []
    violations: List[Dict[str, Any]] = []
    for n in definition.get("nodes") or []:
        t, params = n.get("type", ""), dict(n.get("params") or {})
        rule = rule_for(t)
        try:
            bdef = get_block(t)
            title = n.get("label") or bdef.title
            for prm in bdef.params:
                params.setdefault(prm.name, prm.default)
        except KeyError:
            bdef, title = None, n.get("label") or t
        level, why = _level(t, rule, params)

        def bad(text: str) -> None:
            violations.append({"node": n.get("id"), "title": title, "text": text})

        if _matches(t, rules["deny"]):
            bad("блок запрещён политикой")
        elif rule.server:
            bad(rule.why)
        elif level == "red" and not _matches(t, rules["allow"]):
            bad(f"{why} — такое делают только роботы центра роботизации")
        if level != "green":
            reasons.append({"node": n.get("id"), "title": title, "level": level, "text": why})
        for text in _check_values(rules, t, rule, params, static=True):
            bad(text)
        if bdef is not None:
            for text in _expressions(bdef, params):
                bad(text)
    if _PII_HINT.search(json.dumps(definition, ensure_ascii=False)):
        reasons.append({"node": None, "title": "Процесс", "level": "yellow", "text": "похоже, работает с персональными данными"})
    level = max((r["level"] for r in reasons), key=LEVELS.index, default="green")
    return {"level": "red" if violations else level, "reasons": reasons, "violations": violations}


def _level(type_: str, rule: Rule, params: Dict[str, Any]) -> Tuple[str, str]:
    """Уровень с учётом параметров: GET и локальный OCR безобидны, POST и облачный OCR — уже отправка."""
    if type_ == "http.request" and str(params.get("method") or "GET").upper() != "GET":
        return "yellow", _SENDS
    if type_.startswith("ocr.") and ((params.get("engine") or "tesseract") != "tesseract" or params.get("ai_fallback")):
        return "red", "распознаёт во внешнем сервисе: ключи компании на личный компьютер не передаются"
    if type_ == "db.query" and _SQL_WRITE.search(str(params.get("sql") or "")):
        return "red", "запрос меняет данные в базе"
    return rule.level, rule.why


def _expressions(bdef: Any, params: Dict[str, Any]) -> Iterable[str]:
    kinds = {p.name: p.kind for p in bdef.params}

    def strings(v: Any) -> Iterable[str]:
        if isinstance(v, str):
            yield v
        elif isinstance(v, dict):
            for x in v.values():
                yield from strings(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                yield from strings(x)

    for name, value in params.items():
        if kinds.get(name) == "code":
            continue
        for text in strings(value):
            found = _TEMPLATE.findall(text)
            if not found and kinds.get(name) == "expression" and isinstance(value, str) and text.strip():
                found = [text]
            for expr in found:
                try:
                    check(expr)
                except UnsafeExpression as exc:
                    yield str(exc)


# ---------------------------------------------------------------- проверка во время работы
class Guard:
    """Следит за роботом на компьютере сотрудника: движок вызывает before() перед каждым блоком."""

    def __init__(self, rules: Dict[str, Any]) -> None:
        self.rules = normalize(rules)
        self.sends = 0
        self.started = time.monotonic()

    def evaluate(self, expression: str, variables: Dict[str, Any], secret: Any) -> Any:
        return evaluate(expression, variables, secret)

    def allow_code(self) -> None:
        if not _matches("core.python", self.rules["allow"]) or _matches("core.python", self.rules["deny"]):
            raise PolicyViolation("блок «Python-код» недоступен личным роботам")

    def before(self, ctx: Any, bdef: Any, params: Dict[str, Any]) -> None:
        t, rules = bdef.type, self.rules
        rule = rule_for(t)
        if rules["max_minutes"] and time.monotonic() - self.started > rules["max_minutes"] * 60:
            raise PolicyViolation(f"робот работает дольше {rules['max_minutes']} мин")
        if _matches(t, rules["deny"]):
            raise PolicyViolation("блок запрещён политикой")
        if rule.server:
            raise PolicyViolation(rule.why)
        level, why = _level(t, rule, params)
        if level == "red" and not _matches(t, rules["allow"]):
            raise PolicyViolation(why)
        for text in _check_values(rules, t, rule, params, static=False):
            raise PolicyViolation(text)
        if t.startswith("web.") and t not in ("web.open", "web.goto", "web.close"):
            self._page(ctx)  # со страницы могли уйти по ссылке
        if rule.screen and (rules["apps"] or rules["critical"]):
            self._window()
        if rule.send:
            self.sends += 1
            if rules["max_sends"] and self.sends > rules["max_sends"]:
                raise PolicyViolation(f"за один запуск можно отправить не больше {rules['max_sends']} сообщений")

    def _page(self, ctx: Any) -> None:
        web = ctx.resources.get("web")
        if web and (self.rules["hosts"] or self.rules["critical"]):
            check_host(self.rules, web["page"].url)

    def _window(self) -> None:
        from gebrpa_taskmining.probe import active_window

        try:
            app = active_window()[0]
        except Exception:
            app = ""
        if not app:
            raise PolicyViolation("не удалось определить активную программу, а политика ограничивает программы")
        check_app(self.rules, app)

    def check_request(self, request: Any) -> None:
        """Хук httpx: проверяет и адрес блока, и каждый редирект."""
        check_host(self.rules, str(request.url))
