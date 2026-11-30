"""会话业务：历史会话的管理面。

- **历史会话**归这里：跨会话的列表、搜索、标签、收藏、置顶、归档、改名、删除、
  导出与消息分页；
- **单会话内的对话回合**归 `modules/chat`：分级、行动卡、追问与回复。

数据仍写在 chat 模块的 `care_sessions`/`care_messages` 表里（一个会话只有一份
记录）；归属校验由 `modules.chat.service` 提供，避免两处实现走偏。
"""

from __future__ import annotations

import logging
from typing import Any

from starlette.concurrency import run_in_threadpool

from common import cursor as cursor_codec
from core import db
from core.exceptions import ApplicationError
from modules.chat import repository as chat_repository
from modules.conversation.schemas import BookmarkRequest, FeedbackRequest, SearchRequest, TagsRequest
from modules.conversation import repository as repo
from modules.files.repository import list_session_attachments
from modules.user.models import User


async def list_conversations(user: User) -> dict[str, Any]:
    items = await run_in_threadpool(repo.list_conversations, user["id"])
    return {"items": items}


async def conversation_detail(user: User, conversation_id: str) -> dict[str, Any]:
    conv = await run_in_threadpool(repo.get_conversation, user["id"], conversation_id)
    if not conv:
        # 别人的会话与不存在的会话返回同一个 404，不泄露"这条 id 存在"
        raise ApplicationError(status_code=404, detail="会话不存在")
    msgs = await run_in_threadpool(repo.list_messages, user["id"], conversation_id)
    return {"conversation": conv, "messages": msgs}


async def delete_conversation(user: User, conversation_id: str) -> dict[str, Any]:
    deleted = await run_in_threadpool(repo.delete_conversation, user["id"], conversation_id)
    # 越权尝试也伪装成成功会掩盖问题：别人的会话和不存在的会话同样是 404。
    if not deleted:
        raise ApplicationError(status_code=404, detail="会话不存在")
    return {"ok": True}


async def rename_conversation(user: User, conversation_id: str, title: str) -> dict[str, Any]:
    conv = await run_in_threadpool(repo.get_conversation, user["id"], conversation_id)
    if not conv:
        raise ApplicationError(status_code=404, detail="会话不存在")
    await run_in_threadpool(repo.rename_conversation, user["id"], conversation_id, title)
    return {"ok": True}


def create_patient_conversation(user_id: str, title: str) -> dict[str, Any]:
    """患者问询的会话记录。标题用主诉前几个字，方便事后辨认。"""
    return repo.create_conversation(user_id, title or "新的眼部问询")


def append_message(user_id: str, conversation_id: str, role: str, content: str,
                   meta: dict[str, Any] | None = None) -> dict[str, Any]:
    return repo.add_message(user_id, conversation_id, role, content, meta)


def get_conversation(user_id: str, conversation_id: str) -> dict[str, Any] | None:
    return repo.get_conversation(user_id, conversation_id)


def delete(user_id: str, conversation_id: str) -> bool:
    return repo.delete_conversation(user_id, conversation_id)


def transcript(user_id: str, conversation_id: str) -> list[dict[str, Any]]:
    return repo.list_messages(user_id, conversation_id)


def stats(user_id: str) -> dict[str, Any]:
    return repo.stats(user_id)

# ---------------------------------------------------------------------------
# 历史会话管理（原 modules/chat/service.py 的会话管理段）
# ---------------------------------------------------------------------------

def _chat():
    """延迟导入：chat.service 在模块级依赖本模块，反向导入放到调用时。"""
    from modules.chat import service as chat_service

    return chat_service
async def message_list(session_id: str, user: User | None, guest_key: str | None,
                       limit: int | None = None, cursor: str | None = None) -> dict[str, Any]:
    return await run_in_threadpool(_message_list, session_id, user, guest_key, limit, cursor)



def _message_list(session_id: str, user: User | None, guest_key: str | None,
                  limit: int | None, cursor: str | None) -> dict[str, Any]:
    with db.transaction(write=False):
        _chat()._authorize(session_id, user, guest_key)
        card = chat_repository.latest_card(session_id)
        if limit is None and not cursor:
            return {"items": chat_repository.list_messages(session_id), "latest_card": card,
                    "disclosure": _chat().AI_DISCLOSURE}
        effective = limit if limit is not None else 30
        identity = _chat()._identity_key(user, guest_key)
        conditions = {"session_id": session_id}
        anchor = None
        if cursor:
            value = cursor_codec.decode(cursor, "messages", identity, conditions)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ApplicationError(status_code=422, detail="游标无效")
            anchor = value
        rows = chat_repository.list_messages_page(session_id, effective + 1, anchor)
        more = len(rows) > effective
        items = list(reversed(rows[:effective]))
        next_cursor = None
        if more and items:
            next_cursor = cursor_codec.encode(
                "messages", identity, conditions, items[0]["sequence"],
            )
        return {"items": items, "latest_card": card, "next_cursor": next_cursor,
                "disclosure": _chat().AI_DISCLOSURE}



async def search(body: dict[str, Any], user: User | None,
                 guest_key: str | None) -> dict[str, Any]:
    """标题/正文/日期/状态/标签检索；集合级缺凭据为 401。"""
    identity, user_id, guest_hash = _chat()._collection_identity(user, guest_key)
    data = _chat()._validated(SearchRequest, body)
    conditions = {
        "query": data.query, "field": data.field, "scope": data.scope,
        "from": data.date_from, "until": data.date_until, "pinned": data.pinned,
        "tag": data.tag, "limit": data.limit,
    }
    anchor = None
    if data.cursor:
        value = cursor_codec.decode(data.cursor, "search", identity, conditions)
        if not (isinstance(value, list) and len(value) == 2
                and isinstance(value[0], (int, float)) and not isinstance(value[0], bool)
                and isinstance(value[1], str)):
            raise ApplicationError(status_code=422, detail="游标无效")
        anchor = (value[0], value[1])
    items, more = await run_in_threadpool(
        chat_repository.search_sessions, user_id=user_id, guest_hash=guest_hash, scope=data.scope,
        query=data.query, field=data.field, date_from=data.date_from,
        date_until=data.date_until, pinned=data.pinned, tag=data.tag,
        limit=data.limit, anchor=anchor,
    )
    next_cursor = None
    if more and items:
        last = items[-1]
        next_cursor = cursor_codec.encode(
            "search", identity, conditions, [last["_updated_at"], last["session_id"]],
        )
    for item in items:
        item.pop("_updated_at", None)
    return {"items": items, "next_cursor": next_cursor}



async def set_tags(session_id: str, body: dict[str, Any], user: User | None,
                   guest_key: str | None) -> dict[str, Any]:
    return await run_in_threadpool(_set_tags, session_id, body, user, guest_key)



def _set_tags(session_id: str, body: dict[str, Any], user: User | None,
              guest_key: str | None) -> dict[str, Any]:
    with db.transaction() as conn:
        _chat()._ensure_writable(_chat()._authorize(session_id, user, guest_key))
        tags = _chat()._validated(TagsRequest, body).tags
        saved = chat_repository.replace_tags(session_id, tags, conn)
    return {"session_id": session_id, "tags": saved}



async def set_bookmark(session_id: str, message_id: str, body: dict[str, Any],
                       user: User | None, guest_key: str | None) -> dict[str, Any]:
    return await run_in_threadpool(_set_bookmark, session_id, message_id, body, user, guest_key)



def _set_bookmark(session_id: str, message_id: str, body: dict[str, Any],
                  user: User | None, guest_key: str | None) -> dict[str, Any]:
    with db.transaction() as conn:
        _chat()._ensure_writable(_chat()._authorize(session_id, user, guest_key))
        if not chat_repository.get_message(session_id, message_id):
            raise ApplicationError(status_code=404, detail="记录不存在")
        bookmarked = _chat()._validated(BookmarkRequest, body).bookmarked
        chat_repository.set_message_flag(session_id, message_id, "bookmarked", bookmarked, conn)
    return {"message_id": message_id, "bookmarked": bookmarked}



async def bookmarks(session_id: str, user: User | None, guest_key: str | None,
                    limit: int | None = None, cursor: str | None = None) -> dict[str, Any]:
    return await run_in_threadpool(_bookmarks, session_id, user, guest_key, limit, cursor)



def _bookmarks(session_id: str, user: User | None, guest_key: str | None,
               limit: int | None, cursor: str | None) -> dict[str, Any]:
    with db.transaction(write=False):
        _chat()._authorize(session_id, user, guest_key)
        effective = limit if limit is not None else 30
        identity = _chat()._identity_key(user, guest_key)
        conditions = {"session_id": session_id}
        anchor = None
        if cursor:
            value = cursor_codec.decode(cursor, "bookmarks", identity, conditions)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ApplicationError(status_code=422, detail="游标无效")
            anchor = value
        rows = chat_repository.list_bookmarks_page(session_id, effective + 1, anchor)
        more = len(rows) > effective
        items = rows[:effective]
        next_cursor = None
        if more and items:
            next_cursor = cursor_codec.encode(
                "bookmarks", identity, conditions, items[-1]["sequence"],
            )
        return {"items": items, "next_cursor": next_cursor}



async def set_feedback(session_id: str, message_id: str, body: dict[str, Any],
                       user: User | None, guest_key: str | None) -> dict[str, Any]:
    return await run_in_threadpool(_set_feedback, session_id, message_id, body, user, guest_key)



def _set_feedback(session_id: str, message_id: str, body: dict[str, Any],
                  user: User | None, guest_key: str | None) -> dict[str, Any]:
    with db.transaction() as conn:
        _chat()._ensure_writable(_chat()._authorize(session_id, user, guest_key))
        message = chat_repository.get_message(session_id, message_id)
        if not message:
            raise ApplicationError(status_code=404, detail="记录不存在")
        if message["role"] != "assistant":
            raise ApplicationError(status_code=422, detail="只能评价助手回复")
        if message["status"] != "completed":
            raise ApplicationError(status_code=409, detail="回复尚未完成")
        category = _chat()._validated(FeedbackRequest, body).category
        chat_repository.set_message_flag(session_id, message_id, "feedback_category", category, conn)
    return {"message_id": message_id, "category": category}



async def detail(session_id: str, user: User | None, guest_key: str | None) -> dict[str, Any]:
    return await run_in_threadpool(_detail, session_id, user, guest_key)



def _detail(session_id: str, user: User | None, guest_key: str | None) -> dict[str, Any]:
    with db.transaction(write=False):
        session = _chat()._authorize(session_id, user, guest_key)
        cards = chat_repository.list_cards(session_id)
        transcript = []
        if user and session.get("conversation_id"):
            transcript = repo.list_messages(user["id"], session["conversation_id"])
        return {
            "session": session,
            "facts": chat_repository.list_facts(session_id),
            "cards": cards,
            "latest_card": cards[-1] if cards else None,
            "attachments": list_session_attachments(session_id),
            "materials": chat_repository.list_materials(session_id),
            "reminders": chat_repository.list_reminders(session_id),
            "summary": chat_repository.latest_summary(session_id),
            "transcript": transcript,
            "messages": chat_repository.list_messages(session_id),
            "disclosure": _chat().AI_DISCLOSURE,
            "limits": list(_chat().PLATFORM_LIMITS),
        }



async def history(user: User | None, guest_key: str | None = None,
                  archived: bool = False) -> dict[str, Any]:
    """问询历史。归档列表只含已归档会话；集合级无凭据才是 401。"""
    if not user:
        if not guest_key:
            raise ApplicationError(status_code=401, detail="未登录")
        items = await run_in_threadpool(chat_repository.list_guest_sessions, guest_key, 50, archived)
        return {"items": items, "rules_version": _chat().RULE_VERSION}
    items = await run_in_threadpool(chat_repository.list_sessions, user["id"], -1, archived)
    return {"items": items, "rules_version": _chat().RULE_VERSION}



async def set_pin(session_id: str, pinned: bool, user: User | None,
                  guest_key: str | None) -> dict[str, Any]:
    """置顶或取消置顶；对象级一律先归属判断，不可见就是 404。"""
    return await run_in_threadpool(_set_pin, session_id, pinned, user, guest_key)



def _set_pin(session_id: str, pinned: bool, user: User | None,
             guest_key: str | None) -> dict[str, Any]:
    with db.transaction(write=False):
        session = _chat()._authorize(session_id, user, guest_key)
    # 先归属、再状态：归档会话必须先恢复；无字段错误可发生，pin 只有布尔。
    if pinned and session.get("archived_at"):
        raise ApplicationError(status_code=409, detail="请先恢复归档对话")
    ts = chat_repository.set_pin(session_id, pinned)
    return {"session_id": session_id, "pinned_at": chat_repository.iso(ts) if ts else None}



async def set_archive(session_id: str, archived: bool, user: User | None,
                      guest_key: str | None) -> dict[str, Any]:
    """归档或恢复；恢复后回到原来的更新时间位置。"""
    return await run_in_threadpool(_set_archive, session_id, archived, user, guest_key)



def _set_archive(session_id: str, archived: bool, user: User | None,
                 guest_key: str | None) -> dict[str, Any]:
    with db.transaction(write=False):
        _chat()._authorize(session_id, user, guest_key)
    result = chat_repository.set_archive(session_id, archived)
    return {
        "session_id": session_id,
        "archived_at": chat_repository.iso(result["archived_at"]) if result["archived_at"] else None,
        "pinned_at": chat_repository.iso(result["pinned_at"]) if result["pinned_at"] else None,
    }



async def export_all(user: User) -> dict[str, Any]:
    """导出当前账号的全部患者记录。"""
    return await run_in_threadpool(_export_all, user["id"])



def _export_all(user_id: str) -> dict[str, Any]:
    with db.transaction(write=False):
        # 导出必须包含归档会话：归档只是从日常列表移走，不是删除。
        sessions = (chat_repository.list_sessions(user_id)
                    + chat_repository.list_sessions(user_id, archived=True))
        exported = [chat_repository.export_session(session["session_id"]) for session in sessions]
    return {
        "exported_at": _chat()._now_iso(),
        "ai_generated": True,
        "schema_version": _chat().EXPORT_SCHEMA_VERSION,
        "sessions": exported,
        "disclosure": _chat().AI_DISCLOSURE,
    }



async def export_one(session_id: str, user: User | None,
                     guest_key: str | None) -> dict[str, Any]:
    """导出单个问询会话的全部记录；与全量导出并存，对象级越权一律 404。"""
    return await run_in_threadpool(_export_one, session_id, user, guest_key)



def _export_one(session_id: str, user: User | None,
                guest_key: str | None) -> dict[str, Any]:
    with db.transaction(write=False):
        _chat()._authorize(session_id, user, guest_key)
        exported = chat_repository.export_session(session_id)
    if exported is None:
        raise ApplicationError(status_code=404, detail="记录不存在")
    return {
        "exported_at": _chat()._now_iso(),
        "ai_generated": True,
        "schema_version": _chat().EXPORT_SCHEMA_VERSION,
        "session": exported,
        "disclosure": _chat().AI_DISCLOSURE,
    }



async def rename(session_id: str, title: str, user: User | None, guest_key: str | None) -> dict[str, str]:
    return await run_in_threadpool(_rename, session_id, title, user, guest_key)



def _rename(session_id: str, title: str, user: User | None, guest_key: str | None) -> dict[str, str]:
    with db.transaction():
        _chat()._authorize(session_id, user, guest_key)
        chat_repository.rename_session(session_id, title)
    return {"session_id": session_id, "title": title}



async def remove(session_id: str, user: User | None, guest_key: str | None) -> dict[str, Any]:
    """删除一次问询记录及其资料、提醒。"""
    return await run_in_threadpool(_remove, session_id, user, guest_key)



def _remove(session_id: str, user: User | None, guest_key: str | None) -> dict[str, Any]:
    with db.transaction():
        session = _chat()._authorize(session_id, user, guest_key)
        chat_repository.delete_session(session_id)
        if user and session.get("conversation_id"):
            delete(user["id"], session["conversation_id"])
    return {"ok": True}

# ---------------------------------------------------------------------------
# 一次提交的编排（原 dialogue.py）
# ---------------------------------------------------------------------------
logger = logging.getLogger(__name__)
