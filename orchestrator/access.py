"""Кто видит и меняет процесс.

Корпоративные процессы (level = corporate) — как раньше: смотрят все, меняют разработчики.
Личные (level = personal) собирает сам сотрудник с ролью «Оператор» и выше: видят владелец и разработчики
(им согласовывать), меняет владелец или администратор. На серверных роботах личные процессы не запускаются.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .models import DesktopPolicy, Job, Process, get_session
from .security import OPERATE, VIEW, Principal

PERSONAL, CORPORATE = "personal", "corporate"
NOT_ON_SERVER = ("Это личный робот: он запускается на компьютере владельца через GebRPA Desktop. "
                 "Чтобы запускать его на сервере, администратор переводит робота в общие процессы.")


def is_personal(p: Any) -> bool:
    return p.level == PERSONAL


def can_view(p: Process, who: Principal) -> bool:
    return not is_personal(p) or p.owner == who.username or who.can("developer")


def can_edit(p: Process, who: Principal) -> bool:
    if not is_personal(p):
        return who.can("developer")
    return who.can("admin") or (p.owner == who.username and who.can("operator"))


def process_view(pid: int, db: Session = Depends(get_session), who: Principal = Depends(VIEW)) -> Process:
    p = db.get(Process, pid)
    if p is None or not can_view(p, who):  # чужой личный робот неотличим от несуществующего
        raise HTTPException(404, "Не найдено")
    return p


def process_edit(p: Process = Depends(process_view), who: Principal = Depends(VIEW)) -> Process:
    if not can_edit(p, who):
        raise HTTPException(403, "Личного робота меняет его владелец" if is_personal(p)
                            else "Недостаточно прав: нужна роль «developer»")
    return p


def visible_processes(who: Principal) -> Any:
    """Условие для select(Process)."""
    return True if who.can("developer") else or_(Process.level != PERSONAL, Process.owner == who.username)


def visible_jobs(who: Principal) -> Any:
    return True if who.can("developer") else or_(Job.source != "desktop", Job.started_by == who.username)


def job_view(jid: int, db: Session = Depends(get_session), who: Principal = Depends(VIEW)) -> Job:
    j = db.get(Job, jid)
    if j is None or (j.source == "desktop" and j.started_by != who.username and not who.can("developer")):
        raise HTTPException(404, "Не найдено")
    return j


def require_server_process(p: Optional[Process]) -> None:
    """Расписания, триггеры, очереди и вызовы из других процессов — только для общих процессов."""
    if p is not None and is_personal(p):
        raise HTTPException(409, NOT_ON_SERVER)


# ---------------------------------------------------------------- личные роботы включает администратор
def personal_enabled(db: Session) -> bool:
    return db.execute(select(DesktopPolicy.id).where(DesktopPolicy.is_default.is_(True))).first() is not None


def new_process_fields(db: Session, who: Principal, personal: Optional[bool] = None) -> dict:
    """Владелец и уровень нового процесса. Оператор создаёт только личных роботов и только если они включены."""
    personal = (not who.can("developer")) if personal is None else personal
    if not personal:
        if not who.can("developer"):
            raise HTTPException(403, "Общие процессы создают разработчики")
        return {"owner": who.username, "level": CORPORATE}
    if not personal_enabled(db):
        raise HTTPException(403, "Личные роботы выключены. Их включает администратор: раздел «Роботы сотрудников»")
    return {"owner": who.username, "level": PERSONAL}


def PERSONAL_OR_DEVELOPER(who: Principal = Depends(OPERATE), db: Session = Depends(get_session)) -> Principal:  # noqa: N802
    if not who.can("developer") and not personal_enabled(db):
        raise HTTPException(403, "Недостаточно прав: нужна роль «developer»")
    return who
