"""Дата и время. Блоки отдают текст в выбранном формате и понимают даты в любом привычном виде:
31.12.2026, 31.12.26 18:30, 2026-12-31, 2026-12-31T18:30:00Z, «31 декабря 2026 г.».

Формат пишется буквами: ДД.ММ.ГГГГ ЧЧ:мм:сс (подходит и формат Python — %d.%m.%Y).
"""
from __future__ import annotations

import calendar
import datetime as dt
import re
import time
from typing import Any, Dict, Optional, Set

from ..context import Context
from ..registry import Output, Param, block

P = Dict[str, Any]
CAT = "Дата и время"

MONTHS = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]
MONTHS_OF = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
# Нерабочие праздничные дни по ст. 112 ТК РФ. Переносы правительство утверждает на каждый год отдельно.
RU_HOLIDAYS = {(1, d) for d in range(1, 9)} | {(2, 23), (3, 8), (5, 1), (5, 9), (6, 12), (11, 4)}

FORMATS = ["ДД.ММ.ГГГГ", "ДД.ММ.ГГГГ ЧЧ:мм", "ГГГГ-ММ-ДД", "ГГГГ-ММ-ДДTЧЧ:мм:сс", "ЧЧ:мм", "ГГГГММДД", "ДД МММ ГГГГ"]
DATE = Param("date", "Дата", required=True, help="Например {{ date }} или 31.12.2026")


def _format(default: str = "ДД.ММ.ГГГГ") -> Param:
    return Param("format", "Формат результата", default=default, suggest=FORMATS,
                 help="ДД — день, ММ — месяц, МММ — «декабря», ГГГГ — год, ЧЧ:мм:сс — время")


def _result(default: str) -> Param:
    return Param("result", "Записать в", "variable", required=True, default=default)


_TOKENS = {"гггг": "%Y", "гг": "%y", "дд": "%d", "мм": "%m", "чч": "%H", "сс": "%S"}


def _codes(fmt: str, month_name: str = "МММ") -> str:
    """ДД.ММ.ГГГГ ЧЧ:мм → %d.%m.%Y %H:%M. Регистр букв не важен: «мм» после часов или перед секундами — минуты."""
    fmt = re.sub(r"(чч\W?)мм", r"\1%M", fmt, flags=re.I)
    fmt = re.sub(r"мм(\W?сс)", r"%M\1", fmt, flags=re.I)
    return re.sub("ммм|" + "|".join(_TOKENS), lambda m: _TOKENS.get(m.group(0).lower(), month_name), fmt, flags=re.I)


def format_date(value: dt.datetime, fmt: str = "") -> str:
    fmt = _codes(fmt or "ДД.ММ.ГГГГ", MONTHS_OF[value.month - 1])
    if "%" not in fmt:
        raise ValueError(f"непонятный формат даты «{fmt}»: используйте ДД, ММ, ГГГГ, ЧЧ, мм, сс")
    # strftime вызываем по одному коду: в Windows он портит кириллицу и не знает части кодов
    return re.sub(r"%[A-Za-z]", lambda m: f"{value.year:04d}" if m.group(0) == "%Y" else value.strftime(m.group(0)), fmt)


_TIME = r"(?:[\sTт,]+(?:в\s+)?(?P<H>\d{1,2}):(?P<M>\d{2})(?::(?P<S>\d{2})(?:[.,]\d+)?)?)?"
_ZONE = r"\s*(?P<Z>Z|[+-]\d{2}:?\d{2})?"
_DMY = re.compile(r"(?P<d>\d{1,2})[./-](?P<m>\d{1,2})[./-](?P<y>\d{4}|\d{2})(?:\s*г\.?)?" + _TIME + _ZONE)
_YMD = re.compile(r"(?P<y>\d{4})[./-](?P<m>\d{1,2})[./-](?P<d>\d{1,2})" + _TIME + _ZONE)
_WORDS = re.compile(r"[«\"]?(?P<d>\d{1,2})[»\"]?\s+(?P<mon>[а-я]+)\s+(?P<y>\d{4})(?:\s*(?:г\.?|года))?" + _TIME + _ZONE, re.I)


def parse_date(value: Any, fmt: str = "") -> dt.datetime:
    """Дата из текста, даты или datetime. День всегда раньше месяца: 03.04.2026 — третье апреля.
    Время с часовым поясом (…Z, +03:00) остаётся в своём поясе, сам пояс отбрасывается."""
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, dt.date):
        return dt.datetime(value.year, value.month, value.day)
    s = str(value if value is not None else "").strip()
    if not s:
        raise ValueError("дата не указана")
    if fmt:
        try:
            return dt.datetime.strptime(s, _codes(fmt)).replace(tzinfo=None)
        except ValueError:
            raise ValueError(f"дата «{s[:40]}» не подходит под формат «{fmt}»") from None
    for rx in (_YMD, _DMY, _WORDS):
        m = rx.fullmatch(s)
        if not m:
            continue
        g = m.groupdict()
        if g.get("mon"):
            month = next((i for i, (a, b) in enumerate(zip(MONTHS, MONTHS_OF), 1)
                          if g["mon"].lower() in (a, b) or (len(g["mon"]) == 3 and b.startswith(g["mon"].lower()))), 0)
        else:
            month = int(g["m"])
        year = int(g["y"]) + (2000 if len(g["y"]) == 2 else 0)
        try:
            return dt.datetime(year, month, int(g["d"]), int(g["H"] or 0), int(g["M"] or 0), int(g["S"] or 0))
        except ValueError:
            break
    raise ValueError(f"не похоже на дату: «{s[:40]}». Если формат необычный, укажите его")


def now(zone: str = "") -> dt.datetime:
    if not zone:
        return dt.datetime.now()
    from zoneinfo import ZoneInfo

    try:
        return dt.datetime.now(ZoneInfo(zone.strip())).replace(tzinfo=None)
    except Exception:
        raise ValueError(f"неизвестный часовой пояс «{zone}»: например Europe/Moscow, Asia/Yekaterinburg") from None


ZONE = Param("zone", "Часовой пояс", help="Пусто — как на компьютере робота (в Docker это обычно UTC)",
             suggest=["Europe/Kaliningrad", "Europe/Moscow", "Europe/Samara", "Asia/Yekaterinburg", "Asia/Omsk", "Asia/Novosibirsk",
                      "Asia/Krasnoyarsk", "Asia/Irkutsk", "Asia/Yakutsk", "Asia/Vladivostok", "Asia/Magadan", "Asia/Kamchatka", "UTC"])
HOLIDAYS = Param("holidays", "Ещё выходные", help="Переносы и свои даты через запятую: 09.01.2026, 31.12.2026. "
                                                 "Суббота, воскресенье и праздники РФ учтены")
WORKING = Param("working", "Рабочие выходные", help="Даты через запятую, если суббота или воскресенье объявлены рабочими")


def _dates(raw: Any) -> Set[dt.date]:
    if raw in (None, ""):
        return set()
    parts = raw if isinstance(raw, (list, tuple, set)) else [x for x in re.split(r"[,;\n]", str(raw)) if x.strip()]
    return {parse_date(x).date() for x in parts}


def is_workday(day: dt.date, holidays: Set[dt.date] = frozenset(), working: Set[dt.date] = frozenset()) -> bool:  # type: ignore[assignment]
    if day in working:
        return True
    return day.weekday() < 5 and (day.month, day.day) not in RU_HOLIDAYS and day not in holidays


def add_months(value: dt.datetime, months: int) -> dt.datetime:
    """31 января + 1 месяц = 28 (29) февраля."""
    index = value.year * 12 + value.month - 1 + months
    year, month = divmod(index, 12)
    return value.replace(year=year, month=month + 1, day=min(value.day, calendar.monthrange(year, month + 1)[1]))


@block(
    "date.now", "Текущая дата и время", CAT,
    params=[_format(), ZONE, _result("today_text")],
)
def date_now(ctx: Context, p: P) -> None:
    ctx.vars[p["result"]] = format_date(now(p["zone"] or ""), p["format"])


@block(
    "date.format", "Изменить формат даты", CAT,
    params=[DATE, Param("source", "Исходный формат", suggest=FORMATS, help="Пусто — определить самому (день раньше месяца)"),
            _format(), _result("date")],
    description="Например, 2026-12-31T00:00:00 → 31.12.2026. Неверная дата — ошибка блока.",
)
def date_format(ctx: Context, p: P) -> None:
    ctx.vars[p["result"]] = format_date(parse_date(p["date"], p["source"] or ""), p["format"])


UNITS = {"minutes": "минут", "hours": "часов", "days": "дней", "workdays": "рабочих дней", "weeks": "недель",
         "months": "месяцев", "years": "лет"}


@block(
    "date.add", "Прибавить к дате", CAT,
    params=[DATE, Param("amount", "Сколько", "number", required=True, default=1, help="С минусом — отнять"),
            Param("unit", "Чего", "select", default="days", options=list(UNITS), labels=UNITS),
            HOLIDAYS, WORKING, _format(), _result("date")],
    description="Срок через 5 рабочих дней, дата месяц назад. Дату можно взять из «Текущая дата и время».",
)
def date_add(ctx: Context, p: P) -> None:
    value, amount, unit = parse_date(p["date"]), p["amount"], p["unit"] or "days"
    if unit in ("workdays", "months", "years") and float(amount) != int(amount):
        raise ValueError("для рабочих дней, месяцев и лет нужно целое число")
    if unit == "workdays":
        holidays, working = _dates(p["holidays"]), _dates(p["working"])
        step, left = (1 if amount > 0 else -1), abs(int(amount))
        if left > 10000:
            raise ValueError("слишком много рабочих дней")
        while left:
            value += dt.timedelta(days=step)
            left -= is_workday(value.date(), holidays, working)
    elif unit in ("months", "years"):
        value = add_months(value, int(amount) * (12 if unit == "years" else 1))
    else:
        value += dt.timedelta(**{unit: float(amount)})
    ctx.vars[p["result"]] = format_date(value, p["format"])


@block(
    "date.diff", "Разница между датами", CAT,
    params=[Param("start", "Начало", required=True), Param("end", "Конец", required=True),
            Param("unit", "В чём считать", "select", default="days", options=["minutes", "hours", "days", "workdays", "months", "years"],
                  labels=UNITS),
            HOLIDAYS, WORKING, _result("difference")],
    description="Число: положительное, если конец позже начала. Дни, месяцы и годы — полные; "
                "рабочие дни — без дня начала, с днём конца.",
)
def date_diff(ctx: Context, p: P) -> None:
    a, b, unit = parse_date(p["start"]), parse_date(p["end"]), p["unit"] or "days"
    sign = 1 if b >= a else -1
    lo, hi = min(a, b), max(a, b)
    if unit in ("minutes", "hours"):
        value: Any = round((hi - lo).total_seconds() / (60 if unit == "minutes" else 3600), 2)
        value = int(value) if value == int(value) else value
    elif unit == "days":
        value = (hi - lo).days
    elif unit == "workdays":
        holidays, working = _dates(p["holidays"]), _dates(p["working"])
        days = (hi.date() - lo.date()).days
        if days > 40000:
            raise ValueError("слишком большой промежуток")
        # от начала к концу: день начала не считаем, день конца — считаем
        span = range(1, days + 1) if sign > 0 else range(days)
        value = sum(is_workday(lo.date() + dt.timedelta(days=i), holidays, working) for i in span)
    else:
        months = (hi.year - lo.year) * 12 + hi.month - lo.month
        months -= add_months(lo, months) > hi
        value = months if unit == "months" else months // 12
    ctx.vars[p["result"]] = sign * value


@block(
    "date.part", "Часть даты", CAT,
    params=[DATE, Param("part", "Что взять", "select", default="weekday_name",
                        options=["day", "month", "month_name", "year", "quarter", "weekday", "weekday_name", "week", "time"],
                        labels={"day": "день", "month": "месяц (число)", "month_name": "месяц (название)", "year": "год",
                                "quarter": "квартал", "weekday": "день недели (1 — понедельник)", "weekday_name": "день недели (название)",
                                "week": "номер недели", "time": "время"}),
            _result("part")],
)
def date_part(ctx: Context, p: P) -> None:
    d = parse_date(p["date"])
    ctx.vars[p["result"]] = {
        "day": d.day, "month": d.month, "month_name": MONTHS[d.month - 1], "year": d.year, "quarter": (d.month + 2) // 3,
        "weekday": d.isoweekday(), "weekday_name": WEEKDAYS[d.weekday()], "week": d.isocalendar()[1], "time": d.strftime("%H:%M"),
    }[p["part"] or "weekday_name"]


@block(
    "date.period", "Границы периода", CAT,
    params=[Param("period", "Период", "select", default="month", options=["week", "month", "quarter", "year"],
                  labels={"week": "неделя", "month": "месяц", "quarter": "квартал", "year": "год"}),
            Param("offset", "Какой", "select", default="-1", options=["-1", "0", "1"],
                  labels={"-1": "прошлый", "0": "текущий", "1": "следующий"}),
            Param("date", "Относительно даты", help="Пусто — сегодня"), ZONE, _format(),
            Param("start", "Первый день в", "variable", required=True, default="period_start"),
            Param("end", "Последний день в", "variable", required=True, default="period_end")],
    description="Например, первый и последний день прошлого месяца — для выгрузок и отчётов.",
)
def date_period(ctx: Context, p: P) -> None:
    base = parse_date(p["date"]) if p["date"] else now(p["zone"] or "")
    base = base.replace(hour=0, minute=0, second=0, microsecond=0)
    shift, kind = int(p["offset"] or 0), p["period"] or "month"
    if kind == "week":
        start = base - dt.timedelta(days=base.weekday()) + dt.timedelta(weeks=shift)
        end = start + dt.timedelta(days=6)
    else:
        size = {"month": 1, "quarter": 3, "year": 12}[kind]
        start = add_months(base.replace(day=1, month=(base.month - 1) // size * size + 1), shift * size)
        end = add_months(start, size) - dt.timedelta(days=1)
    ctx.vars[p["start"]], ctx.vars[p["end"]] = format_date(start, p["format"]), format_date(end, p["format"])


@block(
    "date.compare", "Сравнить даты", CAT,
    params=[Param("first", "Первая дата", required=True), Param("second", "Вторая дата", required=True),
            Param("days_only", "Без учёта времени", "boolean", default=True)],
    outputs=[Output("before", "Раньше"), Output("equal", "Совпадает"), Output("after", "Позже")],
    description="Куда идти дальше: первая дата раньше второй, совпадает с ней или позже.",
)
def date_compare(ctx: Context, p: P) -> str:
    a, b = parse_date(p["first"]), parse_date(p["second"])
    if p["days_only"]:
        a, b = a.date(), b.date()  # type: ignore[assignment]
    return "before" if a < b else "after" if a > b else "equal"


@block(
    "date.is_workday", "Рабочий день?", CAT,
    params=[Param("date", "Дата", help="Пусто — сегодня"), ZONE, HOLIDAYS, WORKING],
    outputs=[Output("true", "Да"), Output("false", "Нет")],
    description="Выходные — суббота, воскресенье и праздники РФ. Переносы выходных меняются каждый год: укажите их сами.",
)
def date_is_workday(ctx: Context, p: P) -> str:
    day = parse_date(p["date"]) if p["date"] else now(p["zone"] or "")
    return "true" if is_workday(day.date(), _dates(p["holidays"]), _dates(p["working"])) else "false"


def _seconds_until(target: str, current: dt.datetime, passed: str) -> float:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", target.strip())
    if not m:
        return (parse_date(target) - current).total_seconds()
    when = current.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=int(m.group(3) or 0), microsecond=0)
    if when <= current and passed == "tomorrow":
        when += dt.timedelta(days=1)
    return (when - current).total_seconds()


@block(
    "date.wait_until", "Ждать до времени", CAT,
    params=[Param("time", "Время", required=True, default="09:00", help="18:30 или дата со временем: 31.12.2026 18:30"),
            Param("passed", "Если время уже прошло", "select", default="continue", options=["continue", "tomorrow"],
                  labels={"continue": "идти дальше", "tomorrow": "ждать до завтра"}), ZONE],
    description="Робот занят, пока ждёт. Для запуска по часам удобнее раздел «Расписания».",
)
def date_wait_until(ctx: Context, p: P) -> None:
    target, passed = str(p["time"]), p["passed"] or "continue"
    left: Optional[float] = _seconds_until(target, now(p["zone"] or ""), passed)
    if left <= 0:
        ctx.log("Время уже прошло, идём дальше")
        return
    ctx.log(f"Ждём до {target}: {int(left // 60)} мин")
    wall = time.time() + left  # по настоящим часам: компьютер мог засыпать
    while time.time() < wall:
        ctx.check_cancel()
        time.sleep(min(0.5, max(0.0, wall - time.time())))
