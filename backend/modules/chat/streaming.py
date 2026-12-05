"""聊天和摘要的逐行 JSON 输出。"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from core.exceptions import ApplicationError
from modules.chat.cancellation import TurnCancelled

logger = logging.getLogger(__name__)

MEDIA_TYPE = "application/x-ndjson"
HEADERS = {"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"}
Text = Callable[[str], None]


def _event(kind: str, **fields: Any) -> str:
    return json.dumps({"type": kind, **fields}, ensure_ascii=False) + "\n"


async def message_events(submit: Callable[[Text, Text], Awaitable[dict[str, Any]]],
                         **turn: str) -> AsyncIterator[str]:
    """一轮生成的 NDJSON：`start`、可选 `progress_delta`、若干 `delta`、`done`。

    `delta` 就是模型正在写的正文，按顺序拼接后与 `done` 里保存的 `text` 一致；客户端
    不需要"预览替换正式"，也不该再补发整段。
    `start` 带上 `session_id` 与 `client_message_id`，客户端据此调用停止接口；被停止时发
    `cancelled`（带已写正文），续跑会先把这段正文原样再发一遍。
    """
    yield _event("start", **turn)
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    def push(kind: str, text: str) -> None:
        # 这一轮在同步线程里跑。客户端断开后线程可能还在，所以事件循环关闭时安静退出。
        try:
            loop.call_soon_threadsafe(queue.put_nowait, _event(kind, text=text))
        except RuntimeError:
            if not loop.is_closed():
                raise

    task = asyncio.ensure_future(submit(lambda text: push("delta", text),
                                        lambda text: push("progress_delta", text)))
    task.add_done_callback(lambda _: queue.put_nowait(None))
    try:
        while (event := await queue.get()) is not None:
            yield event
        result = await task
    except TurnCancelled as stop:
        # 用户主动停止：把已写的正文交给客户端保留，等它带 resume 续跑。
        yield _event("cancelled", text=stop.partial)
        return
    except ApplicationError as error:
        yield _event("error", status=error.status_code, detail=error.detail)
        return
    except asyncio.CancelledError:
        raise
    except Exception as error:
        logger.warning("chat_stream_failed error_type=%s", type(error).__name__)
        yield _event("error", status=500, detail="回复生成失败，请稍后重试。")
        return
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    yield _event("done", data=result)


async def summary_events(result: dict[str, Any]) -> AsyncIterator[str]:
    yield _event("start")
    yield _event("summary", data=result["summary"])
    yield _event("done", data={"summary_id": result["summary_id"]})
