"""0.13: работа с переменными без кода, даты, прокрутка и кнопки мыши, причины ожидания в очереди."""
from __future__ import annotations

import datetime as dt
import os
import tempfile
import urllib.parse

import pytest

os.environ.setdefault("RPA_DATABASE_URL", f"sqlite:///{tempfile.NamedTemporaryFile(suffix='.db', delete=False).name}")
os.environ.setdefault("RPA_TOKEN", "test-token")

from rpa_engine import Context, catalog, run_process  # noqa: E402
from rpa_engine.blocks import dates, desktop, values, vision  # noqa: E402
from rpa_engine.registry import get_block  # noqa: E402
from rpa_engine.runner import _resolve_params  # noqa: E402

ROWS = [{"Клиент": "Ромашка", "ИНН": "007", "Сумма": "1 200,50", "Дата": "05.12.2026"},
        {"Клиент": "Лютик", "ИНН": "7", "Сумма": 900, "Дата": "31.01.2026"},
        {"Клиент": "ромашка ", "ИНН": "15", "Сумма": "", "Дата": ""}]


def call(block, ctx=None, **params):
    """Выполняет блок так же, как движок: значения по умолчанию, шаблоны, типы. → (выход, переменные)"""
    ctx = ctx or Context({"rows": [dict(r) for r in ROWS]})
    bdef = get_block(block)
    return bdef.func(ctx, _resolve_params(ctx, bdef, params)), ctx.vars


def value(block, name="r", ctx=None, **params):
    return call(block, ctx, result=name, **params)[1][name]


# ---------------------------------------------------------------- данные
@pytest.mark.parametrize("raw,expected", [
    ("1 234 567,50 ₽", 1234567.5), ("1 234", 1234), ("1,234.50", 1234.5), ("1.234,50", 1234.5), ("(100)", -100),
    ("12,5 %", 12.5), ("1.234.567", 1234567), (5, 5), ("-3", -3), ("1 234 руб.", 1234)])
def test_numbers(raw, expected):
    assert values.to_number(raw) == expected


@pytest.mark.parametrize("raw", ["", "abc", "31.12.2026", "10 20", "ИНН 77", None])
def test_not_numbers(raw):
    with pytest.raises(ValueError):
        values.to_number(raw)


def test_convert():
    ctx = Context({"text": '{"a": [1, 2]}', "n": "1 200,50"})
    assert value("data.convert", ctx=ctx, value="{{ text }}", to="dict") == {"a": [1, 2]}
    assert value("data.convert", ctx=ctx, value="{{ n }}", to="number") == 1200.5
    assert value("data.convert", ctx=ctx, value="{{ n }}", to="integer") == 1200
    assert value("data.convert", value="Клиент: Ромашка\nСрок = 5", to="dict") == {"Клиент": "Ромашка", "Срок": "5"}
    assert value("data.convert", value="а; б, в", to="list") == ["а", "б", "в"]
    assert value("data.convert", value="Да", to="boolean") is True
    assert value("data.convert", value="{{ {'я': 1} }}", to="json") == '{"я": 1}'
    assert value("data.convert", value="нет данных", to="number", on_error="default", default="0") == "0"
    with pytest.raises(ValueError):
        value("data.convert", value="нет данных", to="number")


def test_text_blocks():
    assert value("text.transform", text="  а   б \n\n в ", action="spaces") == "а б\nв"
    assert value("text.transform", text="+7 (999) 123", action="digits") == "7999123"
    assert value("text.transform", text="иван о'нил", action="title") == "Иван О'Нил"
    assert value("text.between", text="Счёт\nИтого: 500 руб. с НДС", after="итого:", before="руб") == "500"
    assert value("text.between", text="Итого: 500\nПодпись", after="Итого:") == "500"
    assert value("text.between", text="нет", after="Итого:") == ""
    assert value("text.split", text="а | б |  | в", separator="custom", custom="|") == ["а", "б", "в"]
    assert value("text.join", items="rows", field="Клиент", separator="comma") == "Ромашка,Лютик,ромашка "
    assert value("number.format", value="1234567.005", suffix=" руб.") == "1 234 567,01 руб."
    assert value("number.format", value=-5, decimals=0) == "-5"


def test_join_template_does_not_leak_item():
    ctx = Context({"rows": ROWS[:2], "item": "моё"})
    text = value("text.join", ctx=ctx, items="rows", template="{{ number }}. {{ item['Клиент'] }} — {{ item['Сумма'] }}")
    assert text == "1. Ромашка — 1 200,50\n2. Лютик — 900"
    assert ctx.vars["item"] == "моё" and "number" not in ctx.vars


def test_lists():
    ctx = Context({})
    call("list.add", ctx, list="found", value="{{ 5 }}")
    call("list.add", ctx, list="found", value="{{ [1, 2] }}", each=True, where="start")
    assert ctx.vars["found"] == [1, 2, 5]
    ctx = Context({"rows": ROWS, "x": {"a": 1}})
    assert value("list.create", ctx=ctx, values="один\n{{ x }}\n") == ["один", {"a": 1}]  # тип значения сохраняется
    assert value("list.get", items="rows", index=-1, field="ИНН") == "15"
    assert value("list.get", items="rows", index=9, default="нет") == "нет"

    def names(**kw):
        return [r["Клиент"].strip() for r in value("list.filter", items="rows", **kw)]
    assert names(field="Сумма", operator="gt", value="1 000") == ["Ромашка"]
    assert names(field="Клиент", operator="contains", value="РОМ") == ["Ромашка", "ромашка"]
    assert names(field="Дата", operator="lt", value="01.12.2026") == ["Лютик"]
    assert names(field="Сумма", operator="empty") == ["ромашка"]
    assert names(field="ИНН", operator="eq", value="7") == ["Лютик"]  # «007» — другой ИНН
    assert names(field="ИНН", operator="in", value="7, 15") == ["Лютик", "ромашка"]
    assert [r["ИНН"] for r in value("list.sort", items="rows", field="Дата")] == ["7", "007", "15"]
    assert [r["ИНН"] for r in value("list.sort", items="rows", field="Сумма", order="desc")] == ["007", "7", "15"]
    assert len(value("list.unique", items="rows", field="Клиент")) == 2
    assert value("list.column", items="rows", field="ИНН") == ["007", "7", "15"]
    assert value("list.stats", items="rows", field="Сумма", action="sum") == 2100.5
    assert value("list.stats", items="rows", field="Сумма", action="count") == 2
    assert value("list.stats", items="rows", field="Дата", action="max") == "05.12.2026"
    assert value("list.stats", items="[]", action="avg") == 0
    assert value("list.combine", first="[1, 2, 2]", second="[2, 3]", mode="unique") == [1, 2, 3]
    assert value("list.combine", first="[1, 2]", second="[2, 3]", mode="both") == [2]
    assert value("list.combine", first="[1, 2]", second="[2, 3]", mode="only_first") == [1]
    with pytest.raises(ValueError, match="Разделить текст"):
        value("list.sort", items="'а, б'")


def test_join_tables():
    ctx = Context({"a": [{"ИНН": 7, "Клиент": "А"}, {"ИНН": 8, "Клиент": "Б"}], "b": [{"Код": "7", "Город": "Омск", "Клиент": "х"}]})
    assert value("table.join", ctx=ctx, left="a", right="b", key="ИНН|Код") == [
        {"ИНН": 7, "Клиент": "А", "Город": "Омск"}, {"ИНН": 8, "Клиент": "Б", "Город": None}]
    assert len(value("table.join", ctx=ctx, left="a", right="b", key="ИНН|Код", keep="drop")) == 1


def test_dicts():
    ctx = Context({"text": "строка 1\nстрока = 2", "sum": 5})
    assert value("dict.create", ctx=ctx, values="Текст = {{ text }}\nСумма: {{ sum }}") == {"Текст": "строка 1\nстрока = 2", "Сумма": 5}
    call("dict.set", ctx, dict="card", key="Итог", value="{{ sum }}")
    assert ctx.vars["card"] == {"Итог": 5}
    ctx.vars["d"] = {"адрес": {"город": "Омск"}, "товары": [{"цена": 3}]}
    assert value("dict.get", ctx=ctx, dict="d", key="адрес.город") == "Омск"
    assert value("dict.get", ctx=ctx, dict="d", key="товары.0.цена") == 3
    assert value("dict.get", ctx=ctx, dict="d", key="нет", default="—") == "—"
    assert value("dict.merge", first="{'a': 1, 'b': 1}", second="{'b': 2}") == {"a": 1, "b": 2}
    assert value("dict.to_list", dict="{'a': 1}", what="pairs") == [{"key": "a", "value": 1}]


# ---------------------------------------------------------------- даты
@pytest.mark.parametrize("raw,expected", [
    ("31.12.2026", (2026, 12, 31)), ("03.04.26", (2026, 4, 3)), ("2026-12-31T18:30:00Z", (2026, 12, 31, 18, 30)),
    ("31 декабря 2026 г.", (2026, 12, 31)), ("«5» мая 2026 года", (2026, 5, 5)), ("2026-12-31 18:30:22.123456", (2026, 12, 31, 18, 30, 22))])
def test_parse_date(raw, expected):
    assert dates.parse_date(raw) == dt.datetime(*expected)


def test_date_formats():
    d = dt.datetime(2026, 12, 5, 18, 30, 7)
    for fmt, text in (("ДД.ММ.ГГГГ ЧЧ:мм", "05.12.2026 18:30"), ("дд.мм.гггг чч:мм", "05.12.2026 18:30"), ("ЧЧ:ММ:СС", "18:30:07"),
                      ("ДД МММ ГГГГ", "05 декабря 2026"), ("ГГГГММДД", "20261205"), ("%d/%m/%y", "05/12/26")):
        assert dates.format_date(d, fmt) == text
    for bad in ("32.01.2026", "завтра", ""):
        with pytest.raises(ValueError):
            dates.parse_date(bad)


def test_date_blocks(monkeypatch):
    assert value("date.format", date="20261231", source="ГГГГММДД") == "31.12.2026"
    assert value("date.add", date="31.01.2026", amount=1, unit="months") == "28.02.2026"
    assert value("date.add", date="30.12.2026", amount=2, unit="workdays") == "11.01.2027"  # 31.12 и 11.01: между ними каникулы
    assert value("date.add", date="11.01.2027", amount=-1, unit="workdays") == "31.12.2026"
    assert value("date.add", date="18.12.2026", amount=1, unit="workdays", working="19.12.2026") == "19.12.2026"
    assert value("date.diff", start="01.12.2026", end="31.12.2026") == 30
    assert value("date.diff", start="18.12.2026", end="21.12.2026", unit="workdays") == 1
    assert value("date.diff", start="21.12.2026", end="18.12.2026", unit="workdays") == -1
    assert value("date.diff", start="31.01.2026", end="28.02.2026", unit="months") == 1
    assert value("date.diff", start="05.03.2026", end="04.03.2027", unit="years") == 0
    assert value("date.part", date="14.12.2026") == "понедельник"
    _, v = call("date.period", period="quarter", offset="-1", date="14.02.2026")
    assert (v["period_start"], v["period_end"]) == ("01.10.2025", "31.12.2025")
    assert call("date.compare", first="01.12.2026 10:00", second="2026-12-01")[0] == "equal"
    assert call("date.compare", first="30.11.2026", second="01.12.2026")[0] == "before"
    assert call("date.is_workday", date="04.11.2026")[0] == "false"
    assert call("date.is_workday", date="05.11.2026", holidays="05.11.2026")[0] == "false"
    assert call("date.is_workday", date="05.11.2026")[0] == "true"
    msk, utc = dates.now("Europe/Moscow"), dates.now("UTC")
    assert 2.9 < (msk - utc).total_seconds() / 3600 < 3.1
    cur = dt.datetime(2026, 12, 14, 18, 0)
    assert dates._seconds_until("18:30", cur, "continue") == 1800
    assert dates._seconds_until("17:00", cur, "continue") < 0
    assert dates._seconds_until("17:00", cur, "tomorrow") == 23 * 3600


def test_catalog_is_consistent():
    for b in catalog():
        for p in b["params"]:
            if p["options"] and p["labels"]:
                assert set(p["options"]) <= set(p["labels"]), (b["type"], p["name"])
            if p["kind"] == "select" and p["default"] is not None:
                assert p["default"] in p["options"], (b["type"], p["name"])


def test_text_into_letter():
    """Вопрос пользователя: текст из одного блока — в письмо."""
    d = {"nodes": [{"id": "s", "type": "core.start"},
                   {"id": "g", "type": "core.set_variable", "params": {"name": "text", "value": "Заявка 15"}},
                   {"id": "m", "type": "email.send", "params": {"host": "h", "sender": "r@b.ru", "to": "a@b.ru", "subject": "{{ text }}",
                                                                "body": "Получено: {{ text }}."}},
                   {"id": "e", "type": "core.end"}],
         "edges": [{"source": "s", "target": "g"}, {"source": "g", "target": "m"}, {"source": "m", "target": "e"}]}
    sent = {}
    bdef = get_block("email.send")
    original = bdef.func
    bdef.func = lambda ctx, p: sent.update(p)
    try:
        res = run_process(d)
    finally:
        bdef.func = original
    assert res.status == "success", res.error
    assert (sent["subject"], sent["body"]) == ("Заявка 15", "Получено: Заявка 15.")


# ---------------------------------------------------------------- браузер
PAGE = """<body style="margin:0"><div id=menu onmouseover="this.textContent='открыто'">меню</div>
<button id=b oncontextmenu="document.title='правая';return false" ondblclick="document.title='двойной'">Кнопка</button>
<div id=box style="height:100px;width:200px;overflow:auto"><div style="height:1000px"><p id=inner>строка</p></div></div>
<div id=feed></div><div style="height:3000px"></div><p id=last>конец</p>
<script>let n=0;addEventListener('scroll',()=>{if(n<3&&innerHeight+scrollY>=document.body.scrollHeight-5){n++;
setTimeout(()=>feed.insertAdjacentHTML('beforeend','<div class=card style="height:900px">'+n+'</div>'),100)}});</script>"""


@pytest.fixture()
def browser():
    ctx = Context({})
    call("web.open", ctx, headless=True, url="data:text/html;charset=utf-8," + urllib.parse.quote(PAGE))
    yield ctx, ctx.resources["web"]["page"]
    ctx.cleanup()


def test_web_mouse_and_scroll(browser):
    ctx, page = browser
    call("web.click", ctx, selector="#b", button="right")
    assert page.title() == "правая"
    call("web.click", ctx, selector="#b", double=True)
    assert page.title() == "двойной"
    call("web.hover", ctx, selector="#menu")
    assert page.inner_text("#menu") == "открыто"
    top = "() => Math.round(scrollY)"
    call("web.scroll", ctx, mode="down", amount=300, times=2)
    assert page.evaluate(top) == 600
    call("web.scroll", ctx, mode="top")
    assert page.evaluate(top) == 0
    call("web.scroll", ctx, mode="down", selector="#inner", amount=150)  # элемент внутри списка — крутится список, не страница
    assert page.evaluate("() => box.scrollTop") == 150 and page.evaluate(top) == 0
    call("web.scroll", ctx, mode="element", selector="#last")
    assert page.evaluate("() => last.getBoundingClientRect().top < innerHeight")
    call("web.scroll", ctx, mode="load_all")
    assert page.locator(".card").count() == 3


# ---------------------------------------------------------------- окна и экран
def test_desktop_click_kinds(monkeypatch):
    calls = []
    monkeypatch.setattr(desktop, "find", lambda sel, action="find", text="", mouse=None: calls.append((action, mouse)) or {"name": "x"})
    call("desktop.click", selector="name=x")
    call("desktop.click", selector="name=x", double=True)
    call("desktop.click", selector="name=x", button="right")
    call("desktop.hover", selector="name=x")
    call("desktop.scroll", selector="name=x", mode="up", amount=3)
    call("desktop.scroll", selector="name=x", mode="element")
    assert [c[0] for c in calls] == ["click", "mouse", "mouse", "hover", "wheel", "reveal"]
    assert calls[1][1] == {"button": "left", "clicks": 2} and calls[2][1] == {"button": "right", "clicks": 1}
    assert calls[4][1] == {"direction": "up", "amount": 3}


def test_vision_scroll_until(monkeypatch):
    seen = {"n": 0}
    monkeypatch.setattr(vision, "mouse_wheel", lambda d, a: seen.update(n=seen["n"] + 1))
    monkeypatch.setattr(vision, "locate", lambda *a: {"x": 1} if seen["n"] >= 2 else None)
    monkeypatch.setattr(vision.time, "sleep", lambda s: None)
    call("vision.scroll", image="x.png", times=5)
    assert seen["n"] == 2
    seen["n"] = -100
    with pytest.raises(RuntimeError, match="Прокрутили 5 раз"):
        call("vision.scroll", image="x.png", times=5)


@pytest.mark.skipif(os.name != "nt", reason="нужны окна Windows")
def test_windows_mouse(tmp_path):
    import subprocess
    import time

    script = tmp_path / "form.ps1"
    script.write_text('''
Add-Type -AssemblyName System.Windows.Forms
$f = New-Object Windows.Forms.Form; $f.Text = "GebRPA mouse form"; $f.Width = 420; $f.Height = 320; $f.TopMost = $true
$t = New-Object Windows.Forms.TextBox; $t.Left = 20; $t.Top = 20; $t.Width = 200
$b = New-Object Windows.Forms.Label; $b.Text = "Target"; $b.Left = 20; $b.Top = 60; $b.Width = 120; $b.Height = 30
$b.Add_MouseDoubleClick({ $t.Text = "double" })
$b.Add_MouseClick({ param($s, $e) if ($e.Button -eq "Right") { $t.Text = "right" } })
$l = New-Object Windows.Forms.ListBox; $l.Left = 20; $l.Top = 110; $l.Width = 200; $l.Height = 120
1..200 | ForEach-Object { [void]$l.Items.Add("Row $_") }
$f.Controls.AddRange(@($t, $b, $l)); [void]$f.ShowDialog()
''', encoding="utf-8")
    proc = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)])
    win = "window=GebRPA mouse form; "

    def text():
        return desktop.find(win + "role=edit")["value"]

    def until(expected):
        end = time.time() + 5
        while time.time() < end and text() != expected:
            time.sleep(0.2)
        assert text() == expected

    def first_visible():
        shown = [el for el in desktop._uia_find(desktop.parse_selector(win + "role=listitem")) if el.is_visible()]
        return min(int(el.element_info.name.split()[1]) for el in shown)

    try:
        call("desktop.wait", selector=win + "name=Target", timeout=60)
        call("desktop.click", selector=win + "name=Target", button="right")
        until("right")
        call("desktop.click", selector=win + "name=Target", double=True)
        until("double")
        call("desktop.hover", selector=win + "name=Target")
        assert first_visible() == 1
        call("desktop.scroll", selector=win + "role=list", mode="down", amount=5)
        time.sleep(0.5)
        assert first_visible() > 3
        call("desktop.scroll", selector=win + "name=Row 150", mode="element")
        time.sleep(0.5)
        assert 130 < first_visible() <= 150
        call("desktop.click", selector=win + "name=Row 3", button="right")  # до строки выше по списку — тоже сам
        assert first_visible() <= 3
    finally:
        proc.kill()


# ---------------------------------------------------------------- почему запуск ждёт
@pytest.fixture()
def db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from orchestrator.models import Base

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def test_waiting_reason(db):
    from orchestrator.models import Job, Robot, utcnow
    from orchestrator.services import waiting_reason

    job = Job(process_name="п", process_version=1, definition={}, status="queued", required_tags=["web"])
    db.add(job)
    db.commit()

    def reason():
        db.commit()
        return waiting_reason(db, job)

    assert reason()["code"] == "no_robots" and reason()["need_robot"]
    r = Robot(name="r1", tags=["web"], last_seen=utcnow() - dt.timedelta(hours=1))
    db.add(r)
    assert reason()["code"] == "offline" and "r1" in reason()["text"]
    r.last_seen = utcnow()
    assert reason()["code"] == "soon" and not reason()["need_robot"]
    r.current_job_id = 77
    assert reason()["code"] == "busy" and "#77" in reason()["text"]
    job.required_tags = ["citrix", "web"]
    assert reason()["code"] == "tags" and reason()["tags"] == ["citrix"]
    job.required_tags, r.tags = ["desktop"], ["web", "desktop=locked"]
    assert reason()["code"] == "desktop"
    job.robot_name = "другой"
    assert reason()["code"] == "robot_offline"
    job.status = "running"
    assert reason() is None


def test_start_refuses_open_network(monkeypatch, capsys):
    from orchestrator import local, models

    class Empty:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, *a):
            return self

        def first(self):
            return None

    monkeypatch.delenv("RPA_TOKEN", raising=False)
    monkeypatch.setattr(models, "SessionLocal", Empty)
    assert local.start("0.0.0.0", 1, "", "web") == 2
    assert "create-user" in capsys.readouterr().err
