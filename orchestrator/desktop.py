"""Личные роботы сотрудников: исполнение — на компьютере сотрудника, правила и видимость — здесь.

Сотрудник собирает робота в дизайнере (level = personal) и публикует его. Сервер проверяет робота по политике
(rpa_engine/policy.py): безобидный уходит на компьютер сразу, рискованный — через согласование в разделе «Выкладка»,
запрещённый не публикуется. GebRPA Desktop получает не файл процесса, а подписанное разрешение: версия, правила,
устройство и срок. Изменённое, чужое или просроченное разрешение робот не выполнит.

Устройство подключается одноразовым кодом. Его токен не открывает ни API оркестратора, ни задания серверных роботов,
ни секреты — только личных роботов своего владельца. Обратно приходят факт запуска, итог, длительность и текст
ошибки с масками; данные, журналы и скриншоты остаются на компьютере.

Подпись — Ed25519; ключ выводится из ключа шифрования сервера (RPA_SECRET_KEY), отдельно хранить его не нужно.
Если ключ сервера сменился, компьютеры подключают заново.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import secrets as pysecrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from rpa_engine import validate
from rpa_engine.policy import DEFAULTS, assess, normalize

from .access import CORPORATE, PERSONAL, is_personal, personal_enabled, process_edit
from .models import DesktopPolicy, Device, Job, OcrTemplate, Process, Release, User, get_session, utcnow
from .privacy import mask_pii
from .releases import version_definition
from .security import ADMIN, DEVELOP, OPERATE, VIEW, Principal, _key_material, audit, auth_enabled, token_hash

router = APIRouter()

AUTO = "автопроверка"          # кем «подтверждён» зелёный робот
RUNS_ON = "ПК сотрудников"     # executed_by: по компьютерам и людям аналитику не строим
CODE_TTL, MAX_BAD_CODES = 600, 20
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_codes: Dict[str, Dict[str, Any]] = {}
_bad_codes: List[float] = []
_lock = threading.Lock()


def iso(t: Optional[dt.datetime]) -> Optional[str]:
    return t.isoformat() + "Z" if t else None


# ---------------------------------------------------------------- подпись разрешений
def _signing_key() -> Any:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    return Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"gebrpa:desktop-grants:" + _key_material()).digest())


def public_key() -> str:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    return base64.b64encode(_signing_key().public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def sign(payload: Dict[str, Any]) -> Dict[str, str]:
    """Подписывается ровно тот текст, который уходит на устройство: проверка не зависит от разбора JSON."""
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return {"payload": text, "signature": base64.b64encode(_signing_key().sign(text.encode("utf-8"))).decode()}


# ---------------------------------------------------------------- политика и проверка
def policy_for(db: Session, username: Optional[str]) -> Optional[DesktopPolicy]:
    rows = db.execute(select(DesktopPolicy).order_by(DesktopPolicy.id)).scalars().all()
    default = next((r for r in rows if r.is_default), None)
    if default is None:
        return None  # личные роботы выключены
    return next((r for r in rows if not r.is_default and username in (r.users or [])), default)


def check_process(db: Session, p: Process, version: Optional[int] = None) -> Dict[str, Any]:
    """Светофор версии по политике владельца. approval — нужно ли согласование."""
    policy = policy_for(db, p.owner)
    definition = version_definition(db, p, version or p.version) or {}
    rules = normalize(policy.rules if policy else None)
    res = assess(definition, rules)
    res["errors"] = validate(definition)
    # Без пользователей (сервер на своём компьютере) согласовывать некому: хватает автопроверки
    res["approval"] = auth_enabled(db) and (rules["approval"] == "always" or res["level"] != "green")
    res["policy"] = policy.name if policy else None
    return res


def _refuse(res: Dict[str, Any]) -> None:
    if res["errors"]:
        raise HTTPException(422, {"message": "Процесс содержит ошибки: " + "; ".join(res["errors"][:5]), "check": res})
    if res["violations"]:
        text = "; ".join(f"«{v['title']}»: {v['text']}" for v in res["violations"][:5])
        raise HTTPException(422, {"message": f"Политика не разрешает такого робота: {text}", "check": res})


def recheck(db: Session, p: Process, r: Release) -> None:
    if not is_personal(p):
        raise HTTPException(409, "Процесс уже стал общим — выкладывайте его в тест и прод")
    _refuse(check_process(db, p, r.version))


def _last_release(db: Session, p: Process, status: str) -> Optional[Release]:
    return db.execute(select(Release).where(Release.process_id == p.id, Release.env == "desktop", Release.status == status)
                      .order_by(Release.id.desc())).scalars().first()


def grant_state(db: Session, p: Process) -> Tuple[str, str]:
    """(состояние, пояснение). Робот уходит на компьютер только в состоянии active."""
    if p.stopped:
        return "stopped", f"Остановлен администратором: {p.stopped}"
    if not p.desktop_version:
        return ("pending", "Ждёт согласования") if _last_release(db, p, "pending") else ("draft", "Ещё не опубликован")
    res = check_process(db, p, p.desktop_version)
    if res["errors"] or res["violations"]:
        first = (res["violations"] or [{"title": "Процесс", "text": res["errors"][0] if res["errors"] else ""}])[0]
        return "blocked", f"Правила изменились: «{first['title']}» — {first['text']}"
    done = _last_release(db, p, "approved")
    if res["approval"] and (done is None or done.decided_by == AUTO):
        return "blocked", "Правила стали строже: теперь нужно согласование — опубликуйте робота ещё раз"
    return "active", ""


def robot_out(db: Session, p: Process, admin: bool = False) -> Dict[str, Any]:
    state, note = grant_state(db, p)
    pending = _last_release(db, p, "pending")
    rejected = _last_release(db, p, "rejected")
    shown = check_process(db, p, p.desktop_version or p.version)
    out = {"id": p.id, "name": p.name, "description": p.description, "version": p.version, "desktop_version": p.desktop_version,
           "owner": p.owner, "state": state, "note": note, "level": shown["level"], "reasons": shown["reasons"],
           "violations": shown["violations"], "pending_version": pending.version if pending else None,
           "release_id": pending.id if pending else None,
           "rejected": {"version": rejected.version, "comment": rejected.decision_comment, "by": rejected.decided_by}
           if rejected and not pending and rejected.version > (p.desktop_version or 0) else None}
    if admin:
        runs = dict(db.execute(select(Job.status, func.count()).where(Job.process_id == p.id, Job.source == "desktop")
                               .group_by(Job.status)).all())
        last = db.execute(select(Job).where(Job.process_id == p.id, Job.source == "desktop")
                          .order_by(Job.started_at.desc())).scalars().first()
        owner = db.execute(select(User).where(User.username == p.owner)).scalar_one_or_none()
        from .services import referenced_secrets

        definition = version_definition(db, p, p.desktop_version or p.version) or {}
        out.update({"runs": sum(runs.values()), "failed": runs.get("failed", 0),
                    "hours_saved": round(runs.get("success", 0) * (p.minutes_saved or 0) / 60, 1),
                    "last_run_at": iso(last.started_at) if last else None, "last_status": last.status if last else None,
                    "owner_active": owner.active if owner else None, "secrets": sorted(referenced_secrets(definition)),
                    "uses": _uses(definition)})
    return out


def _uses(definition: Dict[str, Any]) -> List[str]:
    """Какие сайты и программы затрагивает робот — для реестра. Вычисляемые на ходу адреса не видны."""
    from rpa_engine.policy import app_name, host_of, rule_for
    from rpa_engine.selectors import parse_selector

    found = set()
    for n in definition.get("nodes") or []:
        rule, params = rule_for(n.get("type", "")), n.get("params") or {}
        if rule.fixed_host:
            found.add(rule.fixed_host)
        for name in (*rule.hosts, *rule.apps):
            v = str(params.get(name) or "")
            if not v or "{{" in v:
                continue
            try:
                found.add(host_of(v) if name in rule.hosts else
                          app_name(parse_selector(v).get("app", "") if name == "selector" else v))
            except (ValueError, RuntimeError):
                continue
    return sorted(f for f in found if f)


# ================================================================ сотрудник
def device_out(d: Device) -> Dict[str, Any]:
    return {"id": d.id, "username": d.username, "hostname": d.hostname, "os": d.os, "version": d.app_version,
            "revoked": bool(d.revoked), "created_at": iso(d.created_at), "last_seen": iso(d.last_seen)}


@router.get("/api/desktop/overview")
def overview(db: Session = Depends(get_session), who: Principal = Depends(VIEW)) -> Dict[str, Any]:
    policy = policy_for(db, who.username)
    mine = db.execute(select(Process).where(Process.level == PERSONAL, Process.owner == who.username)
                      .order_by(Process.name)).scalars().all()
    devices = db.execute(select(Device).where(Device.username == who.username, Device.revoked.is_(False))
                         .order_by(Device.last_seen.desc())).scalars().all()
    return {"enabled": policy is not None, "can_create": policy is not None and who.can("operator"),
            "policy": {"name": policy.name, "rules": normalize(policy.rules)} if policy else None,
            "devices": [device_out(d) for d in devices], "robots": [robot_out(db, p) for p in mine] if policy else []}


def ai_hint(db: Session, who: Principal) -> str:
    """Добавка к просьбе для модели ИИ: иначе она соберёт личному роботу процесс из запрещённых блоков."""
    blocked = palette(db, who)["blocked"]
    return ("\n\nЭто личный робот сотрудника. НЕ используй блоки: " + ", ".join(sorted(blocked))
            + ". В выражениях {{ … }} доступны только переменные, обычные функции (len, sum, sorted…), today(), now(), datetime, "
              "json, re, math и os.path; сети, файлов и import в них нет.")


@router.get("/api/desktop/palette")
def palette(db: Session = Depends(get_session), who: Principal = Depends(OPERATE)) -> Dict[str, Any]:
    """Какие блоки и шаблоны не подойдут личному роботу — дизайнер и галерея их прячут."""
    from rpa_engine import catalog

    from .api_extra import load_templates

    policy = policy_for(db, who.username)
    rules = normalize(policy.rules if policy else None)
    blocked = {}
    for b in catalog():
        if b["type"] == "desktop.launch":
            continue  # запрещён не блок, а отдельные программы
        res = assess({"nodes": [{"id": "x", "type": b["type"], "params": {}}]}, rules)
        why = [v["text"] for v in res["violations"] if "app=" not in v["text"]]
        if why:
            blocked[b["type"]] = why[0]
    return {"blocked": blocked, "templates": [t["id"] for t in load_templates() if not assess(t["definition"], rules)["violations"]]}


@router.post("/api/desktop/code", status_code=201)
def new_code(db: Session = Depends(get_session), who: Principal = Depends(OPERATE)) -> Dict[str, Any]:
    if not personal_enabled(db):
        raise HTTPException(403, "Личные роботы выключены. Их включает администратор: раздел «Роботы сотрудников»")
    raw = "".join(pysecrets.choice(CODE_ALPHABET) for _ in range(8))
    now = time.time()
    with _lock:
        for k in [k for k, c in _codes.items() if c["username"] == who.username or c["expires"] < now]:
            _codes.pop(k)
        _codes[token_hash(raw)] = {"username": who.username, "user_id": who.user_id, "expires": now + CODE_TTL}
    return {"code": f"{raw[:4]}-{raw[4:]}", "minutes": CODE_TTL // 60}


@router.delete("/api/desktop/devices/{did}", status_code=204)
def revoke_device(did: int, db: Session = Depends(get_session), who: Principal = Depends(OPERATE)) -> Response:
    d = db.get(Device, did)
    if d is None or (d.username != who.username and not who.can("admin")):
        raise HTTPException(404, "Не найдено")
    d.revoked = True
    db.commit()
    audit(db, who, "desktop.revoke", "device", d.id, {"user": d.username, "host": d.hostname})
    return Response(status_code=204)


def personal_edit(p: Process = Depends(process_edit)) -> Process:
    if not is_personal(p):
        raise HTTPException(409, "Это общий процесс: он выкладывается в тест и прод, а не на компьютер сотрудника")
    return p


@router.post("/api/desktop/processes/{pid}/check")
def check_endpoint(p: Process = Depends(personal_edit), db: Session = Depends(get_session)) -> Dict[str, Any]:
    return check_process(db, p)


class PublishIn(BaseModel):
    comment: str = Field("", max_length=2000)


@router.post("/api/desktop/processes/{pid}/publish", status_code=201)
def publish(body: PublishIn, p: Process = Depends(personal_edit), db: Session = Depends(get_session),
            who: Principal = Depends(OPERATE)) -> Dict[str, Any]:
    if not personal_enabled(db):
        raise HTTPException(403, "Личные роботы выключены администратором")
    if p.stopped:
        raise HTTPException(409, f"Робот остановлен администратором: {p.stopped}")
    if grant_state(db, p)[0] == "active" and p.desktop_version == p.version:
        raise HTTPException(409, "Эта версия уже опубликована")
    res = check_process(db, p)
    _refuse(res)
    for old in db.execute(select(Release).where(Release.process_id == p.id, Release.env == "desktop",
                                                Release.status == "pending")).scalars():
        old.status, old.decided_by, old.decided_at = "cancelled", who.username, utcnow()
    r = Release(process_id=p.id, env="desktop", version=p.version, comment=body.comment, requested_by=who.username)
    db.add(r)
    if not res["approval"]:
        r.previous, r.status, r.decided_by, r.decided_at = p.desktop_version, "approved", AUTO, utcnow()
        p.desktop_version = p.version
    db.commit()
    audit(db, who, "desktop.publish", "process", p.id, {"version": p.version, "level": res["level"], "status": r.status})
    return {"status": r.status, "check": res, "robot": robot_out(db, p)}


@router.post("/api/desktop/processes/{pid}/withdraw")
def withdraw(p: Process = Depends(personal_edit), db: Session = Depends(get_session),
             who: Principal = Depends(OPERATE)) -> Dict[str, Any]:
    """Убрать робота с компьютеров владельца; сам процесс остаётся."""
    for r in db.execute(select(Release).where(Release.process_id == p.id, Release.env == "desktop",
                                              Release.status == "pending")).scalars():
        r.status, r.decided_by, r.decided_at = "cancelled", who.username, utcnow()
    p.desktop_version = None
    db.commit()
    audit(db, who, "desktop.withdraw", "process", p.id)
    return robot_out(db, p)


# ================================================================ управление
@router.get("/api/desktop/registry", dependencies=[Depends(DEVELOP)])
def registry(db: Session = Depends(get_session)) -> Dict[str, Any]:
    rows = db.execute(select(Process).where(Process.level == PERSONAL).order_by(Process.name)).scalars().all()
    devices = db.execute(select(Device).where(Device.revoked.is_(False)).order_by(Device.last_seen.desc())).scalars().all()
    return {"enabled": personal_enabled(db), "robots": [robot_out(db, p, admin=True) for p in rows],
            "devices": [device_out(d) for d in devices]}


def personal_process(pid: int, db: Session = Depends(get_session)) -> Process:
    p = db.get(Process, pid)
    if p is None or not is_personal(p):
        raise HTTPException(404, "Личный робот не найден")
    return p


class StopIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@router.post("/api/desktop/processes/{pid}/stop")
def stop(body: StopIn, p: Process = Depends(personal_process), db: Session = Depends(get_session),
         who: Principal = Depends(ADMIN)) -> Dict[str, Any]:
    p.stopped = body.reason
    db.commit()
    audit(db, who, "desktop.stop", "process", p.id, {"reason": body.reason, "owner": p.owner})
    return robot_out(db, p, admin=True)


@router.post("/api/desktop/processes/{pid}/resume")
def resume(p: Process = Depends(personal_process), db: Session = Depends(get_session),
           who: Principal = Depends(ADMIN)) -> Dict[str, Any]:
    p.stopped = None
    db.commit()
    audit(db, who, "desktop.resume", "process", p.id, {"owner": p.owner})
    return robot_out(db, p, admin=True)


class OwnerIn(BaseModel):
    username: str = Field(min_length=1, max_length=200)


@router.post("/api/desktop/processes/{pid}/owner")
def transfer(body: OwnerIn, p: Process = Depends(personal_process), db: Session = Depends(get_session),
             who: Principal = Depends(ADMIN)) -> Dict[str, Any]:
    """Передать робота другому сотруднику. Новый владелец публикует его заново — уже по своей политике."""
    user = db.execute(select(User).where(User.username == body.username)).scalar_one_or_none()
    if user is None or not user.active:
        raise HTTPException(404, "Нет такого активного пользователя")
    if not Principal(user.username, user.role).can("operator"):
        raise HTTPException(422, "Владельцу нужна роль «Оператор» или выше")
    old, p.owner, p.desktop_version = p.owner, user.username, None
    for r in db.execute(select(Release).where(Release.process_id == p.id, Release.env == "desktop",
                                              Release.status == "pending")).scalars():
        r.status, r.decided_by, r.decided_at = "cancelled", who.username, utcnow()
    db.commit()
    audit(db, who, "desktop.transfer", "process", p.id, {"from": old, "to": p.owner})
    return robot_out(db, p, admin=True)


@router.post("/api/desktop/processes/{pid}/promote")
def promote(p: Process = Depends(personal_process), db: Session = Depends(get_session),
            who: Principal = Depends(ADMIN)) -> Dict[str, Any]:
    """Личный робот становится общим процессом: дальше — обычные окружения, роботы и расписания."""
    for r in db.execute(select(Release).where(Release.process_id == p.id, Release.env == "desktop",
                                              Release.status == "pending")).scalars():
        r.status, r.decided_by, r.decided_at = "cancelled", who.username, utcnow()
    p.level, p.desktop_version, p.stopped = CORPORATE, None, None
    db.commit()
    audit(db, who, "desktop.promote", "process", p.id, {"owner": p.owner})
    return {"id": p.id, "name": p.name, "level": p.level}


# ---------------------------------------------------------------- политики
class PolicyIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    users: List[str] = []
    rules: Dict[str, Any] = {}


def policy_out(d: DesktopPolicy) -> Dict[str, Any]:
    return {"id": d.id, "name": d.name, "is_default": bool(d.is_default), "users": d.users or [],
            "rules": normalize(d.rules), "updated_by": d.updated_by, "updated_at": iso(d.updated_at)}


def _apply_policy(d: DesktopPolicy, body: PolicyIn, db: Session, who: Principal) -> None:
    try:
        rules = normalize(body.rules)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    clash = db.execute(select(DesktopPolicy).where(DesktopPolicy.name == body.name)).scalar_one_or_none()
    if clash is not None and clash.id != d.id:
        raise HTTPException(409, "Политика с таким названием уже есть")
    users = [] if d.is_default else sorted({u.strip() for u in body.users if u.strip()})
    for other in db.execute(select(DesktopPolicy)).scalars():
        both = set(users) & set(other.users or []) if other.id != d.id else set()
        if both:
            raise HTTPException(409, f"Уже в политике «{other.name}»: {', '.join(sorted(both))}")
    d.name, d.users, d.rules, d.updated_by, d.updated_at = body.name, users, rules, who.username, utcnow()


@router.get("/api/desktop/policies", dependencies=[Depends(DEVELOP)])
def list_policies(db: Session = Depends(get_session)) -> Dict[str, Any]:
    rows = db.execute(select(DesktopPolicy).order_by(DesktopPolicy.is_default.desc(), DesktopPolicy.name)).scalars()
    return {"defaults": DEFAULTS, "policies": [policy_out(d) for d in rows]}


@router.post("/api/desktop/policies", status_code=201)
def create_policy(body: PolicyIn, db: Session = Depends(get_session), who: Principal = Depends(ADMIN)) -> Dict[str, Any]:
    """Первая политика становится политикой по умолчанию и включает личных роботов."""
    d = DesktopPolicy(is_default=not personal_enabled(db))
    _apply_policy(d, body, db, who)
    db.add(d)
    db.commit()
    audit(db, who, "desktop.policy_create", "desktop_policy", d.id, {"name": d.name, "rules": d.rules, "users": d.users})
    return policy_out(d)


@router.put("/api/desktop/policies/{did}")
def update_policy(did: int, body: PolicyIn, db: Session = Depends(get_session), who: Principal = Depends(ADMIN)) -> Dict[str, Any]:
    d = db.get(DesktopPolicy, did)
    if d is None:
        raise HTTPException(404, "Не найдено")
    _apply_policy(d, body, db, who)
    db.commit()
    audit(db, who, "desktop.policy_update", "desktop_policy", d.id, {"name": d.name, "rules": d.rules, "users": d.users})
    return policy_out(d)


@router.delete("/api/desktop/policies/{did}", status_code=204)
def delete_policy(did: int, db: Session = Depends(get_session), who: Principal = Depends(ADMIN)) -> Response:
    """Удаление политики по умолчанию выключает личных роботов; роботы и остальные политики сохраняются."""
    d = db.get(DesktopPolicy, did)
    if d is None:
        raise HTTPException(404, "Не найдено")
    db.delete(d)
    db.commit()
    audit(db, who, "desktop.policy_delete", "desktop_policy", did, {"name": d.name, "default": bool(d.is_default)})
    return Response(status_code=204)


# ================================================================ GebRPA Desktop
class ConnectIn(BaseModel):
    code: str = Field(max_length=40)
    hostname: str = Field("", max_length=200)
    os: str = Field("", max_length=50)
    version: str = Field("", max_length=50)


@router.post("/api/desktop/connect")
def connect(body: ConnectIn, db: Session = Depends(get_session)) -> Dict[str, Any]:
    raw = "".join(c for c in body.code.upper() if c.isalnum())
    now = time.time()
    with _lock:
        _bad_codes[:] = [t for t in _bad_codes if now - t < 60]
        if len(_bad_codes) >= MAX_BAD_CODES:
            raise HTTPException(429, "Слишком много неверных кодов, подождите минуту")
        c = _codes.pop(token_hash(raw), None)
        if c is None or c["expires"] < now:
            _bad_codes.append(now)
            raise HTTPException(403, "Код неверный или истёк — получите новый: «Мои роботы» → «Подключить компьютер»")
    token = "gbd_" + pysecrets.token_urlsafe(32)
    d = Device(username=c["username"], user_id=c["user_id"], token_hash=token_hash(token), hostname=body.hostname,
               os=body.os, app_version=body.version)
    db.add(d)
    db.commit()
    audit(db, Principal(d.username, "operator"), "desktop.connect", "device", d.id, {"host": d.hostname})
    return {"token": token, "device_id": d.id, "user": d.username, "public_key": public_key()}


def current_device(authorization: str = Header(default=""), db: Session = Depends(get_session)) -> Device:
    """Токен устройства живёт, пока владелец работает: уволенный или пониженный в правах теряет доступ сразу."""
    gone = HTTPException(401, {"code": "device_revoked", "message": "Компьютер отключён — подключите его заново"})
    raw = authorization[7:] if authorization.startswith("Bearer ") else ""
    d = db.execute(select(Device).where(Device.token_hash == token_hash(raw))).scalar_one_or_none() if raw.startswith("gbd_") else None
    if d is None or d.revoked:
        raise gone
    if d.user_id is not None:
        user = db.get(User, d.user_id)
        if user is None or not user.active or user.role == "robot" or not Principal(user.username, user.role).can("operator"):
            raise gone
    elif d.username == "dev" and auth_enabled(db):
        raise gone  # подключён в режиме разработки, а теперь на сервере есть вход
    return d


class SyncIn(BaseModel):
    version: str = Field("", max_length=50)


@router.post("/api/desktop/sync")
def sync(body: SyncIn, d: Device = Depends(current_device), db: Session = Depends(get_session)) -> Dict[str, Any]:
    d.last_seen, d.app_version = utcnow(), body.version or d.app_version
    db.commit()
    policy = policy_for(db, d.username)
    grants, robots = [], []
    if policy is not None:
        rules, now = normalize(policy.rules), int(time.time())
        for p in db.execute(select(Process).where(Process.level == PERSONAL, Process.owner == d.username)
                            .order_by(Process.name)).scalars():
            state, note = grant_state(db, p)
            robots.append({"id": p.id, "name": p.name, "state": state, "note": note, "version": p.version})
            if state != "active":
                continue
            definition = version_definition(db, p, p.desktop_version) or {}
            wanted = {str((n.get("params") or {}).get("template") or "") for n in definition.get("nodes") or []
                      if n.get("type") == "ocr.extract"}
            templates = [t.definition for t in db.execute(select(OcrTemplate)).scalars()] if wanted else []
            grants.append(sign({"device_id": d.id, "process_id": p.id, "name": p.name, "description": p.description or "",
                                "version": p.desktop_version, "definition": definition, "rules": rules,
                                "ocr_templates": templates, "issued_at": now,
                                "expires_at": now + rules["grant_days"] * 86400}))
    return {"enabled": policy is not None, "user": d.username, "server_time": int(time.time()), "grants": grants, "robots": robots}


class RunReport(BaseModel):
    uid: str = Field(min_length=8, max_length=40, pattern=r"^[0-9a-f-]+$")
    process_id: int
    version: int
    status: str = Field(pattern="^(success|failed|cancelled)$")
    started_at: float
    finished_at: float
    trigger: str = Field("manual", pattern="^(manual|schedule)$")
    error: str = Field("", max_length=4000)
    failed_node: Optional[str] = Field(None, max_length=100)
    violation: bool = False


class RunsIn(BaseModel):
    runs: List[RunReport] = Field(max_length=200)


@router.post("/api/desktop/runs")
def report_runs(body: RunsIn, d: Device = Depends(current_device), db: Session = Depends(get_session)) -> Dict[str, Any]:
    """Итоги запусков, в том числе сделанных без связи. Повторная отправка того же запуска не создаёт дубль."""
    who = Principal(d.username, "operator")
    accepted = []
    for r in body.runs:
        accepted.append(r.uid)
        p = db.get(Process, r.process_id)
        seen = db.execute(select(Job.id).where(Job.client_uid == r.uid)).first()
        if seen or p is None or p.owner != d.username:
            continue
        finish = min(max(0.0, r.finished_at), time.time())  # часам компьютера не доверяем: запуск не может быть из будущего
        start = min(max(0.0, r.started_at), finish)
        when = [dt.datetime.fromtimestamp(t, dt.timezone.utc).replace(tzinfo=None) for t in (start, finish)]
        job = Job(process_id=p.id, process_name=p.name, process_version=r.version, inputs={}, outputs={},
                  definition=version_definition(db, p, r.version) or {}, status=r.status, source="desktop",
                  environment="desktop", started_by=d.username, executed_by=RUNS_ON, client_uid=r.uid,
                  error=mask_pii(r.error, True)[:2000] or None, failed_node=r.failed_node,
                  created_at=when[0], started_at=when[0], finished_at=when[1])
        db.add(job)
        db.commit()
        if r.violation:
            audit(db, who, "desktop.policy_violation", "process", p.id, {"job": job.id, "error": job.error})
    d.last_seen = utcnow()
    db.commit()
    return {"accepted": accepted}


@router.post("/api/desktop/disconnect", status_code=204)
def disconnect(d: Device = Depends(current_device), db: Session = Depends(get_session)) -> Response:
    d.revoked = True
    db.commit()
    audit(db, Principal(d.username, "operator"), "desktop.disconnect", "device", d.id, {"host": d.hostname})
    return Response(status_code=204)
