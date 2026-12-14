"""Работа со значениями переменных без кода: преобразование типов, текст, числа, списки, словари.

Списком может быть и таблица (список словарей — так её возвращают Excel, SQL и «Извлечь таблицу»):
тогда в блоках указывают поле. Исходные списки и словари блоки не меняют, кроме «Добавить в список»
и «Записать в словарь» — они для того и нужны, чтобы накапливать данные в переменной.
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import math
import re
from typing import Any, Dict, List, Optional, Tuple

from ..context import Context
from ..registry import Param, block
from .dates import parse_date

P = Dict[str, Any]
DATA = "Данные"
CAT = "Списки и словари"

ITEMS = Param("items", "Список", "expression", required=True, help="Имя переменной со списком, например rows")
FIELD = Param("field", "Поле", help="Для таблиц — название столбца; для простого списка оставьте пустым")


def result(default: str, label: str = "Записать в") -> Param:
    return Param("result", label, "variable", required=True, default=default)


# ---------------------------------------------------------------- общие преобразования
_NUMBER_RE = re.compile(r"[-+]?\d+(\.\d+)?([eE][-+]?\d+)?")


def to_number(value: Any) -> Any:
    """«1 234,50 ₽», «1,234.50», «(100)» → число. Если числа в тексте нет или их несколько — ValueError."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, decimal.Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raw = str(value if value is not None else "").strip()
    s = re.sub(r"(?<=\d)[\s'’](?=\d{3}(?!\d))", "", raw)  # 1 234 567 — одно число, «10 20» — нет
    if re.search(r"\d\s+\d", s):
        raise ValueError(f"«{raw[:60]}» — не одно число")
    s = re.sub(r"\s", "", s).replace("−", "-").replace("–", "-")
    negative = bool(re.fullmatch(r"\(.*\)", s))
    s = s.strip("()")
    s = re.sub(r"(?i)(₽|руб(лей|ля|ль)?\.?|р\.|rub|usd|eur|cny|[$€¥%])", "", s)
    if "," in s and "." in s:  # разделитель дробной части — тот, что правее
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    elif s.count(",") == 1:
        s = s.replace(",", ".")
    elif re.fullmatch(r"[-+]?\d{1,3}([.,]\d{3}){2,}", s):  # 1.234.567; но 31.12.2026 — не число
        s = re.sub(r"[.,]", "", s)
    if not _NUMBER_RE.fullmatch(s):
        raise ValueError(f"«{raw[:60]}» — не число")
    num: Any = float(s) if re.search(r"[.eE]", s) else int(s)
    return -num if negative else num


def to_bool(value: Any) -> bool:
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("1", "да", "true", "yes", "истина", "y", "+", "on"):
            return True
        if s in ("", "0", "нет", "false", "no", "ложь", "n", "-", "off", "none", "null"):
            return False
        raise ValueError(f"«{value[:60]}» — не «да» и не «нет»")
    return bool(value)


def to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, (dict, list, tuple, set)):
        return to_json(value)
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return str(value)


def to_json(value: Any, indent: Optional[int] = None) -> str:
    if isinstance(value, (set, tuple)):
        value = list(value)
    return json.dumps(value, ensure_ascii=False, default=str, indent=indent)


def _json_or_none(value: Any, opening: str) -> Any:
    if isinstance(value, str) and value.strip().startswith(opening):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return None


def to_list(value: Any) -> List[Any]:
    if value is None or value == "":
        return []
    if isinstance(value, dict):
        return [{"key": k, "value": v} for k, v in value.items()]
    if isinstance(value, str):
        parsed = _json_or_none(value, "[")
        if isinstance(parsed, list):
            return parsed
        lines = [x.strip() for x in value.splitlines() if x.strip()]
        if len(lines) > 1:
            return lines
        return [x.strip() for x in re.split(r"[;,]", value) if x.strip()]
    if isinstance(value, (list, tuple, set, range)) or hasattr(value, "__iter__"):
        return list(value)
    return [value]


def to_dict(value: Any) -> Dict[Any, Any]:
    if value is None or value == "":
        return {}
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        parsed = _json_or_none(value, "{")
        if isinstance(parsed, dict):
            return parsed
        out = {}
        for line in value.splitlines():  # «ключ: значение» или «ключ = значение» по строкам
            if not line.strip():
                continue
            m = re.match(r"\s*([^:=]+?)\s*[:=]\s*(.*?)\s*$", line)
            if not m:
                raise ValueError(f"строка «{line.strip()[:60]}» не похожа на «ключ: значение»")
            out[m.group(1)] = m.group(2)
        return out
    if isinstance(value, (list, tuple)):
        if all(isinstance(x, dict) and set(x) == {"key", "value"} for x in value):
            return {x["key"]: x["value"] for x in value}
        if all(isinstance(x, (list, tuple)) and len(x) == 2 for x in value):
            return {k: v for k, v in value}
    raise ValueError("не получается превратить в словарь: нужен JSON-объект, строки «ключ: значение» или список пар")


def get_path(value: Any, path: Any, default: Any = None) -> Any:
    """Поле по имени или пути: «адрес.город», «товары.0.цена». Ключ целиком важнее пути."""
    if path in (None, ""):
        return value
    if isinstance(value, dict) and path in value:
        return value[path]
    cur = value
    for part in str(path).split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, (list, tuple)) and re.fullmatch(r"-?\d+", part) and -len(cur) <= int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return default
    return cur


def _items(ctx: Context, expr: Any) -> List[Any]:
    value = ctx.eval(expr)
    if value is None:
        return []
    if isinstance(value, str):
        raise ValueError("ожидался список, а здесь текст — сначала разделите его блоком «Разделить текст в список»")
    if isinstance(value, dict):
        raise ValueError("ожидался список, а здесь словарь — используйте блок «Словарь в список»")
    return list(value)


def _as_number(value: Any) -> Optional[float]:
    try:
        return to_number(value)
    except ValueError:
        return None


def _as_date(value: Any) -> Optional[dt.datetime]:
    if not isinstance(value, (str, dt.date)) or (isinstance(value, str) and not re.search(r"\d[./-]\d", value)):
        return None
    try:
        return parse_date(value)
    except ValueError:
        return None


def compare_values(a: Any, b: Any) -> int:
    """-1, 0, 1: числа сравниваются как числа («1 200,50» > 900), даты — как даты, остальное — как текст."""
    for conv in (_as_number, _as_date):
        x, y = conv(a), conv(b)
        if x is not None and y is not None:
            return (x > y) - (x < y)
    x, y = to_text(a).strip().casefold(), to_text(b).strip().casefold()
    return (x > y) - (x < y)


def _sort_key(value: Any) -> Tuple[int, Any]:
    num = _as_number(value)
    if num is not None:
        return 0, num
    date = _as_date(value)
    if date is not None:
        return 1, date.timestamp()
    return 2, to_text(value).casefold()


def _same_key(value: Any) -> str:
    """Одинаковы ли значения: текст без учёта регистра и пробелов по краям, 5 и 5.0 — одно и то же."""
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return to_text(value).strip().casefold()


# ---------------------------------------------------------------- преобразование типов
@block(
    "data.convert", "Преобразовать тип", DATA,
    params=[
        Param("value", "Значение", required=True, help="Например {{ text }}"),
        Param("to", "Во что", "select", default="number",
              options=["text", "number", "integer", "boolean", "list", "dict", "json", "json_pretty"],
              labels={"text": "текст", "number": "число", "integer": "целое число", "boolean": "да / нет", "list": "список",
                      "dict": "словарь", "json": "JSON-текст", "json_pretty": "JSON-текст с отступами"}),
        Param("on_error", "Если не получилось", "select", default="error", options=["error", "default"],
              labels={"error": "ошибка", "default": "взять запасное значение"}),
        Param("default", "Запасное значение"),
        result("value"),
    ],
    description="Текст ↔ число, список, словарь, JSON. Понимает «1 234,50 ₽», JSON и строки «ключ: значение». "
                "Даты — блоком «Изменить формат даты».",
)
def convert(ctx: Context, p: P) -> None:
    conv = {"text": to_text, "number": to_number, "integer": lambda v: math.trunc(to_number(v)), "boolean": to_bool,
            "list": to_list, "dict": to_dict, "json": to_json, "json_pretty": lambda v: to_json(v, 2)}[p["to"] or "text"]
    try:
        value = conv(p["value"])
    except ValueError as exc:
        if p["on_error"] != "default":
            raise
        ctx.log(f"Взято запасное значение: {exc}", "warning")
        value = p["default"]
    ctx.vars[p["result"]] = value


# ---------------------------------------------------------------- текст и числа
_CASES = {
    "trim": lambda s: s.strip(),
    "spaces": lambda s: re.sub(r"[ \t\u00a0\u202f]+", " ", re.sub(r"\s*\n\s*", "\n", s)).strip(),
    "one_line": lambda s: re.sub(r"\s+", " ", s).strip(),
    "upper": lambda s: s.upper(),
    "lower": lambda s: s.lower(),
    "capitalize": lambda s: s[:1].upper() + s[1:],
    "title": lambda s: re.sub(r"[^\W\d_]+", lambda m: m.group(0)[:1].upper() + m.group(0)[1:].lower(), s),
    "digits": lambda s: re.sub(r"\D", "", s),
}


@block(
    "text.transform", "Обработать текст", DATA,
    params=[Param("text", "Текст", required=True),
            Param("action", "Что сделать", "select", default="spaces", options=list(_CASES),
                  labels={"trim": "убрать пробелы по краям", "spaces": "убрать лишние пробелы и пустые строки",
                          "one_line": "собрать в одну строку", "upper": "ВСЕ ПРОПИСНЫЕ", "lower": "все строчные",
                          "capitalize": "Первая буква прописная", "title": "Каждое Слово С Прописной",
                          "digits": "оставить только цифры"}),
            result("text")],
)
def transform(ctx: Context, p: P) -> None:
    ctx.vars[p["result"]] = _CASES[p["action"] or "spaces"](to_text(p["text"]))


@block(
    "text.between", "Взять часть текста", DATA,
    params=[Param("text", "Текст", required=True),
            Param("after", "После", help="Например «Итого:». Пусто — с начала"),
            Param("before", "До", help="Например «руб». Пусто — до конца строки или текста"),
            Param("whole", "До конца текста, а не строки", "boolean", default=False, help="Когда поле «До» пустое"),
            Param("length", "Не длиннее, символов", "number"),
            result("part")],
    description="Текст между двумя фрагментами, без регулярных выражений. Не найдено — пустое значение.",
)
def between(ctx: Context, p: P) -> None:
    text, after, before = to_text(p["text"]), to_text(p["after"]), to_text(p["before"])
    start = 0
    if after:
        pos = text.lower().find(after.lower())
        if pos < 0:
            ctx.vars[p["result"]] = ""
            ctx.log(f"В тексте нет «{after}»", "warning")
            return
        start = pos + len(after)
    part = text[start:]
    if before:
        end = part.lower().find(before.lower())
        if end < 0:
            ctx.vars[p["result"]] = ""
            ctx.log(f"В тексте нет «{before}»", "warning")
            return
        part = part[:end]
    elif after and not p["whole"]:
        part = part.lstrip().split("\n", 1)[0]
    part = part.strip()
    ctx.vars[p["result"]] = part[:int(p["length"])] if p["length"] not in (None, "") else part


SEPARATORS = {"line": "\n", "comma": ",", "semicolon": ";", "tab": "\t", "space": " "}
_SEP_LABELS = {"line": "новая строка", "comma": "запятая", "semicolon": "точка с запятой", "tab": "табуляция",
               "space": "пробел", "custom": "свой"}


def _separator(p: P) -> str:
    if p["separator"] != "custom":
        return SEPARATORS[p["separator"] or "line"]
    if not p["custom"]:
        raise ValueError("укажите свой разделитель")
    return str(p["custom"])


@block(
    "text.split", "Разделить текст в список", DATA,
    params=[Param("text", "Текст", required=True),
            Param("separator", "Разделитель", "select", default="line", options=[*SEPARATORS, "custom"], labels=_SEP_LABELS),
            Param("custom", "Свой разделитель", help="Если выбрано «свой», например « | »"),
            Param("skip_empty", "Пропускать пустые", "boolean", default=True),
            result("items")],
)
def split(ctx: Context, p: P) -> None:
    text = to_text(p["text"]).replace("\r\n", "\n")
    parts = text.split() if p["separator"] == "space" else text.split(_separator(p))
    parts = [x.strip() for x in parts]
    ctx.vars[p["result"]] = [x for x in parts if x] if p["skip_empty"] else parts
    ctx.log(f"Получилось элементов: {len(ctx.vars[p['result']])}")


@block(
    "text.join", "Объединить список в текст", DATA,
    params=[ITEMS, FIELD,
            Param("separator", "Разделитель", "select", default="line", options=[*SEPARATORS, "custom"], labels=_SEP_LABELS),
            Param("custom", "Свой разделитель", help="Если выбрано «свой», например «, »"),
            Param("template", "Вид строки", "code",
                  help="Необязательно. item — элемент, number — номер: {{ number }}. {{ item['Клиент'] }} — {{ item['Сумма'] }} руб."),
            result("text")],
    description="Например, строки таблицы — в текст письма: по одной на строку, в нужном виде.",
)
def join(ctx: Context, p: P) -> None:
    out = []
    for i, item in enumerate(_items(ctx, p["items"]), 1):
        if p["template"]:
            out.append(to_text(_with_item(ctx, item, i, lambda: ctx.render(str(p["template"]).strip("\n")))))
        else:
            out.append(to_text(get_path(item, p["field"])))
    ctx.vars[p["result"]] = _separator(p).join(out)


def _with_item(ctx: Context, item: Any, number: int, fn: Any) -> Any:
    """Вычисляет fn, пока item и number видны в выражениях; прежние значения переменных возвращаются."""
    missing = object()
    saved = {k: ctx.vars.get(k, missing) for k in ("item", "number")}
    ctx.vars.update(item=item, number=number)
    try:
        return fn()
    finally:
        for k, v in saved.items():
            if v is missing:
                ctx.vars.pop(k, None)
            else:
                ctx.vars[k] = v


@block(
    "number.format", "Оформить число", DATA,
    params=[Param("value", "Число", required=True),
            Param("decimals", "Знаков после запятой", "number", default=2),
            Param("thousands", "Разделять тысячи", "boolean", default=True),
            Param("suffix", "Добавить в конце", help="Например « руб.» или « %»"),
            result("number_text")],
    description="1234567.5 → «1 234 567,50». Для писем, отчётов и документов.",
)
def format_number(ctx: Context, p: P) -> None:
    digits = int(p["decimals"] if p["decimals"] not in (None, "") else 2)
    value = decimal.Decimal(str(to_number(p["value"]))).quantize(decimal.Decimal(1).scaleb(-digits), decimal.ROUND_HALF_UP)
    s = f"{value:,.{digits}f}" if p["thousands"] else f"{value:.{digits}f}"
    ctx.vars[p["result"]] = s.replace(",", "\u00a0").replace(".", ",") + to_text(p["suffix"])


# ---------------------------------------------------------------- списки
@block(
    "list.create", "Создать список", CAT,
    params=[Param("values", "Элементы", "lines", help="По одному в строке, можно {{ переменная }}. Пусто — пустой список"),
            result("items")],
)
def list_create(ctx: Context, p: P) -> None:
    raw = p["values"] if isinstance(p["values"], str) else "\n".join(map(str, p["values"] or []))
    ctx.vars[p["result"]] = [ctx.render(line.strip()) for line in raw.splitlines() if line.strip()]


@block(
    "list.add", "Добавить в список", CAT,
    params=[Param("list", "Список", "variable", required=True, default="items", help="Если переменной ещё нет, список создастся"),
            Param("value", "Что добавить", help="Например {{ text }}"),
            Param("where", "Куда", "select", default="end", options=["end", "start"], labels={"end": "в конец", "start": "в начало"}),
            Param("each", "Если это список — добавить каждый элемент", "boolean", default=False)],
)
def list_add(ctx: Context, p: P) -> None:
    current = ctx.vars.get(p["list"])
    if current is None or current == "":
        current = []
    if not isinstance(current, (list, tuple)):
        raise ValueError(f"в переменной «{p['list']}» не список")
    new = list(p["value"]) if p["each"] and isinstance(p["value"], (list, tuple, set)) else [p["value"]]
    ctx.vars[p["list"]] = [*current, *new] if p["where"] != "start" else [*new, *current]


@block(
    "list.get", "Взять элемент списка", CAT,
    params=[ITEMS, Param("index", "Номер", "number", required=True, default=0, help="Считаем с 0; −1 — последний"),
            Param("field", "Поле", help="Для таблиц: взять не строку целиком, а её поле"),
            Param("default", "Если такого нет", help="Пусто — пустое значение"),
            result("item")],
)
def list_get(ctx: Context, p: P) -> None:
    items, i = _items(ctx, p["items"]), int(p["index"])
    ok = -len(items) <= i < len(items)
    ctx.vars[p["result"]] = get_path(items[i], p["field"], p["default"]) if ok else p["default"]


OPERATORS = {"eq": "равно", "ne": "не равно", "contains": "содержит", "not_contains": "не содержит", "starts": "начинается с",
             "ends": "заканчивается на", "gt": "больше", "ge": "больше или равно", "lt": "меньше", "le": "меньше или равно",
             "in": "одно из списка", "empty": "пусто", "not_empty": "не пусто"}


def test_value(value: Any, op: str, other: Any) -> bool:
    if op in ("empty", "not_empty"):
        empty = value is None or (isinstance(value, (str, list, dict, tuple)) and not (value.strip() if isinstance(value, str) else value))
        return empty == (op == "empty")
    if op == "in":
        return _same_key(value) in {_same_key(x) for x in to_list(other)}
    if op in ("contains", "not_contains"):
        found = (_same_key(other) in {_same_key(x) for x in value} if isinstance(value, (list, tuple, set))
                 else to_text(other).strip().casefold() in to_text(value).casefold())
        return found == (op == "contains")
    if op in ("starts", "ends"):
        s, o = to_text(value).strip().casefold(), to_text(other).strip().casefold()
        return s.startswith(o) if op == "starts" else s.endswith(o)
    if op in ("eq", "ne"):
        # ИНН и счета «007» и «7» — разные значения, поэтому как числа сравниваем только настоящее число
        same = _same_key(value) == _same_key(other)
        if not same and (isinstance(value, (int, float)) or isinstance(other, (int, float))):
            same = compare_values(value, other) == 0
        return same == (op == "eq")
    if value is None or value == "":
        return False  # пустое не больше и не меньше
    c = compare_values(value, other)
    return {"gt": c > 0, "ge": c >= 0, "lt": c < 0, "le": c <= 0}[op]


@block(
    "list.filter", "Отфильтровать список", CAT,
    params=[ITEMS, FIELD,
            Param("operator", "Условие", "select", default="contains", options=list(OPERATORS), labels=OPERATORS),
            Param("value", "Значение", help="Регистр букв не важен; числа и даты сравниваются как числа и даты"),
            result("filtered")],
    description="Оставляет подходящие элементы списка или строки таблицы — без формул.",
)
def list_filter(ctx: Context, p: P) -> None:
    items = _items(ctx, p["items"])
    ctx.vars[p["result"]] = out = [x for x in items if test_value(get_path(x, p["field"]), p["operator"] or "contains", p["value"])]
    ctx.log(f"Подошло: {len(out)} из {len(items)}")


@block(
    "list.sort", "Отсортировать список", CAT,
    params=[ITEMS, FIELD, Param("order", "Порядок", "select", default="asc", options=["asc", "desc"],
                                labels={"asc": "по возрастанию", "desc": "по убыванию"}),
            result("sorted_items")],
    description="Числа, даты (31.12.2026) и текст сортируются каждый по-своему. Пустые значения — в конце.",
)
def list_sort(ctx: Context, p: P) -> None:
    items = _items(ctx, p["items"])
    full = [x for x in items if get_path(x, p["field"]) not in (None, "")]
    empty = [x for x in items if get_path(x, p["field"]) in (None, "")]
    ctx.vars[p["result"]] = sorted(full, key=lambda x: _sort_key(get_path(x, p["field"])), reverse=p["order"] == "desc") + empty


@block(
    "list.unique", "Убрать повторы", CAT,
    params=[ITEMS, Param("field", "Поле", help="Для таблиц: повтор — это одинаковое значение в столбце; пусто — вся строка"),
            result("unique_items")],
    description="Оставляет первое из одинаковых значений. Регистр букв и пробелы по краям не важны.",
)
def list_unique(ctx: Context, p: P) -> None:
    items = _items(ctx, p["items"])
    seen, out = set(), []
    for x in items:
        key = _same_key(get_path(x, p["field"]))
        if key not in seen:
            seen.add(key)
            out.append(x)
    ctx.vars[p["result"]] = out
    ctx.log(f"Убрано повторов: {len(items) - len(out)}")


@block(
    "list.combine", "Объединить списки", CAT,
    params=[Param("first", "Первый список", "expression", required=True),
            Param("second", "Второй список", "expression", required=True),
            Param("mode", "Как", "select", default="all", options=["all", "unique", "both", "only_first"],
                  labels={"all": "всё подряд", "unique": "всё, но без повторов", "both": "только то, что есть в обоих",
                          "only_first": "есть в первом, но нет во втором"}),
            Param("field", "Сравнивать по полю", help="Для таблиц: например ИНН; пусто — строка целиком"),
            result("combined")],
)
def list_combine(ctx: Context, p: P) -> None:
    a, b = _items(ctx, p["first"]), _items(ctx, p["second"])
    mode = p["mode"] or "all"

    def key(x: Any) -> str:
        return _same_key(get_path(x, p["field"]))

    if mode == "all":
        out = a + b
    elif mode == "unique":
        out = list({key(x): x for x in reversed(a + b)}.values())[::-1]
    else:
        other = {key(x) for x in b}
        out = [x for x in a if (key(x) in other) == (mode == "both")]
    ctx.vars[p["result"]] = out
    ctx.log(f"Элементов в результате: {len(out)}")


@block(
    "list.column", "Взять столбец", CAT,
    params=[Param("items", "Таблица", "expression", required=True), Param("field", "Поле", required=True),
            result("values")],
    description="Из таблицы — простой список значений одного столбца.",
)
def list_column(ctx: Context, p: P) -> None:
    ctx.vars[p["result"]] = [get_path(x, p["field"]) for x in _items(ctx, p["items"])]


@block(
    "list.stats", "Посчитать по списку", CAT,
    params=[ITEMS, Param("action", "Что посчитать", "select", default="count", options=["count", "sum", "avg", "min", "max"],
                         labels={"count": "количество", "sum": "сумма", "avg": "среднее", "min": "наименьшее", "max": "наибольшее"}),
            FIELD, result("total")],
    description="Суммы «1 234,50» из таблиц считаются как числа. Пустые значения пропускаются.",
)
def list_stats(ctx: Context, p: P) -> None:
    items = _items(ctx, p["items"])
    values = [v for v in (get_path(x, p["field"]) for x in items) if v not in (None, "")]
    action = p["action"] or "count"
    if action == "count":
        out: Any = len(values) if p["field"] else len(items)
    elif action in ("min", "max"):
        out = (min if action == "min" else max)(values, key=_sort_key) if values else None
    else:
        total = sum((decimal.Decimal(str(to_number(v))) for v in values), decimal.Decimal(0))
        if action == "avg":
            total = total / len(values) if values else total
        out = to_number(total)
    ctx.vars[p["result"]] = out


@block(
    "table.join", "Соединить таблицы по ключу", CAT,
    params=[Param("left", "Основная таблица", "expression", required=True),
            Param("right", "Откуда добавить столбцы", "expression", required=True),
            Param("key", "Ключевое поле", required=True, help="Можно разные: ИНН|ИНН клиента"),
            Param("keep", "Строки без пары", "select", default="keep", options=["keep", "drop"],
                  labels={"keep": "оставить", "drop": "убрать"}),
            result("joined")],
    description="Как ВПР в Excel: к каждой строке основной таблицы добавляет столбцы найденной строки второй. "
                "Если столбец есть в обеих, остаётся значение основной.",
)
def table_join(ctx: Context, p: P) -> None:
    lk, _, rk = p["key"].partition("|")
    rk = rk or lk
    index: Dict[str, Dict[str, Any]] = {}
    for row in _items(ctx, p["right"]):
        index.setdefault(_same_key(row.get(rk)), row)
    columns = list(dict.fromkeys(k for row in index.values() for k in row if k != rk))
    out, missed = [], 0
    for row in _items(ctx, p["left"]):
        pair = None if row.get(lk) in (None, "") else index.get(_same_key(row.get(lk)))
        missed += pair is None
        if pair is not None or p["keep"] != "drop":
            out.append({**{c: (pair or {}).get(c) for c in columns}, **row})
    ctx.vars[p["result"]] = out
    ctx.log(f"Строк: {len(out)}, без пары: {missed}")


# ---------------------------------------------------------------- словари
@block(
    "dict.create", "Создать словарь", CAT,
    params=[Param("values", "Ключи и значения", "lines",
                  help="По одному в строке: Клиент = {{ name }}. Пусто — пустой словарь"),
            result("data")],
)
def dict_create(ctx: Context, p: P) -> None:
    if isinstance(p["values"], dict):
        ctx.vars[p["result"]] = {k: ctx.render(v) for k, v in p["values"].items()}
        return
    out: Dict[str, Any] = {}
    for line in str(p["values"] or "").splitlines():
        if not line.strip():
            continue
        m = re.match(r"\s*([^=:{]+?)\s*[=:]\s*(.*?)\s*$", line)
        if not m:
            raise ValueError(f"строка «{line.strip()[:60]}» не похожа на «ключ = значение»")
        out[m.group(1)] = ctx.render(m.group(2))
    ctx.vars[p["result"]] = out


@block(
    "dict.get", "Взять из словаря", CAT,
    params=[Param("dict", "Словарь", "expression", required=True, help="Имя переменной, например data или row"),
            Param("key", "Ключ", required=True, help="Можно путь: адрес.город или товары.0.цена"),
            Param("default", "Если ключа нет", help="Пусто — пустое значение"), result("value")],
)
def dict_get(ctx: Context, p: P) -> None:
    ctx.vars[p["result"]] = get_path(ctx.eval(p["dict"]), p["key"], p["default"])


@block(
    "dict.set", "Записать в словарь", CAT,
    params=[Param("dict", "Словарь", "variable", required=True, default="data", help="Если переменной ещё нет, словарь создастся"),
            Param("key", "Ключ", required=True), Param("value", "Значение", help="Например {{ text }}")],
)
def dict_set(ctx: Context, p: P) -> None:
    current = ctx.vars.get(p["dict"])
    if current is None or current == "":
        current = {}
    if not isinstance(current, dict):
        raise ValueError(f"в переменной «{p['dict']}» не словарь")
    ctx.vars[p["dict"]] = {**current, p["key"]: p["value"]}


@block(
    "dict.merge", "Объединить словари", CAT,
    params=[Param("first", "Первый", "expression", required=True), Param("second", "Второй", "expression", required=True),
            result("data")],
    description="Если ключ есть в обоих, берётся значение из второго.",
)
def dict_merge(ctx: Context, p: P) -> None:
    ctx.vars[p["result"]] = {**to_dict(ctx.eval(p["first"])), **to_dict(ctx.eval(p["second"]))}


@block(
    "dict.to_list", "Словарь в список", CAT,
    params=[Param("dict", "Словарь", "expression", required=True),
            Param("what", "Что взять", "select", default="keys", options=["keys", "values", "pairs"],
                  labels={"keys": "ключи", "values": "значения", "pairs": "пары {key, value}"}),
            result("items")],
    description="Чтобы пройти по словарю блоком «Для каждого».",
)
def dict_to_list(ctx: Context, p: P) -> None:
    d = to_dict(ctx.eval(p["dict"]))
    ctx.vars[p["result"]] = {"keys": list(d), "values": list(d.values())}.get(p["what"] or "keys", to_list(d))
