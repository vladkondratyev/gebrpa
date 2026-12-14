"""Рабочее место сотрудника: связь с сервером, проверка разрешений, запуск роботов и расписания.

Интерфейса здесь нет — им занимается app.py, а командной строкой __main__.py.

Порядок перед каждым запуском: подпись сервера верна → разрешение выдано этому компьютеру → срок не вышел → движок
с политикой из этого же разрешения. Всё берётся из подписанного текста: правка процесса или правил на диске ломает
подпись. Это защита от подмены и «я только чуть-чуть поправлю», а не от хозяина компьютера с правами администратора.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import logging
import platform
import socket
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

from rpa_engine import Context, run_process
from rpa_engine.policy import Guard
from rpa_engine.runner import referenced_secrets

from . import VERSION
from .store import Store, VaultError

log = logging.getLogger("gebrpa.desktop")
SYNC_SECONDS = 300
CLOCK_SLACK = 3600  # на столько часы компьютера могут отставать от последнего известного времени


class StationError(RuntimeError):
    """Ошибка, которую можно показать сотруднику как есть."""


def clean_server(raw: str) -> str:
    raw = (raw or "").strip().rstrip("/")
    if raw and "://" not in raw:
        raw = "https://" + raw
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise StationError("Адрес сервера выглядит так: https://rpa.company.ru")
    return f"{parts.scheme}://{parts.netloc}"


class Station:
    def __init__(self, store: Optional[Store] = None, transport: Any = None, clock: Callable[[], float] = time.time) -> None:
        self.store = store or Store()
        self.clock = clock
        self.transport = transport  # для тестов
        self.lock = threading.RLock()
        self.running: Optional[Dict[str, Any]] = None
        self.ctx: Optional[Context] = None
        self.online: Optional[bool] = None
        self.error = ""
        self.stop_event = threading.Event()
        self.link: Dict[str, Any] = self.store.load("link", {})  # server, user, device_id, public_key
        self._due: Dict[int, float] = {}
        self._thread: Optional[threading.Thread] = None

    # ---------------------------------------------------------------- связь
    @property
    def connected(self) -> bool:
        return bool(self.link.get("server"))

    def _http(self, server: str, token: str = "") -> httpx.Client:
        return httpx.Client(base_url=server, timeout=20, transport=self.transport,
                            headers={"Authorization": f"Bearer {token}"} if token else {})

    def _call(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        token = self.store.vault.get("device-token")
        if not token:
            raise StationError("Компьютер не подключён")
        try:
            with self._http(self.link["server"], token) as http:
                r = http.post(path, json=body)
        except httpx.HTTPError as exc:
            self.online = False
            raise StationError(f"Сервер недоступен: {exc}") from None
        detail = _detail(r)
        if r.status_code == 401 and isinstance(detail, dict) and detail.get("code") == "device_revoked":
            self._forget()
            raise StationError("Администратор отключил этот компьютер или у вас изменились права. "
                               "Подключите его заново из раздела «Мои роботы»")
        if r.status_code >= 400:
            self.online = False
            raise StationError(f"Сервер ответил {r.status_code}: {detail if isinstance(detail, str) else 'ошибка'}")
        self.online = True
        return r.json() if r.content else {}

    def connect(self, server: str, code: str) -> None:
        server = clean_server(server)
        try:
            with self._http(server) as http:
                r = http.post("/api/desktop/connect", json={"code": code, "hostname": socket.gethostname()[:200],
                                                            "os": platform.system(), "version": VERSION})
        except httpx.HTTPError as exc:
            raise StationError(f"Сервер недоступен: {exc}") from None
        if r.status_code >= 400:
            detail = _detail(r)
            raise StationError(detail if isinstance(detail, str) else f"Сервер ответил {r.status_code}. Проверьте адрес")
        try:
            data = r.json()
            link = {"server": server, **{k: data[k] for k in ("user", "device_id", "public_key")}}
            token = data["token"]
        except (ValueError, KeyError, TypeError):
            raise StationError("По этому адресу отвечает не GebRPA") from None
        if self.connected:
            self.disconnect()
        self.store.vault.set("device-token", token)
        self.link = link
        self.store.save("link", link)
        self.store.save("clock", {"seen": 0})
        self.sync()

    def disconnect(self) -> None:
        if not self.connected:
            return
        try:
            self._call("/api/desktop/disconnect", {})
        except (StationError, VaultError) as exc:
            log.warning("Сервер не узнал об отключении: %s", exc)
        self._forget()

    def _forget(self) -> None:
        self.store.vault.delete("device-token")
        with self.lock:
            self.link = {}
            self.store.save("link", {})
            self.store.save("grants", [])
            self.store.save("robots", [])
        self.online = None

    def sync(self) -> None:
        """Забирает разрешения и отдаёт накопленные итоги запусков."""
        data = self._call("/api/desktop/sync", {"version": VERSION})
        with self.lock:
            self.store.save("grants", data.get("grants") or [])
            self.store.save("robots", data.get("robots") or [])
            self.store.save("clock", {"seen": float(data.get("server_time") or 0)})
        self.flush()

    def flush(self) -> None:
        with self.lock:
            batch = self.store.load("outbox", [])[:200]
        if not batch:
            return
        done = set(self._call("/api/desktop/runs", {"runs": batch}).get("accepted") or [])
        with self.lock:
            self.store.save("outbox", [r for r in self.store.load("outbox", []) if r["uid"] not in done])

    # ---------------------------------------------------------------- разрешения
    def _verify(self, grant: Dict[str, str]) -> Dict[str, Any]:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        try:
            key = Ed25519PublicKey.from_public_bytes(base64.b64decode(self.link["public_key"]))
            key.verify(base64.b64decode(grant["signature"]), grant["payload"].encode("utf-8"))
        except (InvalidSignature, ValueError, KeyError, TypeError):
            raise StationError("Подпись сервера не совпадает: робот изменён или сервер сменил ключ. "
                               "Обновите список, а если не поможет — подключите компьютер заново") from None
        data = json.loads(grant["payload"])
        if data["device_id"] != self.link.get("device_id"):
            raise StationError("Разрешение выдано другому компьютеру")
        return data

    def grants(self) -> Dict[int, Dict[str, Any]]:
        """Действующие и просроченные разрешения с верной подписью; остальные пропускаются."""
        out = {}
        for g in self.store.load("grants", []):
            try:
                data = self._verify(g)
            except StationError:
                continue
            out[data["process_id"]] = data
        return out

    def _remember_time(self) -> None:
        """Без связи запоминаем самое позднее виденное время: перевод часов назад не продлит разрешение."""
        with self.lock:
            if self.clock() > float(self.store.load("clock", {}).get("seen") or 0) + 60:
                self.store.save("clock", {"seen": self.clock()})

    def _time_problem(self, grant: Dict[str, Any]) -> str:
        now = self.clock()
        if now < float(self.store.load("clock", {}).get("seen") or 0) - CLOCK_SLACK:
            return "Часы компьютера отстают — проверьте дату и время"
        if now > grant["expires_at"]:
            return "Робот давно не связывался с сервером: подключитесь к сети компании и нажмите «Обновить»"
        return ""

    # ---------------------------------------------------------------- запуск
    def secrets_for(self, grant: Dict[str, Any]) -> List[Dict[str, Any]]:
        return [{"name": n, "set": bool(self.store.vault.get(f"secret:{n}"))} for n in sorted(referenced_secrets(grant["definition"]))]

    def set_secret(self, name: str, value: str) -> None:
        if value:
            self.store.vault.set(f"secret:{name}", value)
        else:
            self.store.vault.delete(f"secret:{name}")

    def start(self, process_id: int, inputs: Optional[Dict[str, Any]] = None, trigger: str = "manual") -> str:
        """Запускает робота в фоне; → uid запуска. Одновременно работает один: мышь и клавиатура общие."""
        with self.lock:
            if not self.connected:
                raise StationError("Компьютер не подключён")
            if self.running:
                raise StationError(f"Сейчас работает «{self.running['name']}» — дождитесь конца или остановите его")
            grant = self.grants().get(process_id)
            if grant is None:
                raise StationError("Этот робот не разрешён на вашем компьютере. Нажмите «Обновить»")
            problem = self._time_problem(grant)
            if problem:
                raise StationError(problem)
            missing = [s["name"] for s in self.secrets_for(grant) if not s["set"]]
            if missing:
                raise StationError(f"Сначала задайте пароли робота: {', '.join(missing)}")
            self._remember_time()
            uid = str(uuid.uuid4())
            self.running = {"uid": uid, "process_id": process_id, "name": grant["name"], "started_at": self.clock(), "last": ""}
        if inputs is not None and trigger == "manual":  # с этими же значениями робот пойдёт по расписанию
            saved = self.store.load("inputs", {})
            saved[str(process_id)] = inputs
            self.store.save("inputs", saved)
        elif inputs is None:
            inputs = self.store.load("inputs", {}).get(str(process_id)) or {}
        self._thread = threading.Thread(target=self._run, args=(uid, grant, inputs, trigger), daemon=True, name="gebrpa-run")
        self._thread.start()
        return uid

    def _run(self, uid: str, grant: Dict[str, Any], inputs: Dict[str, Any], trigger: str) -> None:
        folder = self.store.run_dir(uid)
        started = self.clock()
        status, error, node, violation = "failed", "", None, False
        names = {n["id"]: n.get("label") or "" for n in grant["definition"].get("nodes") or []}
        timer = None
        try:
            with open(folder / "log.txt", "a", encoding="utf-8", buffering=1) as journal:
                def write(level: str, message: str, where: Optional[str]) -> None:
                    if level == "debug":
                        return
                    label = names.get(where or "") or ""
                    journal.write(f"{dt.datetime.now():%H:%M:%S} {level.upper():7} {label + ': ' if label else ''}{message}\n")
                    if self.running:
                        self.running["last"] = message.splitlines()[0][:200] if message else ""

                def artifact(name: str, data: bytes, _type: str, _node: Optional[str]) -> None:
                    safe = "".join(c if c.isalnum() or c in "._- " else "_" for c in name)[:100].lstrip(".") or "файл"
                    (folder / safe).write_bytes(data)

                secrets = {s["name"]: self.store.vault.get(f"secret:{s['name']}") or "" for s in self.secrets_for(grant)}
                ctx = Context(log=write, artifact=artifact, secrets=secrets, config={"ocr_templates": grant.get("ocr_templates") or []})
                ctx.policy = Guard(grant["rules"])
                ctx.settings = {"record_video": "off", "record_screen": False}  # экран сотрудника не записываем
                self.ctx = ctx
                minutes = grant["rules"].get("max_minutes")
                if minutes:  # и если робот застрял внутри одного блока
                    timer = threading.Timer(minutes * 60 + 5, ctx.cancel_event.set)
                    timer.daemon = True
                    timer.start()
                result = run_process(grant["definition"], inputs, ctx)
                status, error, node = result.status, result.error or "", result.failed_node
                violation = result.policy_violation
        except Exception as exc:
            log.exception("Сбой запуска")
            error = f"Сбой запуска: {exc}"
        finally:
            if timer:
                timer.cancel()
            finished = self.clock()
            run = {"uid": uid, "process_id": grant["process_id"], "version": grant["version"], "status": status,
                   "started_at": started, "finished_at": finished, "trigger": trigger, "violation": violation, "failed_node": node}
            with self.lock:
                self.store.add_run({**run, "name": grant["name"], "error": error})
                self.store.save("outbox", self.store.load("outbox", []) + [{**run, "error": report_error(error)}])
                self.running, self.ctx = None, None
        try:
            self.flush()
        except (StationError, VaultError) as exc:
            log.info("Итог отправится позже: %s", exc)

    def stop_run(self) -> None:
        ctx = self.ctx
        if ctx is not None:
            ctx.cancel_event.set()

    def wait(self, timeout: float = 3600) -> None:
        """Ждёт конца запуска вместе с отправкой итога."""
        if self._thread is not None:
            self._thread.join(timeout)

    # ---------------------------------------------------------------- расписания
    def schedules(self) -> Dict[str, str]:
        return self.store.load("schedules", {})

    def set_schedule(self, process_id: int, cron: str) -> None:
        from croniter import croniter

        cron = " ".join((cron or "").split())
        if cron and (len(cron.split()) != 5 or not croniter.is_valid(cron)):
            raise StationError("Не понимаю расписание. Пример: 0 9 * * 1-5 — по будням в 9:00")
        with self.lock:
            data = self.schedules()
            if cron:
                data[str(process_id)] = cron
            else:
                data.pop(str(process_id), None)
            self.store.save("schedules", data)
            self._due.pop(process_id, None)

    def tick(self) -> None:
        """Запускает, что пора. Пропущенное, пока компьютер был выключен, не догоняется."""
        from croniter import croniter

        now = dt.datetime.fromtimestamp(self.clock())
        for key, cron in self.schedules().items():
            pid = int(key)
            due = self._due.get(pid)
            if due is None:
                self._due[pid] = croniter(cron, now).get_next(dt.datetime).timestamp()
                continue
            if now.timestamp() < due or self.running:  # занято — запустится, как только освободится
                continue
            self._due[pid] = croniter(cron, now).get_next(dt.datetime).timestamp()
            if now.timestamp() - due > 3600:
                continue  # компьютер спал
            try:
                self.start(pid, trigger="schedule")
            except (StationError, VaultError) as exc:
                self.error = f"Запуск по расписанию не состоялся: {exc}"
                log.warning(self.error)

    def loop(self) -> None:
        last = -1e9
        while not self.stop_event.is_set():
            if self.connected and time.monotonic() - last > SYNC_SECONDS:
                last = time.monotonic()
                try:
                    self.sync()
                    self.error = ""
                except (StationError, VaultError) as exc:
                    self.error = str(exc)
            try:
                self._remember_time()
                self.tick()
            except Exception:
                log.exception("Ошибка расписания")
            self.stop_event.wait(5)

    # ---------------------------------------------------------------- для интерфейса
    def state(self) -> Dict[str, Any]:
        with self.lock:
            grants, history = self.grants(), self.store.history()
            schedules, saved = self.schedules(), self.store.load("inputs", {})
            robots = []
            for r in self.store.load("robots", []):
                g = grants.get(r["id"])
                item = {**r, "ready": g is not None, "problem": self._time_problem(g) if g else r["note"],
                        "schedule": schedules.get(str(r["id"]), ""),
                        "last": next((h for h in history if h["process_id"] == r["id"]), None)}
                if g:
                    item.update(active_version=g["version"], description=g["description"],
                                variables=[{"name": v["name"], "value": (saved.get(str(r["id"])) or {}).get(v["name"], v.get("default"))}
                                           for v in g["definition"].get("variables") or [] if v.get("name")],
                                secrets=self.secrets_for(g))
                robots.append(item)
            return {"connected": self.connected, "server": self.link.get("server"), "user": self.link.get("user"),
                    "online": self.online, "error": self.error, "running": self.running, "robots": robots,
                    "history": history[:30], "unsent": len(self.store.load("outbox", [])), "version": VERSION}


def report_error(text: str) -> str:
    """Текст ошибки для сервера: без номеров, ФИО, почты и имён файлов. Полный текст остаётся в журнале на компьютере."""
    from gebrpa_taskmining.privacy import mask_title

    return mask_title(" ".join((text or "").split())[:1000], "strict")


def _detail(r: httpx.Response) -> Any:
    try:
        return r.json().get("detail")
    except (ValueError, AttributeError):
        return None
