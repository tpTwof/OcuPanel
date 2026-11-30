"""聊天和摘要的逐行 JSON 输出。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any

from core.exceptions import ApplicationError
from modules.chat.agent import ReplyPhase

MEDIA_TYPE = "application/x-ndjson"
HEADERS = {"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"}


def _event(kind: str, **fields: Any) -> str:
    return json.dumps({"type": kind, **fields}, ensure_ascii=False) + "\n"


def _sections(kind: str, source: dict[str, Any], groups: tuple[tuple[str, ...], ...],
              *, immediate: bool = False) -> Iterator[str]:
    for group in groups:
        yield _event(kind, data={key: source[key] for key in group if key in source}, immediate=immediate)


async def message_events(
    submit: Callable[[Callable[[ReplyPhase], None]], Awaitable[dict[str, Any]]],
) -> AsyncIterator[str]:
    yield _event("start")
    loop = asyncio.get_running_loop()
    events: asyncio.Queue[ReplyPhase | None] = asyncio.Queue()

    def progress(phase: ReplyPhase) -> None:
        # The synchronous turn runs in a thread. Disconnects may outlive that thread.
        try:
            loop.call_soon_threadsafe(events.put_nowait, phase)
        except RuntimeError:
            if not loop.is_closed():
                raise

    task = asyncio.ensure_future(submit(progress))
    task.add_done_callback(lambda _: events.put_nowait(None))
    try:
        while (phase := await events.get()) is not None:
            yield _event("progress", phase=phase)
        result = await task
    except ApplicationError as error:
        yield _event("error", status=error.status_code, detail=error.detail)
        return
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    reply = result["assistant_message"]
    card = result["card"]
    immediate = card["level"] in {"emergency", "urgent"}
    text = reply["text"]
    if text:
        yield _event("delta", text=text, immediate=immediate)
    if reply["meta"].get("card_delivery") == "final":
        opening = ("level", "level_label", "headline", "version")
        actions = ("timeframe", "destination")
        groups = (opening + actions + ("self_actions",),) if immediate else (opening, actions, ("self_actions",))
        yield_groups = (*groups, ("escalation",),
                        ("narrative", "basis", "sources", "missing", "degraded", "timeframe_source", "rules"))
        for line in _sections("advice", card, yield_groups, immediate=immediate):
            yield line
    yield _event("done", data=result)


async def summary_events(result: dict[str, Any]) -> AsyncIterator[str]:
    yield _event("start")
    for line in _sections("summary", result["summary"], (
        ("generated_at", "complaint", "onset", "laterality"), ("card",), ("reminders",),
        ("materials",), ("material_checks", "material_comparisons"), ("disclosure", "limits"),
    )):
        yield line
    yield _event("done", data={"summary_id": result["summary_id"]})
