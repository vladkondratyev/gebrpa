"""0.15: пауза на сбое и выполнение отдельного блока, путь по блокам, «Повторить», папки и последний запуск."""
from __future__ import annotations

import datetime as dt
import os
import tempfile
import threading
import time

import pytest

os.environ.setdefault("RPA_DATABASE_URL", f"sqlite:///{tempfile.NamedTemporaryFile(suffix='.db', delete=False).name}")
os.environ.setdefault("RPA_TOKEN", "test-token")

from fastapi.testclient import TestClient  # noqa: E402

from orchestrator.main import app  # noqa: E402
from orchestrator.models import Job, SessionLocal, utcnow  # noqa: E402
from rpa_engine import Context, run_process  # noqa: E402
from rpa_engine.debug import Debugger  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app, headers={"Authorization": "Bearer test-token"}) as c:
        yield c


def chain(*blocks, outputs=(), variables=()):
    """Процесс «Старт → блоки подряд → Конец»; блок — (id, тип, параметры)."""
    nodes = [("s", "core.start", {}), *blocks, ("e", "core.end", {})]
    return {"variables": list(variables), "outputs": list(outputs),
            "nodes": [{"id": i, "type": t, "params": p} for i, t, p in nodes],
            "edges": [{"source": a[0], "sourceHandle": "out", "target": b[0]} for a, b in zip(nodes, nodes[1:])]}


def setvar(i, name, value):
    return i, "core.set_variable", {"name": name, "value": value}


def debug(definition, **kw):
    dbg, ctx, box = Debugger(**kw), Context(), {}
    ctx.debugger = dbg
    t = threading.Thread(target=lambda: box.update(r=run_process(definition, {}, ctx)), daemon=True)
    t.start()
    return dbg, ctx, box, t


def test_pause_on_error_fix_and_retry():
    d = chain(setvar("a", "x", "{{ 1 }}"), setvar("b", "y", "{{ нет_такой + 1 }}"), setvar("c", "z", "{{ y + 1 }}"), outputs=["y", "z"])
    dbg, ctx, box, t = debug(d, pause_on_error=True)
    assert dbg.wait_paused() and dbg.current == "b" and "нет_такой" in dbg.paused_error
    dbg.command("jump", node="b", params={"b": {"name": "y", "value": "{{ x + 1 }}"}})
    dbg.wait_running()
    assert dbg.wait_paused() and dbg.current == "c" and dbg.paused_error is None  # блок выполнен, пауза перед следующим
    assert ctx.vars["y"] == 2
    dbg.command("continue")
    t.join(5)
    assert box["r"].status == "success" and box["r"].outputs == {"y": 2, "z": 3}
    assert next(p for p in box["r"].path if p["node"] == "b") | {"ms": 0} == {"node": "b", "runs": 2, "ms": 0, "errors": 1, "status": "ok"}


def test_pause_on_error_give_up_and_stop():
    d = chain(("f", "core.fail", {"message": "стоп"}))
    dbg, _, box, t = debug(d, pause_on_error=True)
    assert dbg.wait_paused()
    dbg.command("continue")
    t.join(5)
    assert box["r"].status == "failed" and box["r"].failed_node == "f"
    dbg, _, box, t = debug(d, pause_on_error=True)
    assert dbg.wait_paused()
    dbg.command("stop")
    t.join(5)
    assert box["r"].status == "cancelled"


def test_jump_back_and_forward():
    d = chain(setvar("a", "n", "{{ (n if n else 0) + 1 }}"), setvar("b", "m", "{{ n }}"), setvar("c", "k", "1"),
              outputs=["n", "m"], variables=[{"name": "n", "default": 0}])
    dbg, ctx, box, t = debug(d, breakpoints={"b"})
    assert dbg.wait_paused()
    with pytest.raises(ValueError):
        dbg.command("jump", node="нет")
    dbg.command("jump", node="a")  # ещё раз
    dbg.wait_running()
    assert dbg.wait_paused() and dbg.current == "b" and ctx.vars["n"] == 2
    dbg.command("jump", node="c")  # мимо b
    dbg.wait_running()
    assert dbg.wait_paused() and dbg.current == "e"
    dbg.command("run_from", node="b")  # назад к b и дальше без остановок
    t.join(5)
    assert box["r"].outputs == {"n": 2, "m": 2}


def test_jump_only_on_pause():
    dbg = Debugger()
    dbg.nodes = {"a": {}}
    with pytest.raises(ValueError):
        dbg.command("jump", node="a")


def test_path_is_aggregated_in_loops():
    d = {"variables": [], "outputs": [],
         "nodes": [{"id": "s", "type": "core.start"}, {"id": "l", "type": "core.for_each", "params": {"collection": "range(50)", "item": "i"}},
                   {"id": "b", "type": "core.set_variable", "params": {"name": "x", "value": "{{ i }}"}}],
         "edges": [{"source": "s", "target": "l"}, {"source": "l", "sourceHandle": "body", "target": "b"}]}
    path = run_process(d).path
    assert [(p["node"], p["runs"], p["status"]) for p in path] == [("s", 1, "ok"), ("l", 51, "ok"), ("b", 50, "ok")]


# ---------------------------------------------------------------- API
def test_debug_api_jump(client):
    d = chain(setvar("b", "y", "{{ нет_такой }}"), outputs=["y"])
    st = client.post("/api/debug", json={"definition": d, "pause_on_error": True, "sandbox": {}}).json()
    for _ in range(50):
        if st["status"] == "paused":
            break
        time.sleep(0.05)
        st = client.get(f"/api/debug/{st['id']}").json()
    assert st["status"] == "paused" and st["paused_error"] and st["can_jump"]
    url = f"/api/debug/{st['id']}/command"
    assert client.post(url, json={"action": "jump", "node": "нет"}).status_code == 422
    st = client.post(url, json={"action": "jump", "node": "b", "params": {"b": {"name": "y", "value": "{{ 7 }}"}}}).json()
    assert st["status"] == "paused" and st["node"] == "e" and st["variables"]["y"] == 7
    client.post(url, json={"action": "continue"})
    for _ in range(50):
        st = client.get(f"/api/debug/{st['id']}").json()
        if st["status"] == "success":
            break
        time.sleep(0.05)
    assert st["outputs"] == {"y": 7}


def run_one(client, pid, robot="r15", status="failed", **finish):
    with SessionLocal() as db:  # запуски, оставшиеся в очереди от других тестов, робот взял бы раньше нашего
        db.query(Job).filter(Job.status == "queued").update({"status": "cancelled"})
        db.commit()
    client.post("/api/agent/heartbeat", json={"name": robot, "tags": ["t15"]})
    job = client.post(f"/api/processes/{pid}/run", json={"inputs": {"a": 1}, "tags": ["t15"], "robot": robot}).json()
    assert client.post("/api/agent/claim", json={"name": robot}).json()["id"] == job["id"]
    client.post(f"/api/agent/jobs/{job['id']}/finish", json={"status": status, **finish})
    return job["id"]


def test_retry_path_and_list(client):
    d = chain(setvar("b", "y", "1"))
    d["nodes"][1]["label"] = "Посчитать"
    p = client.post("/api/processes", json={"name": "v15 повтор", "definition": d, "folder": " Казначейство "}).json()
    assert p["folder"] == "Казначейство"
    path = [{"node": "s", "runs": 1, "ms": 0, "errors": 0, "status": "ok"}, {"node": "b", "runs": 1, "ms": 5, "errors": 1, "status": "error"}]
    jid = run_one(client, p["id"], error="сбой", failed_node="b", path=path)
    job = client.get(f"/api/jobs/{jid}").json()
    assert job["path"] == path and job["nodes"]["b"] == "Посчитать" and job["nodes"]["s"] == "Старт" and job["can_retry"]
    row = next(x for x in client.get("/api/processes").json() if x["id"] == p["id"])
    assert row["last_job"]["id"] == jid and row["last_job"]["status"] == "failed" and row["next_run_at"] is None

    client.post("/api/schedules", json={"process_id": p["id"], "cron": "0 9 * * *"})
    again = client.post(f"/api/jobs/{jid}/retry")
    assert again.status_code == 201, again.text
    new = again.json()
    assert new["inputs"] == {"a": 1} and new["source"] == "retry" and new["robot_name"] == "r15" and new["required_tags"] == ["t15"]
    assert client.post(f"/api/jobs/{new['id']}/retry").status_code == 409  # ещё не завершён
    client.post(f"/api/jobs/{new['id']}/cancel")
    row = next(x for x in client.get("/api/processes").json() if x["id"] == p["id"])
    assert row["last_job"]["id"] == new["id"] and row["next_run_at"]

    # обычное сохранение из старого интерфейса папку не трогает, пустая строка — убирает
    assert client.put(f"/api/processes/{p['id']}", json={"name": p["name"]}).json()["folder"] == "Казначейство"
    assert client.put(f"/api/processes/{p['id']}", json={"name": p["name"], "folder": ""}).json()["folder"] == ""
    client.delete(f"/api/processes/{p['id']}")
    assert client.post(f"/api/jobs/{jid}/retry").status_code == 409  # процесса больше нет


def test_retry_denied(client, monkeypatch):
    p = client.post("/api/processes", json={"name": "v15 права", "definition": chain(setvar("b", "y", "1"))}).json()
    jid = run_one(client, p["id"], robot="r15b", status="success")
    client.post("/api/users", json={"username": "v15-viewer", "password": "pass-12345", "role": "viewer"})
    tok = client.post("/api/auth/login", json={"username": "v15-viewer", "password": "pass-12345"}, headers={}).json()["token"]
    viewer = {"Authorization": f"Bearer {tok}"}
    assert client.post(f"/api/jobs/{jid}/retry", headers=viewer).status_code == 403
    assert client.get(f"/api/jobs/{jid}", headers=viewer).json()["can_retry"] is False
    with SessionLocal() as db:
        db.get(Job, jid).finished_at = utcnow() - dt.timedelta(days=10)
        db.commit()
    monkeypatch.setenv("RPA_RETENTION_DAYS", "5")
    assert client.post(f"/api/jobs/{jid}/retry").status_code == 409  # входные данные уже удалены или вот-вот будут
