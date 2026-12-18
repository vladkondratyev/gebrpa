"""Отладчик процесса: точки останова, пошаговое выполнение, просмотр и правка
переменных, вычисление выражений на паузе, трасса пройденных блоков.

    dbg = Debugger(breakpoints={"n3"}, step=False)
    ctx = Context(...); ctx.debugger = dbg
    threading.Thread(target=run_process, args=(definition, inputs, ctx)).start()
    dbg.wait_paused(); dbg.snapshot(); dbg.command("step"); dbg.command("continue")
    dbg.command("jump", node="n3", params={"n3": {...}})   # выполнить блок n3 (ещё раз) с новыми параметрами

pause_on_error=True: сбой блока без ветки «ошибка» не завершает процесс, а ставит его на паузу — браузер, окна и
переменные остаются на месте, блок можно поправить и повторить.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict, List, Optional, Set

from .context import Cancelled


def safe(value: Any, limit: int = 4000) -> Any:
    """Значение переменной для показа: JSON-совместимое и не огромное."""
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = json.dumps(repr(value), ensure_ascii=False)
    if len(text) > limit:
        return {"__truncated__": True, "preview": text[:limit] + "…", "size": len(text)}
    return json.loads(text)


JUMPS = ("jump", "run_from")  # выполнить указанный блок: и встать на паузу | и идти дальше по схеме


class Debugger:
    def __init__(self, breakpoints: Optional[Set[str]] = None, step: bool = False, pause_on_error: bool = False) -> None:
        self.breakpoints: Set[str] = set(breakpoints or ())
        self.mode = "step" if step else "run"
        self.state = "running"          # running | paused | finished
        self.current: Optional[str] = None
        self.trace: List[Dict[str, Any]] = []
        self.pause_on_error = pause_on_error
        self.paused_error: Optional[str] = None  # пауза из-за сбоя блока: текст ошибки
        self.nodes: Dict[str, Dict[str, Any]] = {}  # блоки процесса — заполняет движок
        self._target: Optional[str] = None
        self._skip_pause = False
        self._cond = threading.Condition()
        self._action: Optional[str] = None
        self._ctx: Any = None
        self._t0 = 0.0

    # ---------- вызывается движком ----------
    def _pause(self, ctx: Any) -> str:
        with self._cond:
            self.state = "paused"
            self._action = None
            self._cond.notify_all()
            while self._action is None:
                self._cond.wait(0.5)
                ctx.check_cancel()
            action, self._action = self._action, None
            self.state = "running"
            self.paused_error = None
            self._cond.notify_all()
        if action == "stop":
            raise Cancelled("Отладка остановлена")
        self.mode = "run" if action in ("continue", "run_from") else "step"  # после jump — снова пауза
        return action

    def before(self, ctx: Any, node_id: str) -> str:
        """Пауза перед блоком, если нужна. Возвращает блок, который выполнять: после команды jump — другой."""
        self._ctx = ctx
        self.current = node_id
        skip, self._skip_pause = self._skip_pause, False
        if not skip and (self.mode == "step" or node_id in self.breakpoints):
            if self._pause(ctx) in JUMPS and self._target:
                node_id = self.current = self._target
        self._t0 = time.time()
        return node_id

    def on_error(self, ctx: Any, node_id: str, message: str) -> Optional[str]:
        """Сбой блока без ветки «ошибка». Возвращает блок, с которого продолжить, или None — завершить с ошибкой."""
        if not self.pause_on_error:
            return None
        self.paused_error = message
        if self._pause(ctx) not in JUMPS or not self._target:
            return None
        self._skip_pause = True
        return self._target

    def after(self, ctx: Any, node_id: str, handle: Optional[str], error: Optional[str] = None) -> None:
        self.trace.append({"node": node_id, "handle": "error" if error else handle, "error": error,
                           "ms": int((time.time() - self._t0) * 1000)})

    def finish(self) -> None:
        with self._cond:
            self.state = "finished"
            self._cond.notify_all()

    # ---------- вызывается интерфейсом ----------
    def set_params(self, params: Optional[Dict[str, Dict[str, Any]]]) -> None:
        """Параметры блоков, исправленные в дизайнере во время паузы."""
        for node_id, values in (params or {}).items():
            if node_id in self.nodes and isinstance(values, dict):
                self.nodes[node_id]["params"] = values

    def command(self, action: str, node: Optional[str] = None, params: Optional[Dict[str, Dict[str, Any]]] = None) -> None:
        if action not in ("continue", "step", "stop", *JUMPS):
            raise ValueError("Команда: continue, step, jump, run_from или stop")
        if action in JUMPS:
            if self.state != "paused":
                raise ValueError("Выполнить отдельный блок можно только на паузе")
            if node not in self.nodes:
                raise ValueError("Этого блока нет в запущенной схеме — начните отладку заново")
        with self._cond:
            if action != "stop" and self.state == "paused":
                self.set_params(params)
            self._target = node if action in JUMPS else None
            if action == "stop" and self.state != "paused" and self._ctx is not None:
                self._ctx.cancel_event.set()
            self._action = action
            self._cond.notify_all()

    def wait_paused(self, timeout: float = 10) -> bool:
        deadline = time.time() + timeout
        with self._cond:
            while self.state not in ("paused", "finished") and time.time() < deadline:
                self._cond.wait(0.1)
            return self.state == "paused"

    def wait_running(self, timeout: float = 5) -> None:
        """Дождаться, пока движок подхватит команду (для детерминированных тестов и API)."""
        deadline = time.time() + timeout
        with self._cond:
            while self._action is not None and time.time() < deadline:
                self._cond.wait(0.05)

    def variables(self) -> Dict[str, Any]:
        if self._ctx is None:
            return {}
        return {k: safe(self._ctx.mask_value(v)) for k, v in self._ctx.vars.items() if not k.startswith("_")}

    def evaluate(self, expression: str) -> Any:
        if self._ctx is None:
            raise RuntimeError("Процесс ещё не начал выполняться")
        return safe(self._ctx.mask_value(self._ctx.eval(expression)))

    def set_variable(self, name: str, value: Any) -> None:
        if self.state != "paused":
            raise RuntimeError("Менять переменные можно только на паузе")
        self._ctx.vars[name] = value
