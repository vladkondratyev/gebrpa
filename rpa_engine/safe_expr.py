"""Выражения {{ … }} без доступа к Python — для личных роботов, которые собирают сами сотрудники.

Обычно выражения выполняются с полным доступом к Python: процессы пишут доверенные инженеры. Личный робот работает
на компьютере сотрудника под политикой (rpa_engine.policy), и запрет блока «Python-код» ничего бы не дал, если бы
{{ os.system('…') }} продолжало работать. Поэтому здесь доступны переменные процесса, обычные функции
(len, sum, sorted…), даты, json, re, math и части пути os.path — и ничего, что открывает файлы, сеть или программы.
"""
from __future__ import annotations

import ast
import datetime as _dt
import json
import math
import os
import re
import string
from types import SimpleNamespace
from typing import Any, Callable, Dict


class UnsafeExpression(ValueError):
    """Выражение использует то, что личным роботам недоступно."""


_BUILTINS: Dict[str, Any] = {f.__name__: f for f in (
    abs, all, any, bool, chr, dict, divmod, enumerate, filter, float, frozenset, int, isinstance, len, list, map, max,
    min, ord, range, repr, reversed, round, set, sorted, str, sum, tuple, zip)}


def _import(name: str, *args: Any, **kwargs: Any) -> Any:
    """date.strftime и datetime.strptime сами подгружают time и _strptime. Из выражения эта функция недостижима."""
    if name not in ("time", "_strptime"):
        raise ImportError(f"модуль «{name}» недоступен личным роботам")
    return __import__(name, *args, **kwargs)


_BUILTINS["__import__"] = _import

# Не сами модули, а выбранные функции: через настоящий модуль (json.codecs.builtins…) можно дойти до чего угодно.
_MODULES: Dict[str, Any] = {
    "json": SimpleNamespace(dumps=json.dumps, loads=json.loads),
    "math": SimpleNamespace(**{k: getattr(math, k) for k in dir(math) if not k.startswith("_")}),
    "re": SimpleNamespace(**{k: getattr(re, k) for k in (
        "sub", "findall", "search", "match", "fullmatch", "split", "escape", "I", "IGNORECASE", "M", "MULTILINE", "S", "DOTALL")}),
    "datetime": SimpleNamespace(**{k: getattr(_dt, k) for k in ("datetime", "date", "time", "timedelta", "timezone")}),
    "os": SimpleNamespace(path=SimpleNamespace(**{k: getattr(os.path, k) for k in ("join", "basename", "dirname", "splitext")})),
    "now": _dt.datetime.now,
    "today": _dt.date.today,
}

_FORBIDDEN_NAMES = {"open", "eval", "exec", "compile", "getattr", "setattr", "delattr", "globals", "locals", "vars", "breakpoint"}

# Служебные атрибуты без подчёркивания, через которые выбираются из песочницы (кадры стека, код функций).
_FORBIDDEN_ATTRS = {"gi_frame", "gi_code", "gi_yieldfrom", "cr_frame", "cr_code", "cr_await", "cr_origin", "ag_frame",
                    "ag_code", "ag_await", "tb_frame", "tb_next", "f_globals", "f_locals", "f_builtins", "f_back", "f_code",
                    "func_globals", "func_code", "func_closure", "mro", "format_map"}


def check(expression: str) -> ast.Expression:
    """Разбирает выражение и отклоняет всё, что может вывести за пределы данных процесса."""
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError as exc:
        raise UnsafeExpression(f"ошибка в выражении «{_short(expression)}»: {exc.msg}") from None
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr in _FORBIDDEN_ATTRS:
                raise UnsafeExpression(f"«.{node.attr}» в выражениях личных роботов недоступно")
            owner = _module(node.value)
            if owner is not None and not hasattr(owner, node.attr):
                raise UnsafeExpression(f"«{ast.unparse(node)}» в выражениях личных роботов недоступно")
            if node.attr == "format" and not _plain_format(node.value):
                raise UnsafeExpression("«.format» доступен только у текста в кавычках — используйте f-строку: f\"{сумма:.2f}\"")
        elif isinstance(node, ast.Name) and (node.id.startswith("__") or node.id in _FORBIDDEN_NAMES):
            raise UnsafeExpression(f"«{node.id}» в выражениях личных роботов недоступно")
        elif isinstance(node, (ast.Await, ast.Yield, ast.YieldFrom)):
            raise UnsafeExpression("такая конструкция в выражениях личных роботов недоступна")
    return tree


def _module(node: ast.AST) -> Any:
    """os, os.path, json… → наша урезанная замена модуля; остальное → None."""
    if isinstance(node, ast.Name):
        found = _MODULES.get(node.id)
    elif isinstance(node, ast.Attribute):
        parent = _module(node.value)
        found = getattr(parent, node.attr, None) if parent is not None else None
    else:
        return None
    return found if isinstance(found, SimpleNamespace) else None


def _plain_format(value: ast.AST) -> bool:
    """'{:.2f}'.format(x) — можно; '{0.__class__}'.format(x) читает внутренности объекта — нельзя."""
    if not (isinstance(value, ast.Constant) and isinstance(value.value, str)):
        return False
    try:
        fields = [(name or "") + (spec or "") for _, name, spec, _ in string.Formatter().parse(value.value) if name is not None]
        names = [name or "" for _, name, _, _ in string.Formatter().parse(value.value) if name is not None]
    except ValueError:
        return False
    return not any("." in n or "[" in n for n in names) and not any("{" in f for f in fields)


def evaluate(expression: str, variables: Dict[str, Any], secret: Callable[[str], str]) -> Any:
    tree = check(expression)
    scope: Dict[str, Any] = dict(_MODULES)
    scope.update(variables)
    scope["secret"] = secret
    scope["__builtins__"] = _BUILTINS  # последним: переменная процесса не может его подменить
    try:
        return eval(compile(tree, "<выражение>", "eval"), scope)
    except NameError as exc:
        name = getattr(exc, "name", None) or (re.findall(r"'([^']+)'", str(exc)) or ["?"])[0]
        raise NameError(f"«{name}»: нет такой переменной, или эта функция недоступна личным роботам") from None


def _short(text: str, limit: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"
