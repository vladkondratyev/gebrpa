"""Личные роботы: безопасные выражения, политика, права, публикация и приложение на компьютере сотрудника."""
from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
import time

import pytest

os.environ.setdefault("RPA_DATABASE_URL", f"sqlite:///{tempfile.NamedTemporaryFile(suffix='.db', delete=False).name}")
os.environ.setdefault("RPA_TOKEN", "test-token")

from rpa_engine import Context, catalog, run_process  # noqa: E402
from rpa_engine.policy import RULES, Guard, PolicyViolation, assess, check_folder, host_of, normalize, rule_for  # noqa: E402
from rpa_engine.safe_expr import UnsafeExpression, evaluate  # noqa: E402


def flow(*blocks, variables=(), edges=()):
    """Процесс из блоков подряд: (тип, параметры)."""
    nodes = [{"id": "s", "type": "core.start", "params": {}}]
    nodes += [{"id": f"n{i}", "type": t, "params": p} for i, (t, p) in enumerate(blocks)]
    nodes.append({"id": "e", "type": "core.end", "params": {}})
    links = [{"source": a["id"], "sourceHandle": "out", "target": b["id"]} for a, b in zip(nodes, nodes[1:])]
    return {"variables": list(variables), "outputs": ["x"], "nodes": nodes, "edges": links + list(edges)}


def run(definition, rules=None, **vars_):
    ctx = Context()
    ctx.policy = Guard(rules or {})
    return run_process(definition, vars_, ctx)


# ---------------------------------------------------------------- выражения
def ev(expr, **v):
    return evaluate(expr, v, lambda n: "пароль")


def test_safe_expressions_do_everyday_things():
    assert ev("sum(r['Сумма'] for r in rows if r['Сумма'] > порог)", rows=[{"Сумма": 5}, {"Сумма": 50}], порог=10) == 50
    assert ev("f'{x:.2f}'", x=1.5) == "1.50" and ev("'{:.1f} руб'.format(x)", x=2) == "2.0 руб"
    assert ev("os.path.basename(p)", p="/a/b.txt") == "b.txt"
    assert ev("(today() + datetime.timedelta(days=1)).strftime('%d')")
    assert ev("datetime.datetime.strptime('01.02.2026', '%d.%m.%Y').month") == 2
    assert ev("json.loads('{\"a\": 1}')['a']") == 1 and ev("re.sub('а', 'б', 'мама')") == "мбмб"
    assert ev("secret('x')") == "пароль"


@pytest.mark.parametrize("expr", [
    "os.system('id')", "__import__('os')", "open('/etc/passwd').read()", "eval('1')", "exec('1')", "getattr(x, 'a')",
    "().__class__.__bases__[0].__subclasses__()", "json.codecs.open('x')", "re.enum.sys.modules", "datetime.sys",
    "(i for i in [1]).gi_frame.f_back", "'{0.__class__}'.format(x)", "tpl.format(x)", "str.format('{0.__class__}', x)",
    "'{0[a]}'.format(x)", "type(x)", "globals()", "vars()", "breakpoint()", "input()", "__builtins__['open']",
    "'{a:{b.c}}'.format(a=1, b=x)", "lambda: (yield)", "print(1)", "os.environ"])
def test_escape_attempts_fail(expr):
    with pytest.raises((UnsafeExpression, NameError, AttributeError)):
        ev(expr, x=1, tpl="{0.__class__}")


def test_process_variable_cannot_replace_builtins():
    with pytest.raises(NameError):
        ev("input()", __builtins__={"input": input})


def test_ordinary_robots_keep_full_python():
    r = run_process(flow(("core.set_variable", {"name": "x", "value": "{{ os.getcwd() }}"})), {}, Context())
    assert r.status == "success" and r.outputs["x"] == os.getcwd()


# ---------------------------------------------------------------- политика
def test_every_builtin_block_is_classified():
    """Новый блок обязан попасть в таблицу рисков: иначе личным роботам он недоступен как неизвестный."""
    known = [b["type"] for b in catalog() if not (rule_for(b["type"]).server and b["type"] not in RULES)]
    from rpa_engine.registry import loaded_packages

    packaged = {t for p in loaded_packages().values() for t in p["types"]}
    assert {b["type"] for b in catalog()} - set(known) - packaged == set()


@pytest.mark.parametrize("block,level", [
    (("excel.open", {"path": "a.xlsx"}), "green"), (("http.request", {"url": "https://a.ru"}), "green"),
    (("http.request", {"url": "https://a.ru", "method": "POST"}), "yellow"),
    (("email.send", {"host": "mail.ru", "username": "u", "to": "a"}), "yellow"),
    (("core.python", {"code": "x = 1"}), "red"), (("ai.ask", {"prompt": "?", "result": "x"}), "red"),
    (("db.query", {"connection": "sqlite:///a.db", "sql": "SELECT 1", "result": "x"}), "yellow"),
    (("db.query", {"connection": "sqlite:///a.db", "sql": "WITH a AS (SELECT 1) DELETE FROM t", "result": "x"}), "red"),
    (("ocr.recognize", {"file": "a.png", "engine": "ai", "result": "x"}), "red"),
    (("desktop.launch", {"app": "C:\\Windows\\System32\\cmd.exe"}), "red"),
    (("desktop.launch", {"app": "calc & powershell"}), "red"), (("desktop.launch", {"app": "excel"}), "green"),
    (("core.log", {"message": "{{ os.system('id') }}"}), "red"), (("нет.такого", {}), "red")])
def test_traffic_light(block, level):
    res = assess(flow(block))
    assert res["level"] == level, res
    assert bool(res["violations"]) == (level == "red")


def test_allow_turns_red_into_approval():
    d = flow(("core.python", {"code": "x = 1"}))
    res = assess(d, {"allow": ["core.python"]})
    assert not res["violations"] and res["level"] == "red"
    assert run(d, {"allow": ["core.python"]}).outputs["x"] == 1
    assert assess(d, {"allow": ["core.*"], "deny": ["core.python"]})["violations"]


@pytest.mark.parametrize("url,ok", [
    ("https://corp.ru/a", True), ("https://crm.corp.ru", True), ("https://evilcorp.ru", False), ("https://corp.ru.evil.ru", False),
    ("https://corp.ru@evil.ru", False), ("https://evil.ru\\@corp.ru", False), ("file:///etc/passwd", False),
    ("javascript:alert(1)", False), ("https://evil.ru#corp.ru", False), ("//evil.ru", False), ("corp.ru:8080/x", True)])
def test_hosts(url, ok):
    d = flow(("web.goto", {"url": url}))
    assert (not assess(d, {"hosts": ["corp.ru"]})["violations"]) == ok


def test_critical_system_is_red_even_without_host_list():
    assert assess(flow(("web.goto", {"url": "https://abs.corp.ru"})), {"critical": ["abs.corp.ru"]})["violations"]
    assert assess(flow(("desktop.click", {"selector": "app=1cv8.exe; role=button; name=OK"})), {"critical": ["1cv8"]})["violations"]


def test_host_of_connection_strings():
    assert host_of("postgresql+psycopg://u:p@db.corp.ru:5432/x") == "db.corp.ru" and host_of("smtp.corp.ru") == "smtp.corp.ru"


def test_folders(tmp_path):
    inside, outside = tmp_path / "in", tmp_path / "out"
    inside.mkdir(), outside.mkdir()
    rules = normalize({"folders": [str(inside)]})
    check_folder(rules, str(inside / "new" / "a.txt"))
    os.symlink(outside, inside / "link")
    for bad in (outside / "a", inside / ".." / "out" / "a", inside / "link" / "a", str(inside) + "-2/a"):
        with pytest.raises(PolicyViolation):
            check_folder(rules, str(bad))


def test_computed_values_are_checked_at_run_time(tmp_path):
    target = tmp_path / "чужое.txt"
    d = flow(("files.write_text", {"path": "{{ p }}", "content": "!"}))
    rules = {"folders": [str(tmp_path / "ok")]}
    assert not assess(d, rules)["violations"]  # до запуска путь неизвестен
    r = run(d, rules, p=str(target))
    assert r.status == "failed" and r.policy_violation and not target.exists()
    assert run(d, rules, p=str(tmp_path / "ok" / "a.txt")).status == "success"


def test_error_branch_does_not_swallow_violation(tmp_path):
    d = flow(("files.write_text", {"path": "/x/y", "content": ""}), edges=[{"source": "n0", "sourceHandle": "error", "target": "e"}])
    r = run(d, {"folders": [str(tmp_path)]})
    assert r.status == "failed" and r.policy_violation


def test_send_limit_and_redirect():
    import httpx

    g = Guard({"max_sends": 2})
    from rpa_engine.registry import get_block

    for _ in range(2):
        g.before(Context(), get_block("notify.webhook"), {"url": "https://a.ru"})
    with pytest.raises(PolicyViolation, match="не больше 2"):
        g.before(Context(), get_block("notify.webhook"), {"url": "https://a.ru"})
    with pytest.raises(PolicyViolation):  # редирект на чужой сервер
        Guard({"hosts": ["corp.ru"]}).check_request(httpx.Request("GET", "https://evil.ru"))


@pytest.mark.parametrize("bad", [{"hosts": "corp.ru"}, {"max_sends": -1}, {"max_sends": True}, {"что": 1}, {"approval": "x"},
                                 {"grant_days": 0}, {"hosts": ["https://corp.ru"]}])
def test_bad_rules(bad):
    with pytest.raises(ValueError):
        normalize(bad)


# ---------------------------------------------------------------- сервер и приложение
ROOT = {"Authorization": "Bearer test-token"}


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from orchestrator.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def people(client):
    out = {}
    for name, role in (("op1", "operator"), ("op2", "operator"), ("dev1", "developer"), ("view1", "viewer")):
        client.post("/api/users", headers=ROOT, json={"username": name, "role": role, "password": "пароль-12345"})
        r = client.post("/api/auth/login", json={"username": name, "password": "пароль-12345"})
        out[name] = {"Authorization": f"Bearer {r.json()['token']}"}
    return out


class MemoryVault(dict):
    def set(self, k, v):
        self[k] = v

    def delete(self, k):
        self.pop(k, None)


def policies(client):
    return client.get("/api/desktop/policies", headers=ROOT).json()["policies"]


@pytest.fixture
def enabled(client, people):
    for p in policies(client):
        client.delete(f"/api/desktop/policies/{p['id']}", headers=ROOT)
    r = client.post("/api/desktop/policies", headers=ROOT, json={"name": "Все", "rules": {}})
    assert r.status_code == 201 and r.json()["is_default"]
    return r.json()


def station(client, headers, folder):
    from gebrpa_desktop.station import Station
    from gebrpa_desktop.store import Store

    st = Station(Store(folder, MemoryVault()))
    st._http = lambda server, token="": _Http(client, token)
    code = client.post("/api/desktop/code", headers=headers).json()["code"]
    st.connect("https://rpa.test", code.lower())
    return st


class _Http:
    """httpx.Client с токеном устройства поверх TestClient."""

    def __init__(self, client, token):
        self.c, self.h = client, {"Authorization": f"Bearer {token}"} if token else {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def post(self, path, json=None):
        return self.c.post(path, json=json, headers=self.h)


def make(client, headers, name, definition, **kw):
    r = client.post("/api/processes", headers=headers, json={"name": name, "definition": definition, **kw})
    assert r.status_code == 201, r.text
    return r.json()


GREEN = flow(("core.set_variable", {"name": "x", "value": "готово"}))
YELLOW = flow(("notify.webhook", {"url": "https://hook.corp.ru"}))


def test_disabled_by_default(client, people):
    for p in policies(client):
        client.delete(f"/api/desktop/policies/{p['id']}", headers=ROOT)
    assert client.post("/api/processes", headers=people["op1"], json={"name": "нельзя"}).status_code == 403
    assert client.post("/api/desktop/code", headers=people["op1"]).status_code == 403
    assert client.get("/api/picker/targets", headers=people["op1"]).status_code == 403
    assert not client.get("/api/desktop/overview", headers=people["op1"]).json()["enabled"]


def test_ownership(client, people, enabled):
    p = make(client, people["op1"], "Мой робот", GREEN)
    assert p["level"] == "personal" and p["owner"] == "op1" and p["can_edit"]
    url = f"/api/processes/{p['id']}"
    for who in ("op2", "view1"):
        assert all(x["id"] != p["id"] for x in client.get("/api/processes", headers=people[who]).json())
        for path in ("", "/versions", "/export", "/environments", "/diff?a=1"):
            assert client.get(url + path, headers=people[who]).status_code == 404, path
        assert client.put(url, headers=people[who], json={"name": "x"}).status_code in (403, 404)
        assert client.delete(url, headers=people[who]).status_code in (403, 404)
    assert client.get(url, headers=people["dev1"]).status_code == 200  # ему согласовывать
    assert client.put(url, headers=people["dev1"], json={"name": "x"}).status_code == 403
    assert client.put(url, headers=people["op1"], json={"name": "Мой робот", "definition": YELLOW}).json()["version"] == 2
    assert client.post("/api/processes", headers=people["op1"], json={"name": "общий", "personal": False}).status_code == 403
    common = make(client, people["dev1"], "Общий процесс", GREEN)
    assert common["level"] == "corporate"
    assert client.put(f"/api/processes/{common['id']}", headers=people["op1"], json={"name": "x"}).status_code == 403


def test_personal_never_runs_on_server(client, people, enabled):
    p = make(client, people["op1"], "Не для сервера", GREEN)
    pid = p["id"]
    assert client.post(f"/api/processes/{pid}/run", headers=people["op1"], json={}).status_code == 409
    assert client.post("/api/schedules", headers=ROOT, json={"process_id": pid, "cron": "0 9 * * *"}).status_code == 409
    assert client.post("/api/triggers", headers=ROOT, json={"name": "т", "kind": "webhook", "process_id": pid}).status_code == 409
    assert client.post("/api/queues", headers=ROOT, json={"name": "оч", "process_id": pid}).status_code == 409
    assert client.post("/api/agent/run", headers=ROOT, json={"name": p["name"]}).status_code == 409
    assert client.post(f"/api/processes/{pid}/releases", headers=ROOT, json={"env": "prod"}).status_code == 409


def test_green_robot_end_to_end(client, people, enabled, tmp_path):
    p = make(client, people["op1"], "Зелёный", GREEN, minutes_saved=30)
    st = station(client, people["op1"], tmp_path)
    assert p["id"] not in st.grants()
    r = client.post(f"/api/desktop/processes/{p['id']}/publish", headers=people["op1"], json={}).json()
    assert r["status"] == "approved" and r["robot"]["state"] == "active"
    st.sync()
    uid = st.start(p["id"])
    st.wait(10)
    assert st.store.history()[0]["status"] == "success" and "завершён успешно" in st.store.run_log(uid)
    jobs = client.get(f"/api/jobs?process_id={p['id']}", headers=people["op1"]).json()
    assert len(jobs) == 1 and jobs[0]["source"] == "desktop" and jobs[0]["status"] == "success" and jobs[0]["outputs"] == {}
    assert client.get(f"/api/jobs/{jobs[0]['id']}", headers=people["op2"]).status_code == 404
    assert client.get(f"/api/jobs/{jobs[0]['id']}/logs", headers=people["op2"]).status_code == 404
    assert all(j["id"] != jobs[0]["id"] for j in client.get("/api/jobs", headers=people["op2"]).json())
    # повторная отправка того же итога дубля не даёт
    h = st.store.history()[0]
    st.store.save("outbox", [{k: h[k] for k in ("uid", "process_id", "version", "status", "started_at", "finished_at", "trigger")}])
    st.flush()
    assert len(client.get(f"/api/jobs?process_id={p['id']}", headers=ROOT).json()) == 1 and st.store.load("outbox", []) == []
    reg = next(x for x in client.get("/api/desktop/registry", headers=people["dev1"]).json()["robots"] if x["id"] == p["id"])
    assert reg["runs"] == 1 and reg["hours_saved"] == 0.5
    names = [x["name"] for x in client.get("/api/analytics", headers=people["view1"]).json()["processes"]]
    assert "Роботы сотрудников" in names and "Зелёный" not in names


def test_yellow_robot_needs_another_person(client, people, enabled, tmp_path):
    p = make(client, people["op1"], "Жёлтый", YELLOW)
    r = client.post(f"/api/desktop/processes/{p['id']}/publish", headers=people["op1"], json={"comment": "для отчёта"}).json()
    assert r["status"] == "pending" and r["robot"]["state"] == "pending"
    rid = r["robot"]["release_id"]
    st = station(client, people["op1"], tmp_path)
    assert not st.state()["robots"][-1]["ready"] or p["id"] not in st.grants()
    assert client.post(f"/api/releases/{rid}/approve", headers=people["op1"], json={}).status_code == 403
    assert client.get(f"/api/releases/{rid}", headers=people["op2"]).status_code == 404
    assert client.get(f"/api/releases/{rid}", headers=people["dev1"]).json()["check"]["level"] == "yellow"
    assert client.post(f"/api/releases/{rid}/approve", headers=people["dev1"], json={}).status_code == 200
    st.sync()
    assert p["id"] in st.grants()
    # новая версия тоже ждёт согласования, а прежняя продолжает работать
    client.put(f"/api/processes/{p['id']}", headers=people["op1"], json={"name": "Жёлтый", "definition": flow(("notify.webhook", {"url": "https://b.ru"}))})
    client.post(f"/api/desktop/processes/{p['id']}/publish", headers=people["op1"], json={})
    st.sync()
    assert st.grants()[p["id"]]["version"] == 1


def test_red_robot_is_refused(client, people, enabled):
    p = make(client, people["op1"], "Красный", flow(("core.python", {"code": "x = 1"})))
    r = client.post(f"/api/desktop/processes/{p['id']}/publish", headers=people["op1"], json={})
    assert r.status_code == 422 and "произвольный код" in r.json()["detail"]["message"]


def test_stricter_policy_revokes(client, people, enabled, tmp_path):
    p = make(client, people["op1"], "Сайт", flow(("http.request", {"url": "https://a.ru", "result": "x"})))
    client.post(f"/api/desktop/processes/{p['id']}/publish", headers=people["op1"], json={})
    st = station(client, people["op1"], tmp_path)
    assert p["id"] in st.grants()
    put = lambda rules: client.put(f"/api/desktop/policies/{enabled['id']}", headers=ROOT, json={"name": "Все", "rules": rules})  # noqa: E731
    put({"hosts": ["corp.ru"]})
    st.sync()
    assert p["id"] not in st.grants() and "a.ru" in next(r for r in st.state()["robots"] if r["id"] == p["id"])["problem"]
    put({"approval": "always"})
    st.sync()
    assert p["id"] not in st.grants()
    put({})
    st.sync()
    assert p["id"] in st.grants()
    assert client.post(f"/api/desktop/processes/{p['id']}/stop", headers=people["dev1"], json={"reason": "проверка"}).status_code == 403
    client.post(f"/api/desktop/processes/{p['id']}/stop", headers=ROOT, json={"reason": "проверка"})
    st.sync()
    assert p["id"] not in st.grants()


def test_group_policy(client, people, enabled):
    r = client.post("/api/desktop/policies", headers=ROOT, json={"name": "Бухгалтерия", "users": ["op2"], "rules": {"deny": ["http.*"]}})
    assert r.status_code == 201 and not r.json()["is_default"]
    assert client.post("/api/desktop/policies", headers=ROOT, json={"name": "Ещё", "users": ["op2"]}).status_code == 409
    d = flow(("http.request", {"url": "https://a.ru", "result": "x"}))
    for who, code in (("op1", 201), ("op2", 422)):
        p = make(client, people[who], f"HTTP {who}", d)
        assert client.post(f"/api/desktop/processes/{p['id']}/publish", headers=people[who], json={}).status_code == code
    assert client.post("/api/desktop/policies", headers=people["dev1"], json={"name": "x"}).status_code == 403


def test_tampering_foreign_device_and_expiry(client, people, enabled, tmp_path):
    from gebrpa_desktop.station import StationError

    p = make(client, people["op1"], "Подпись", GREEN)
    client.post(f"/api/desktop/processes/{p['id']}/publish", headers=people["op1"], json={})
    a, b = station(client, people["op1"], tmp_path / "a"), station(client, people["op1"], tmp_path / "b")
    good = a.store.load("grants", [])
    b.store.save("grants", good)  # разрешение другого компьютера
    assert b.grants() == {}
    a.store.save("grants", [{**g, "payload": g["payload"].replace("готово", "подмена")} for g in good])
    assert p["id"] not in a.grants()
    with pytest.raises(StationError):
        a.start(p["id"])
    a.store.save("grants", good)
    a.clock = lambda: time.time() + 31 * 86400
    with pytest.raises(StationError, match="давно не связывался"):
        a.start(p["id"])
    a._remember_time()
    a.clock = time.time  # часы перевели назад
    with pytest.raises(StationError, match="Часы"):
        a.start(p["id"])
    a.sync()
    a.start(p["id"])
    a.wait(10)
    assert a.store.history()[0]["status"] == "success"


def test_device_token_opens_nothing_else(client, people, enabled, tmp_path):
    st = station(client, people["op1"], tmp_path)
    h = {"Authorization": f"Bearer {st.store.vault['device-token']}"}
    for method, path in (("get", "/api/processes"), ("get", "/api/secrets"), ("post", "/api/agent/claim"), ("get", "/api/agent/packages"),
                         ("get", "/api/desktop/overview"), ("post", "/api/desktop/code")):
        assert getattr(client, method)(path, headers=h).status_code == 401, path
    for user in people.values():
        assert client.post("/api/desktop/sync", headers=user, json={}).status_code == 401


def test_fired_employee_and_revoked_device(client, people, enabled, tmp_path):
    from gebrpa_desktop.station import StationError

    client.post("/api/users", headers=ROOT, json={"username": "gone", "role": "operator", "password": "пароль-12345"})
    h = {"Authorization": "Bearer " + client.post("/api/auth/login", json={"username": "gone", "password": "пароль-12345"}).json()["token"]}
    p = make(client, h, "Робот уволенного", GREEN)
    client.post(f"/api/desktop/processes/{p['id']}/publish", headers=h, json={})
    st = station(client, h, tmp_path)
    uid = next(u["id"] for u in client.get("/api/users", headers=ROOT).json() if u["username"] == "gone")
    assert client.put(f"/api/users/{uid}", headers=ROOT, json={"username": "gone", "role": "operator", "active": False}).status_code == 200
    with pytest.raises(StationError, match="отключил"):
        st.sync()
    assert not st.connected and st.store.load("grants", []) == [] and "device-token" not in st.store.vault
    moved = client.post(f"/api/desktop/processes/{p['id']}/owner", headers=ROOT, json={"username": "op2"}).json()
    assert moved["owner"] == "op2" and moved["state"] == "draft"
    st2 = station(client, people["op2"], tmp_path / "2")
    did = st2.link["device_id"]
    assert client.delete(f"/api/desktop/devices/{did}", headers=people["op1"]).status_code == 404
    assert client.delete(f"/api/desktop/devices/{did}", headers=people["op2"]).status_code == 204
    with pytest.raises(StationError):
        st2.sync()


def test_offline_run_secrets_and_masking(client, people, enabled, tmp_path):
    from gebrpa_desktop.station import StationError

    p = make(client, people["op1"], "Без связи", flow(("core.fail", {"message": "Клиент Иванов Иван, паспорт 4509 123456, {{ secret('crm') }}"})))
    r = client.post(f"/api/desktop/processes/{p['id']}/publish", headers=people["op1"], json={}).json()
    assert r["status"] == "pending"  # упоминание паспорта — персональные данные
    client.post(f"/api/releases/{r['robot']['release_id']}/approve", headers=people["dev1"], json={})
    st = station(client, people["op1"], tmp_path)
    with pytest.raises(StationError, match="crm"):
        st.start(p["id"])
    st.set_secret("crm", "тайна-123")
    online, st._http = st._http, lambda *a, **k: (_ for _ in ()).throw(__import__("httpx").ConnectError("нет сети"))
    uid = st.start(p["id"])
    st.wait(10)
    assert "тайна-123" not in st.store.run_log(uid) and len(st.store.load("outbox", [])) == 1
    assert "Иванов" in st.store.history()[0]["error"]  # на своём компьютере — полный текст
    st._http = online
    st.sync()
    job = client.get(f"/api/jobs?process_id={p['id']}", headers=ROOT).json()[0]
    assert job["status"] == "failed" and not any(s in job["error"] for s in ("Иванов", "123456", "тайна"))


def test_violation_is_audited(client, people, enabled, tmp_path):
    p = make(client, people["op1"], "Нарушитель", flow(("files.write_text", {"path": "{{ p }}", "content": ""}), variables=[{"name": "p", "default": "/nope/x"}]))
    client.put(f"/api/desktop/policies/{enabled['id']}", headers=ROOT, json={"name": "Все", "rules": {"folders": [str(tmp_path)]}})
    assert client.post(f"/api/desktop/processes/{p['id']}/publish", headers=people["op1"], json={}).status_code == 201
    st = station(client, people["op1"], tmp_path / "st")
    st.start(p["id"])
    st.wait(10)
    assert any(a["action"] == "desktop.policy_violation" for a in client.get("/api/audit", headers=ROOT).json())


def test_schedule(client, people, enabled, tmp_path):
    from gebrpa_desktop.station import StationError

    p = make(client, people["op1"], "Робот с расписанием", GREEN)
    client.post(f"/api/desktop/processes/{p['id']}/publish", headers=people["op1"], json={})
    st = station(client, people["op1"], tmp_path)
    for bad in ("каждый день", "* * * * * *", "99 9 * * *"):
        with pytest.raises(StationError):
            st.set_schedule(p["id"], bad)
    st.set_schedule(p["id"], "0 9 * * *")
    day = dt.datetime.now().replace(hour=8, minute=59, second=0, microsecond=0) + dt.timedelta(days=1)
    st.clock = lambda: day.timestamp()
    st.tick()
    assert not st.store.history()
    st.clock = lambda: day.timestamp() + 90
    st.tick()
    st.wait(10)
    assert [h["trigger"] for h in st.store.history()] == ["schedule"]
    st.tick()
    assert len(st.store.history()) == 1
    st.clock = lambda: day.timestamp() + 86400 + 4 * 3600  # компьютер спал в 9:00
    st.tick()
    st.wait(5)
    assert len(st.store.history()) == 1


def test_promote_and_backup(client, people, enabled):
    from orchestrator.backup import build_backup
    from orchestrator.models import SessionLocal

    p = make(client, people["op1"], "На вырост", GREEN)
    with SessionLocal() as db:
        import io
        import zipfile

        data = json.loads(zipfile.ZipFile(io.BytesIO(build_backup(db))).read("backup.json"))
    saved = next(x for x in data["processes"] if x["name"] == "На вырост")
    assert saved["level"] == "personal" and saved["owner"] == "op1" and data["desktop_policies"]
    assert client.post(f"/api/desktop/processes/{p['id']}/promote", headers=people["dev1"]).status_code == 403
    assert client.post(f"/api/desktop/processes/{p['id']}/promote", headers=ROOT).json()["level"] == "corporate"
    assert client.put(f"/api/processes/{p['id']}", headers=people["op1"], json={"name": "x"}).status_code == 403
    job = client.post(f"/api/processes/{p['id']}/run", headers=people["op1"], json={})
    assert job.status_code == 201
    client.post(f"/api/jobs/{job.json()['id']}/cancel", headers=ROOT)


def test_palette_and_templates_follow_policy(client, people, enabled):
    r = client.get("/api/desktop/palette", headers=people["op1"]).json()
    assert "core.python" in r["blocked"] and "ai.ask" in r["blocked"] and "excel.open" not in r["blocked"]
    assert r["templates"] and all(t.count("/") == 1 for t in r["templates"])


@pytest.mark.skipif(os.name == "nt", reason="на Windows — реестр, проверяется самотестом сборки")
def test_autostart(tmp_path, monkeypatch):
    from gebrpa_desktop import autostart

    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert not autostart.enabled(tmp_path)
    autostart.set_enabled(True, tmp_path)
    assert autostart.enabled(tmp_path) and "--hidden" in autostart._file(tmp_path).read_text()
    autostart.set_enabled(False, tmp_path)
    autostart.set_enabled(False, tmp_path)
    assert not autostart.enabled(tmp_path)


def test_wrong_code(client, people, enabled):
    assert client.post("/api/desktop/connect", json={"code": "ZZZZ-ZZZZ"}).status_code == 403
    code = client.post("/api/desktop/code", headers=people["op1"]).json()["code"]
    assert client.post("/api/desktop/connect", json={"code": code}).status_code == 200
    assert client.post("/api/desktop/connect", json={"code": code}).status_code == 403  # одноразовый
