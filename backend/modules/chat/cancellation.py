"""一轮生成的停止信号。

`submit` 在线程池里同步运行，停止请求来自另一个请求：用进程内的 Event 通知运行线程，
线程在检查点（每段正文、每次工具调用、每个技能步骤之前）看到信号就抛 `TurnCancelled`。
数据库里的 `care_turns.status` 仍是跨进程/重启后的事实来源。
"""

from __future__ import annotations

from threading import Event, Lock

_active: dict[tuple[str, str], Event] = {}
_lock = Lock()


class TurnCancelled(Exception):
    """用户停止了本轮；`partial` 是已经写出的正文，续跑时接在它后面。"""

    def __init__(self, partial: str = "") -> None:
        super().__init__("回复已停止")
        self.partial = partial


class TurnSignal:
    """运行线程持有的停止信号；`with` 结束即注销。"""

    def __init__(self, session_id: str, client_message_id: str) -> None:
        self._key = (session_id, client_message_id)
        self._event = Event()

    def __enter__(self) -> TurnSignal:
        with _lock:
            _active[self._key] = self._event
        return self

    def __exit__(self, *_exc) -> None:
        with _lock:
            if _active.get(self._key) is self._event:
                del _active[self._key]

    def check(self) -> None:
        if self._event.is_set():
            raise TurnCancelled()


def signal_cancel(session_id: str, client_message_id: str) -> bool:
    """通知运行中的线程停止；本进程没有这一轮时返回 False。"""
    with _lock:
        event = _active.get((session_id, client_message_id))
    if event is None:
        return False
    event.set()
    return True


def turn_is_active(session_id: str, client_message_id: str) -> bool:
    with _lock:
        return (session_id, client_message_id) in _active
