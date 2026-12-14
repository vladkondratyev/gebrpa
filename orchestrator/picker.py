"""«🎯 Указать на экране»: дизайнер просит машину показать окно выбора и получает варианты селектора.

Где выбирать:
  • на роботе — он забирает запрос вместе с опросом задач (заголовок X-GebRPA-Pick), когда свободен;
  • на своём компьютере — GebRPA Picker или python -m rpa_robot pick, подключённые одноразовым кодом.
    Выданный токен годится только для выбора элементов и только для своего пользователя: ни задач, ни секретов,
    ни процессов с ним не получить.

Сессии живут в памяти и удаляются при закрытии окна; снимок экрана на сервер не передаётся — только варианты
и образец выбранного элемента.
"""
from __future__ import annotations

import asyncio
import secrets as pysecrets
import threading
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import services
from .access import PERSONAL_OR_DEVELOPER
from .models import Robot, get_session
from .security import Principal, audit, auth_enabled, principal_from_token, token_hash

router = APIRouter()

CODE_TTL, TOKEN_TTL, SESSION_TTL = 600, 12 * 3600, 900
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # без похожих 0/O, 1/I/L
MAX_BAD_CODES = 20  # в минуту на весь сервер
# Что выбор элемента вправе положить в процесс: агент присылает данные с чужой машины.
PARAMS = {"desktop.click": {"selector"}, "desktop.set_text": {"selector"}, "desktop.get_text": {"selector"},
          "desktop.wait": {"selector"}, "desktop.exists": {"selector"}, "desktop.hover": {"selector"}, "desktop.scroll": {"selector"},
          "vision.click_image": {"image", "offset"}, "vision.fill": {"image", "offset"}, "vision.wait_image": {"image"},
          "vision.find_image": {"image"}, "vision.click_text": {"text", "offset"}, "vision.wait_text": {"text"},
          "vision.ocr": {"region"}, "vision.hover": {"image", "offset"}, "vision.scroll": {"image"},
          **{f"web.{b}": {"selector"} for b in ("click", "hover", "scroll", "fill", "press", "select", "get_text", "get_value", "get_attribute",
                                                "wait", "exists", "extract_table", "download", "upload")}}
MIN_ROBOT = (0, 12)

_lock = threading.Condition()
_sessions: Dict[str, "PickSession"] = {}
_codes: Dict[str, Dict[str, Any]] = {}
_agents: Dict[str, Dict[str, Any]] = {}  # хэш токена → {user, host, os, expires, seen}
_bad_codes: List[float] = []


class PickSession:
    def __init__(self, user: str, robot: Optional[str], block: str, mode: str, delay: int,
                 url: str = "", browser: str = "chromium") -> None:
        self.id = pysecrets.token_hex(8)
        self.user, self.robot, self.block, self.mode, self.delay = user, robot, block, mode, delay
        self.url, self.browser = url, browser
        self.state, self.error, self.result, self.test = "waiting", None, None, None
        self.round = 0  # растёт с каждым новым выбором или проверкой
        self.commands: List[Dict[str, Any]] = []
        self.taken = False
        self.created = self.touched = time.time()

    def out(self) -> Dict[str, Any]:
        return {"id": self.id, "robot": self.robot, "state": self.state, "error": self.error, "result": self.result,
                "test": self.test, "round": self.round}


def _gc() -> None:
    now = time.time()
    for store, dead in ((_sessions, [k for k, s in _sessions.items() if now - s.touched > SESSION_TTL]),
                        (_codes, [k for k, c in _codes.items() if c["expires"] < now]),
                        (_agents, [k for k, a in _agents.items() if a["expires"] < now])):
        for k in dead:
            store.pop(k, None)


def _version(raw: str) -> tuple:
    try:
        return tuple(int(p) for p in (raw or "0").split(".")[:2])
    except ValueError:
        return (0, 0)


def _computer(user: str) -> Optional[Dict[str, Any]]:
    live = [a for a in _agents.values() if a["user"] == user and time.time() - a["seen"] < 40]
    return max(live, key=lambda a: a["seen"]) if live else None


def pending_for_robot(name: str) -> Optional[str]:
    """Запрос выбора для робота — отдаётся вместе с ответом «задач нет»."""
    with _lock:
        _gc()
        s = next((s for s in _sessions.values() if s.robot == name and not s.taken), None)
        if s is None:
            return None
        s.taken = True
        return s.id


# ================================================================ дизайнер
@router.get("/api/picker/targets")
def targets(who: Principal = Depends(PERSONAL_OR_DEVELOPER), db: Session = Depends(get_session)) -> Dict[str, Any]:
    with _lock:
        _gc()
        pc = _computer(who.username)
    robots = []
    # на роботах выбирают разработчики; у сотрудника — только свой компьютер
    for r in db.execute(select(Robot).order_by(Robot.name)).scalars() if who.can("developer") else []:
        if services.robot_online(r):
            locked = any(t.startswith("desktop=") for t in r.tags or [])
            robots.append({"name": r.name, "os": r.os, "busy": bool(r.current_job_id),
                           "problem": "обновите робота до 0.12" if _version(r.agent_version) < MIN_ROBOT else
                           "рабочий стол недоступен" if locked else ""})
    return {"computer": {"host": pc["host"], "os": pc["os"]} if pc else None, "robots": robots}


@router.post("/api/picker/code", status_code=201)
def new_code(who: Principal = Depends(PERSONAL_OR_DEVELOPER)) -> Dict[str, Any]:
    raw = "".join(pysecrets.choice(CODE_ALPHABET) for _ in range(8))
    with _lock:
        _gc()
        for k in [k for k, c in _codes.items() if c["user"] == who.username]:
            _codes.pop(k)
        _codes[token_hash(raw)] = {"user": who.username, "expires": time.time() + CODE_TTL}
    return {"code": f"{raw[:4]}-{raw[4:]}", "minutes": CODE_TTL // 60}


class StartIn(BaseModel):
    robot: Optional[str] = None  # пусто — свой компьютер
    block: str
    mode: str = Field("auto", pattern="^(auto|element|image)$")
    delay: int = Field(5, ge=0, le=60)
    url: str = Field("", max_length=2000, pattern=r"^(https?://\S+)?$")  # страница для блоков Web
    browser: str = Field("chromium", pattern="^(chromium|chrome|msedge|firefox|webkit)$")


@router.post("/api/picker", status_code=201)
def start(body: StartIn, who: Principal = Depends(PERSONAL_OR_DEVELOPER), db: Session = Depends(get_session)) -> Dict[str, Any]:
    if body.block not in PARAMS:
        raise HTTPException(422, "Для этого блока выбор на экране не поддерживается")
    if body.robot:
        if not who.can("developer"):
            raise HTTPException(403, "Выбирать элементы на роботах могут разработчики. Подключите свой компьютер")
        r = db.execute(select(Robot).where(Robot.name == body.robot)).scalar_one_or_none()
        if r is None or not services.robot_online(r):
            raise HTTPException(409, f"Робот «{body.robot}» не на связи")
        if _version(r.agent_version) < MIN_ROBOT:
            raise HTTPException(409, f"Робот «{body.robot}» версии {r.agent_version or '?'}: обновите до 0.12")
    with _lock:
        _gc()
        if not body.robot and _computer(who.username) is None:
            raise HTTPException(409, "Ваш компьютер не подключён")
        if body.robot and any(s.robot == body.robot for s in _sessions.values()):
            raise HTTPException(409, f"На роботе «{body.robot}» уже выбирают элемент")
        s = PickSession(who.username, body.robot or None, body.block, body.mode, body.delay, body.url, body.browser)
        _sessions[s.id] = s
        _lock.notify_all()
    audit(db, who, "picker.start", "robot" if body.robot else "computer", body.robot or "", {"block": body.block})
    return s.out()


def _own(sid: str, who: Principal) -> PickSession:
    s = _sessions.get(sid)
    if s is None or s.user != who.username:
        raise HTTPException(404, "Выбор элемента уже закрыт")
    return s


@router.get("/api/picker/{sid}/state")
def state(sid: str, who: Principal = Depends(PERSONAL_OR_DEVELOPER)) -> Dict[str, Any]:
    with _lock:
        s = _own(sid, who)
        s.touched = time.time()
        return s.out()


class CommandIn(BaseModel):
    action: str = Field(pattern="^(test|repick)$")
    block: str = ""
    params: Dict[str, Any] = {}
    mode: Optional[str] = Field(None, pattern="^(auto|element|image)$")
    delay: Optional[int] = Field(None, ge=0, le=60)


@router.post("/api/picker/{sid}/command")
def command(sid: str, body: CommandIn, who: Principal = Depends(PERSONAL_OR_DEVELOPER)) -> Dict[str, Any]:
    if body.action == "test" and body.block not in PARAMS:
        raise HTTPException(422, "Этот блок нельзя проверить на экране")
    with _lock:
        s = _own(sid, who)
        s.touched = time.time()
        s.round += 1
        s.test = None
        if body.action == "repick":
            s.state, s.result, s.error = "waiting", None, None
        s.commands.append(body.model_dump(exclude_none=True))
        _lock.notify_all()
        return s.out()


@router.delete("/api/picker/{sid}", status_code=204)
def close(sid: str, who: Principal = Depends(PERSONAL_OR_DEVELOPER)) -> Response:
    with _lock:
        _own(sid, who)
        _sessions.pop(sid, None)  # агент получит 404 и уберёт окно
        _lock.notify_all()
    return Response(status_code=204)


# ================================================================ агент
class PairIn(BaseModel):
    code: str = Field(max_length=40)
    host: str = Field("", max_length=200)
    os: str = Field("", max_length=50)


@router.post("/api/picker/pair")
def pair(body: PairIn, db: Session = Depends(get_session)) -> Dict[str, Any]:
    """Одноразовый код из дизайнера → токен только для выбора элементов."""
    raw = "".join(c for c in body.code.upper() if c.isalnum())
    now = time.time()
    with _lock:
        _gc()
        _bad_codes[:] = [t for t in _bad_codes if now - t < 60]
        if len(_bad_codes) >= MAX_BAD_CODES:
            raise HTTPException(429, "Слишком много неверных кодов, подождите минуту")
        c = _codes.pop(token_hash(raw), None)
        if c is None:
            _bad_codes.append(now)
            raise HTTPException(403, "Код неверный или истёк — получите новый в дизайнере")
        token = "rvp_" + pysecrets.token_urlsafe(32)
        _agents[token_hash(token)] = {"user": c["user"], "host": body.host, "os": body.os, "seen": now,
                                      "expires": now + TOKEN_TTL}
    audit(db, Principal(c["user"], "developer"), "picker.pair", "computer", body.host)
    return {"token": token, "user": c["user"], "hours": TOKEN_TTL // 3600}


def _bearer(authorization: str) -> str:
    return authorization[7:] if authorization.startswith("Bearer ") else ""


def _agent(raw: str) -> Optional[Dict[str, Any]]:
    a = _agents.get(token_hash(raw)) if raw.startswith("rvp_") else None
    if a is None or a["expires"] < time.time():
        return None
    a["seen"] = time.time()
    return a


@router.get("/api/picker/next")
async def next_session(wait: float = 20, authorization: str = Header(default="")) -> Response:
    """Долгий опрос. async — чтобы подключённые компьютеры не занимали потоки сервера."""
    end = time.time() + max(0.0, min(wait, 25.0))
    raw = _bearer(authorization)
    while True:
        with _lock:
            a = _agent(raw)
            if a is None:
                raise HTTPException(401, "Подключение закончилось")
            s = next((s for s in _sessions.values() if s.robot is None and s.user == a["user"] and not s.taken), None)
            if s is not None:
                s.taken = True
                return Response(f'{{"id": "{s.id}"}}', media_type="application/json")
        if time.time() >= end:
            return Response(status_code=204)
        await asyncio.sleep(0.4)


def _agent_session(sid: str, authorization: str, db: Session) -> PickSession:
    """Свой компьютер видит только сессии своего пользователя, робот — только сессии роботов."""
    raw = _bearer(authorization)
    if raw.startswith("rvp_"):
        a = _agent(raw)
        if a is None:
            raise HTTPException(401, "Подключение закончилось")
        s = _sessions.get(sid)
        if s is None or s.robot is not None or s.user != a["user"]:
            raise HTTPException(404, "Выбор элемента уже закрыт")
        return s
    if auth_enabled(db):
        p = principal_from_token(db, raw)
        if p is None:
            raise HTTPException(401, "Требуется вход")
        if not p.can("robot"):
            raise HTTPException(403, "Недостаточно прав: нужна роль «robot»")
    s = _sessions.get(sid)
    if s is None or s.robot is None:
        raise HTTPException(404, "Выбор элемента уже закрыт")
    return s


@router.get("/api/picker/{sid}/job")
def job(sid: str, authorization: str = Header(default=""), db: Session = Depends(get_session)) -> Dict[str, Any]:
    s = _agent_session(sid, authorization, db)
    return {"id": s.id, "block": s.block, "mode": s.mode, "delay": s.delay, "url": s.url, "browser": s.browser}


class OptionIn(BaseModel):
    block: str
    params: Dict[str, str]
    text: str = Field("", max_length=2000)
    score: int = Field(0, ge=0, le=100)
    count: Optional[int] = None
    note: str = Field("", max_length=500)


class ResultIn(BaseModel):
    kind: str = Field(pattern="^(element|image)$")
    title: str = Field("", max_length=300)
    window: str = Field("", max_length=300)
    options: List[OptionIn] = Field(max_length=10)


class TestIn(BaseModel):
    count: int = 0
    message: str = Field("", max_length=500)


class SyncIn(BaseModel):
    state: Optional[str] = Field(None, pattern="^(preparing|picking|picked|cancelled|error)$")
    error: Optional[str] = Field(None, max_length=1000)
    result: Optional[ResultIn] = None
    test: Optional[TestIn] = None


def _check_options(result: ResultIn) -> None:
    for o in result.options:
        allowed = PARAMS.get(o.block)
        if allowed is None or set(o.params) - allowed:
            raise HTTPException(422, "Недопустимый вариант выбора")
        for k, v in o.params.items():
            if k == "image" and not v.startswith("data:image/png;base64,"):
                raise HTTPException(422, "Образец должен быть PNG")
            if len(v) > (700_000 if k == "image" else 2000):
                raise HTTPException(413, "Образец слишком большой — выделите область поменьше")
            if k != "image" and "{{" in v:  # подпись из чужого окна не должна стать выражением процесса
                raise HTTPException(422, "Подпись элемента содержит «{{» — выберите другой вариант")


@router.post("/api/picker/{sid}/sync")
def sync(sid: str, body: SyncIn, wait: float = 0, authorization: str = Header(default=""),
         db: Session = Depends(get_session)) -> Dict[str, Any]:
    if body.result is not None:
        _check_options(body.result)
    with _lock:
        s = _agent_session(sid, authorization, db)
        if body.state:
            s.state, s.error = body.state, body.error
            if body.result is not None:
                s.result = body.result.model_dump()
        if body.test is not None:
            s.test = body.test.model_dump()
        _lock.notify_all()
        end = time.time() + max(0.0, min(wait, 5.0))
        while not s.commands and sid in _sessions and time.time() < end:
            _lock.wait(max(0.01, end - time.time()))
        commands, s.commands = (s.commands, []) if wait else ([], s.commands)
        return {"commands": commands, "closed": sid not in _sessions}
