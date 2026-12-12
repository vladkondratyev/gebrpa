"""0.12: «Указать на экране» — автоподбор селекторов и образцов, сессии выбора."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time

import pytest

_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
os.environ.setdefault("RPA_DATABASE_URL", f"sqlite:///{_db.name}")
os.environ.setdefault("RPA_TOKEN", "test-token")
os.environ.setdefault("RPA_SECRET_KEY", "test-secret-key")

from fastapi.testclient import TestClient  # noqa: E402

from orchestrator.main import app  # noqa: E402
from rpa_engine import selectors as S  # noqa: E402
from rpa_robot import picker as P  # noqa: E402

AUTH = {"Authorization": "Bearer test-token"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app, headers=AUTH) as c:
        yield c


def el(ct, name="", id="", cls="", rect=(0, 0, 10, 10), parents=()):
    return {"control_type": ct, "name": name, "id": id, "class": cls, "rect": rect, "parents": list(parents),
            "is_control": True, "is_password": False}


# ---------------------------------------------------------------- селекторы
def test_selector_roundtrip_and_escape():
    s = S.format_selector({"app": "abs", "role": "button", "name": "Да; провести"})
    assert S.parse_selector(s) == {"app": "abs", "role": "button", "name": "Да; провести"}
    assert S.parse_selector("app=Calc; role=AXButton; name=a=b") == {"app": "Calc", "role": "AXButton", "name": "a=b"}
    with pytest.raises(ValueError):
        S.parse_selector("foo=1")


def test_suggest_prefers_stable_id():
    ok = el("Button", "Провести", "btnPost")
    out = S.suggest(ok, [ok, el("Button", "Отмена", "btnCancel")], "abs")
    assert out[0]["selector"] == "app=abs; role=button; id=btnPost" and out[0]["count"] == 1


def test_suggest_every_variant_finds_target():
    g1, g2 = el("Group", "Плательщик"), el("Group", "Получатель")
    items = [el("Text", "ИНН:", rect=(0, 0, 40, 20), parents=[g1]), el("Edit", rect=(50, 0, 200, 20), parents=[g1]),
             el("Text", "ИНН:", rect=(0, 100, 40, 120), parents=[g2]), el("Edit", rect=(50, 100, 200, 120), parents=[g2]),
             el("Text", "Сумма *", rect=(0, 200, 60, 220)), el("Edit", rect=(70, 200, 200, 220))]
    for target in (items[1], items[3], items[5]):
        out = S.suggest(target, items)
        assert out
        for o in out:
            sel = S.parse_selector(o["selector"])
            hits = S.match(sel, items)
            assert hits[int(sel.get("index", 0))] is target, o
    assert S.suggest(items[5], items)[0]["selector"] == "role=edit; near=Сумма"
    assert S.suggest(items[3], items)[0]["selector"] == "role=edit; near=ИНН; parent=Получатель"


def test_suggest_volatile_names_and_ids():
    t = el("Button", "Счёт № 1245 от 12.03.2026", "1378242")
    best = S.suggest(t, [t, el("Button", "Закрыть")])[0]
    sel = S.parse_selector(best["selector"])
    assert "name~" in sel and "id" not in sel
    assert S.match(sel, [el("Button", "Счёт № 99 от 01.12.2027")]) and not S.match(sel, [el("Button", "Счёт удалён")])


def test_duplicates_fall_back_to_index():
    a, b = el("Button", "…", cls="Btn"), el("Button", "…", cls="Btn")
    best = S.suggest(b, [a, b])[0]
    assert best["selector"].endswith("index=1") and best["count"] == 2 and best["score"] < 45


def test_stack_and_wants_image():
    win = {"rect": (0, 0, 1000, 800), "app": "wfica32", "title": "Citrix", "pid": 1, "hwnd": 1}
    pane, btn = el("Pane", rect=(0, 0, 1000, 800)), el("Button", "OK", rect=(10, 10, 60, 40))
    assert S.stack_at([pane, btn], 20, 20) == [btn, pane]
    assert P.wants_image(None, win) and P.wants_image(pane, win) and not P.wants_image(btn, win)


# ---------------------------------------------------------------- картинка (Citrix)
@pytest.fixture(scope="module")
def form():
    """Форма удалённой программы: три одинаковые кнопки «…», поля с подписями."""
    pytest.importorskip("cv2")
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (900, 500), (240, 240, 240))
    d = ImageDraw.Draw(img)
    for y, text in ((60, "Account number"), (110, "Amount"), (160, "Purpose")):
        d.text((40, y + 6), text, fill=(0, 0, 0))
        d.rectangle((200, y, 500, y + 26), fill="white", outline=(120, 120, 120))
        d.rectangle((510, y, 540, y + 26), fill=(225, 225, 225), outline=(90, 90, 90))
        d.text((519, y + 6), "...", fill=(0, 0, 0))
    d.rectangle((200, 300, 320, 334), fill=(40, 90, 200), outline=(20, 40, 90))
    d.text((240, 311), "Send", fill="white")
    return img


def test_boxes_find_button_and_field(form):
    from rpa_engine import visual

    found = visual.boxes(form)
    for want in ((200, 300, 320, 334), (200, 110, 500, 136), (510, 110, 540, 136)):
        cx, cy = (want[0] + want[2]) / 2, (want[1] + want[3]) / 2
        assert any(all(abs(a - b) <= 4 for a, b in zip(x, want)) for x in visual.box_at(found, cx, cy)), want


def _click_point(form, monkeypatch, params, paste=None):
    from rpa_engine.blocks import vision

    img = form.copy()
    if paste:
        paste(img)
    monkeypatch.setattr(vision, "grab", lambda region=None: (img, 1.0))
    monkeypatch.setattr(vision, "screen_origin", lambda: (0, 0))
    hit = vision.locate(params["image"])
    assert hit
    dx, dy = vision.parse_offset(params.get("offset"))
    return hit["center_x"] + dx * hit["ratio"], hit["center_y"] + dy * hit["ratio"]


def test_field_is_found_by_label_even_when_filled(form, monkeypatch):
    from PIL import ImageDraw

    res = P.image_result(form, (200, 110, 501, 137), 1.0, (0, 0), "desktop.set_text")
    best = res["options"][0]
    assert best["block"] == "vision.fill" and best["count"] == 1
    x, y = _click_point(form, monkeypatch, best["params"],
                        lambda im: ImageDraw.Draw(im).text((205, 116), "1 250 000,00 already typed", fill=(0, 0, 0)))
    assert 200 < x < 500 and 110 < y < 136


def test_repeated_button_expands_to_unique(form, monkeypatch):
    res = P.image_result(form, (510, 160, 541, 187), 1.0, (0, 0), "desktop.click")
    best = next(o for o in res["options"] if "image" in o["params"])
    assert best["block"] == "vision.click_image" and best["count"] == 1 and best["params"]["offset"]
    x, y = _click_point(form, monkeypatch, best["params"])
    assert 510 < x < 541 and 160 < y < 187


def test_sample_survives_other_dpi(form, monkeypatch):
    from rpa_engine.blocks import vision

    res = P.image_result(form, (200, 110, 501, 137), 1.0, (0, 0), "vision.fill")
    big = form.resize((int(form.width * 1.25), int(form.height * 1.25)))
    monkeypatch.setattr(vision, "grab", lambda region=None: (big, 1.0))
    monkeypatch.setattr(vision, "screen_origin", lambda: (-100, 0))
    p = res["options"][0]["params"]
    hit = vision.locate(p["image"], confidence=0.8)
    dx, dy = vision.parse_offset(p["offset"])
    x, y = hit["center_x"] + dx * hit["ratio"] + 100, hit["center_y"] + dy * hit["ratio"]
    assert 250 < x < 625 and 137 < y < 170


def test_empty_area_is_refused(form):
    with pytest.raises(ValueError):
        P.image_result(form, (700, 400, 800, 450), 1.0, (0, 0), "vision.wait_image")


def test_vision_fill_block(form, monkeypatch):
    from rpa_engine import Context, run_process
    from rpa_engine.blocks import vision

    p = P.image_result(form, (200, 110, 501, 137), 1.0, (0, 0), "desktop.set_text")["options"][0]["params"]
    monkeypatch.setattr(vision, "grab", lambda region=None: (form, 1.0))
    monkeypatch.setattr(vision, "screen_origin", lambda: (0, 0))
    clicks, typed = [], []
    monkeypatch.setattr(vision, "mouse_click", lambda x, y, *a: clicks.append((x, y)))
    monkeypatch.setattr(vision, "type_text", lambda t, m="keys": typed.append(t))
    logs = []
    ctx = Context(log=lambda lvl, msg, node: logs.append(msg))
    r = run_process({"nodes": [{"id": "s", "type": "core.start", "params": {}},
                               {"id": "f", "type": "vision.fill", "params": {**p, "text": "100", "clear": False}},
                               {"id": "e", "type": "core.end", "params": {}}],
                     "edges": [{"source": "s", "sourceHandle": "out", "target": "f"},
                               {"source": "f", "sourceHandle": "out", "target": "e"}]}, {}, ctx)
    assert r.status == "success", r.error
    assert typed == ["100"] and 200 < clicks[0][0] < 500
    assert not any("base64" in m for m in logs)


# ---------------------------------------------------------------- сессии
class FakeScreen:
    def __init__(self, hit):
        self.hit, self.flashed = hit, []

    def countdown(self, text, seconds, alive):
        return alive()

    def choose(self, scene, mode):
        return self.hit(scene)

    def flash(self, rects, seconds=2):
        self.flashed.append(rects)


def _scene():
    from PIL import Image

    win = {"hwnd": 7, "title": "АБС", "pid": 5, "app": "abs", "rect": (0, 0, 400, 300)}
    btn = el("Button", "Провести", "btnPost", rect=(10, 10, 90, 40))
    return P.Scene(Image.new("RGB", (400, 300)), 1.0, (0, 0), [win], lambda h: [btn], lambda w: False)


def _wait(fn, timeout=8):
    end = time.time() + timeout
    while time.time() < end:
        r = fn()
        if r:
            return r
        time.sleep(0.05)
    raise AssertionError("не дождались")


def _http(client, token):
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def test_own_computer_full_cycle(client, monkeypatch):
    code = client.post("/api/picker/code").json()["code"]
    anon = TestClient(app)
    info = anon.post("/api/picker/pair", json={"code": code.lower(), "host": "PC-1"}).json()
    assert anon.post("/api/picker/pair", json={"code": code}).status_code == 403  # одноразовый
    assert client.get("/api/picker/targets").json()["computer"]["host"] == "PC-1"
    agent = _http(client, info["token"])
    assert agent.get("/api/processes").status_code == 401  # токен годится только для выбора
    assert agent.post("/api/agent/claim", json={"name": "x"}).status_code == 401

    s = client.post("/api/picker", json={"block": "desktop.click", "delay": 0}).json()
    assert agent.get("/api/picker/next", params={"wait": 0}).json()["id"] == s["id"]
    assert agent.get("/api/picker/next", params={"wait": 0}).status_code == 204
    screen = FakeScreen(lambda scene: scene.hits(20, 20, "auto")[0])
    monkeypatch.setattr(P, "test_option", lambda b, p: {"count": 1, "rects": [(1, 1, 2, 2)], "message": "ок"})
    t = threading.Thread(target=P.PickSession(agent, s["id"], screen, _scene).run, daemon=True)
    t.start()
    st = _wait(lambda: (lambda r: r if r["state"] == "picked" else None)(client.get(f"/api/picker/{s['id']}/state").json()))
    best = st["result"]["options"][0]
    assert best["block"] == "desktop.click" and best["params"] == {"selector": "app=abs; role=button; id=btnPost"}
    client.post(f"/api/picker/{s['id']}/command", json={"action": "test", "block": best["block"], "params": best["params"]})
    assert _wait(lambda: client.get(f"/api/picker/{s['id']}/state").json()["test"])["count"] == 1
    assert client.delete(f"/api/picker/{s['id']}").status_code == 204
    t.join(5)
    assert not t.is_alive() and screen.flashed


def test_robot_gets_session_with_claim(client):
    beat = {"name": "pick-robot", "os": "windows", "tags": [], "version": "0.12.0"}
    client.post("/api/agent/heartbeat", json={**beat, "version": "0.11.0"})
    assert client.post("/api/picker", json={"block": "desktop.click", "robot": "pick-robot"}).status_code == 409
    client.post("/api/agent/heartbeat", json=beat)
    s = client.post("/api/picker", json={"block": "desktop.click", "robot": "pick-robot", "delay": 0}).json()
    assert client.post("/api/picker", json={"block": "desktop.click", "robot": "pick-robot"}).status_code == 409
    r = client.post("/api/agent/claim", json={"name": "pick-robot"})
    assert r.status_code == 204 and r.headers["X-GebRPA-Pick"] == s["id"]
    assert "X-GebRPA-Pick" not in client.post("/api/agent/claim", json={"name": "pick-robot"}).headers
    assert client.get(f"/api/picker/{s['id']}/job").json()["block"] == "desktop.click"
    client.delete(f"/api/picker/{s['id']}")
    assert client.post(f"/api/picker/{s['id']}/sync", json={}).status_code == 404


def test_agent_cannot_inject_params(client):
    client.post("/api/agent/heartbeat", json={"name": "evil", "os": "windows", "tags": [], "version": "0.12.0"})
    s = client.post("/api/picker", json={"block": "desktop.click", "robot": "evil"}).json()

    def send(block, params):
        return client.post(f"/api/picker/{s['id']}/sync", json={"state": "picked", "result": {
            "kind": "element", "options": [{"block": block, "params": params}]}}).status_code
    assert send("core.python", {"code": "1"}) == 422
    assert send("desktop.click", {"selector": "a", "timeout": "1"}) == 422
    assert send("desktop.click", {"selector": "name={{ secret('x') }}"}) == 422
    assert send("vision.click_image", {"image": "C:/secret.png"}) == 422
    assert send("desktop.click", {"selector": "name=OK"}) == 200
    client.delete(f"/api/picker/{s['id']}")


def test_pair_bruteforce_limit(client, monkeypatch):
    from orchestrator import picker

    monkeypatch.setattr(picker, "_bad_codes", [])
    codes = [client.post("/api/picker/pair", json={"code": "AAAA-AAAA"}).status_code for _ in range(picker.MAX_BAD_CODES + 1)]
    assert codes[0] == 403 and codes[-1] == 429


def test_images_do_not_go_to_ai():
    from orchestrator.assist import hide_images, restore_images

    d = {"nodes": [{"params": {"image": "data:image/png;base64,AAAA", "text": "x"}}]}
    images = {}
    hidden = hide_images(d, images)
    assert "base64" not in str(hidden) and restore_images(hidden, images) == d


# ---------------------------------------------------------------- живой Windows (в CI — windows-latest)
@pytest.mark.skipif(os.name != "nt", reason="нужны окна Windows")
def test_windows_live(tmp_path):
    import subprocess

    from rpa_engine.blocks import desktop
    from rpa_robot import picker_win

    script = tmp_path / "form.ps1"
    script.write_text('''
Add-Type -AssemblyName System.Windows.Forms
$f = New-Object Windows.Forms.Form; $f.Text = "GebRPA test form"; $f.Width = 420; $f.Height = 260; $f.TopMost = $true
$l = New-Object Windows.Forms.Label; $l.Text = "Amount:"; $l.Left = 20; $l.Top = 24; $l.Width = 80
$t = New-Object Windows.Forms.TextBox; $t.Left = 110; $t.Top = 20; $t.Width = 200; $t.Name = "txtAmount"
$b = New-Object Windows.Forms.Button; $b.Text = "Post"; $b.Left = 110; $b.Top = 70; $b.Name = "btnPost"
$b.Add_Click({ $t.Text = "clicked" })
$f.Controls.AddRange(@($l, $t, $b)); [void]$f.ShowDialog()
''', encoding="utf-8")
    proc = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)])
    try:
        w = _wait(lambda: next((w for w in picker_win.windows() if w["title"] == "GebRPA test form"), None), 60)
        assert w["app"].lower() == "powershell"  # имя программы, а не только заголовок окна
        time.sleep(1)
        items = picker_win.snapshot(w["hwnd"])
        btn = next(i for i in items if i["control_type"] == "Button" and i["name"] == "Post")
        edit = next(i for i in items if i["control_type"] == "Edit")
        l, t, r, b = btn["rect"]
        assert S.stack_at(items, (l + r) // 2, (t + b) // 2)[0] is btn
        options = [o for target in (btn, edit) for o in S.suggest(target, items, w["app"], "GebRPA test form")]
        assert any("near=Amount" in o["selector"] for o in options)
        for o in options:  # робот находит ровно то, что обещал подбор
            target = btn if "role=button" in o["selector"] else edit
            hits = desktop.locate_all(o["selector"])
            assert len(hits) == 1 and tuple(hits[0]["rect"]) == tuple(target["rect"]), o
        assert desktop.find(S.suggest(btn, items, w["app"])[0]["selector"], "click")
        _wait(lambda: desktop.find("window=GebRPA test form; role=edit")["value"] == "clicked")
        scene = P.Scene.capture()
        hit = scene.hits((l + r) // 2, (t + b) // 2, "auto")[0]
        assert hit["kind"] == "element" and hit["item"]["name"] == "Post"
    finally:
        proc.kill()


# ---------------------------------------------------------------- браузер
PAGE = """<title>Портал</title><form><label for=s1>Сумма платежа</label><input id=s1 name=amount>
<label>ИНН <input id=f83920183 placeholder="10 или 12 цифр"></label>
<button type=button onclick="document.title='НАЖАТО'"><svg width=20 height=20><circle r=9 cx=10 cy=10 /></svg> Провести</button></form>
<table id=list><tr><td>ООО Ромашка</td><td><button type=button>Открыть</button></td></tr>
<tr><td>ИП Лютик</td><td><button type=button>Открыть</button></td></tr></table>
<p class=total>Итого 1 250</p><label class=btn>Файл<input type=file hidden></label>
<iframe name=inner srcdoc="<button data-testid=save>Сохранить</button>"></iframe>"""


@pytest.fixture()
def web():
    from rpa_robot.picker_web import WebPicker

    w = WebPicker(headless=True)
    w.open("data:text/html;charset=utf-8," + __import__("urllib.parse").parse.quote(PAGE))
    yield w
    w.close()


def _web_pick(web, block, target):
    """Настоящий щелчок мышью; возвращает результат выбора."""
    calls = {"n": 0}
    box = target(web._page()).bounding_box()

    def wait(ms, orig=web._page().wait_for_timeout):
        calls["n"] += 1
        if calls["n"] == 2:
            web._page().mouse.move(box["x"] + 12, box["y"] + box["height"] / 2)
            web._page().mouse.click(box["x"] + 12, box["y"] + box["height"] / 2)
        orig(ms)
    page = web._page()
    page.wait_for_timeout = wait
    try:
        return web.pick({"block": block}, lambda: True, timeout=10)
    finally:
        del page.wait_for_timeout


def test_web_pick(web):
    from rpa_engine.blocks.web import find

    cases = [("web.fill", lambda p: p.locator("#s1"), "#s1"),
             ("web.fill", lambda p: p.locator("input").nth(1), 'role=textbox[name="ИНН"]'),
             ("web.click", lambda p: p.locator("button").first, 'role=button[name="Провести"]'),  # щелчок по значку
             ("web.click", lambda p: p.locator("button").nth(2), 'tr:has-text("ИП Лютик") >> role=button[name="Открыть"]'),
             ("web.extract_table", lambda p: p.locator("td").first, "#list"),
             ("web.upload", lambda p: p.locator("label.btn"), 'input[type="file"]'),
             ("web.click", lambda p: p.frame_locator("iframe").locator("button"), 'iframe[name="inner"] |> [data-testid="save"]')]
    for block, target, want in cases:
        res = _web_pick(web, block, target)
        assert res, want
        assert res["options"][0]["params"]["selector"] == want, res["options"]
        for o in res["options"]:
            n = find(web._page(), o["params"]["selector"]).count()
            assert n == 1, o
        assert web.test(want)["count"] == 1
    assert web._page().title() == "Портал"  # страница щелчков не получила


def test_web_blocks_work_inside_iframe():
    from rpa_engine import Context, run_process

    url = "data:text/html;charset=utf-8," + __import__("urllib.parse").parse.quote(PAGE)
    r = run_process({"nodes": [{"id": "s", "type": "core.start", "params": {}},
                               {"id": "o", "type": "web.open", "params": {"headless": True, "url": url}},
                               {"id": "t", "type": "web.get_text", "params": {"selector": 'iframe[name="inner"] |> button', "result": "t"}},
                               {"id": "e", "type": "core.end", "params": {}}], "outputs": ["t"],
                     "edges": [{"source": a, "sourceHandle": "out", "target": b} for a, b in ("so", "ot", "te")]}, {},
                    Context(log=lambda *a: None))
    assert r.status == "success", r.error
    assert r.outputs["t"] == "Сохранить"


def test_web_start_accepts_only_http(client):
    client.post("/api/agent/heartbeat", json={"name": "webbot", "os": "windows", "tags": [], "version": "0.12.0"})
    bad = client.post("/api/picker", json={"block": "web.click", "robot": "webbot", "url": "file:///etc/passwd"})
    assert bad.status_code == 422
    s = client.post("/api/picker", json={"block": "web.click", "robot": "webbot", "url": "https://example.ru/a"}).json()
    assert client.get(f"/api/picker/{s['id']}/job").json()["url"] == "https://example.ru/a"
    client.delete(f"/api/picker/{s['id']}")


# ---------------------------------------------------------------- окно выбора (Tk): в CI — Xvfb и Windows
@pytest.mark.skipif(sys.platform == "darwin" or (os.name != "nt" and not os.environ.get("DISPLAY")), reason="нужен экран")
def test_overlay_window():
    pytest.importorskip("tkinter")
    scr = P.Screen()
    try:
        scene = _scene()

        def drive(steps):
            def run():
                top = [w for w in scr.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
                cv = top.winfo_children()[0]
                for name, kw in steps:
                    (top if name.startswith("<Key") else cv).event_generate(name, **kw)
            scr.root.after(400, run)

        drive([("<Motion>", {"x": 20, "y": 20}), ("<ButtonPress-1>", {"x": 20, "y": 20}), ("<ButtonRelease-1>", {"x": 20, "y": 20})])
        hit = scr.choose(scene)
        assert hit["kind"] == "element" and hit["item"]["name"] == "Провести"
        drive([("<ButtonPress-1>", {"x": 100, "y": 100}), ("<B1-Motion>", {"x": 200, "y": 150}),
               ("<ButtonRelease-1>", {"x": 200, "y": 150})])
        hit = scr.choose(scene)
        assert hit["kind"] == "image" and hit["box"] == (100, 100, 200, 150)
        assert scr.countdown("проверка", 0, lambda: True) is True
        assert scr.countdown("проверка", 30, lambda: False) is False
        scr.flash([(10, 10, 50, 50)], 0.1)
    finally:
        scr.close()
