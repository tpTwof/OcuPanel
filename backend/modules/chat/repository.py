"""患者记录的稳定存储入口，以及跨记录类型的会话导出。"""

from __future__ import annotations

from typing import Any

from modules.chat.repositories.assessments import (
    add_facts as add_facts,
    load_input as load_input,
    merge_input as merge_input,
    append_input as append_input,
    input_version as input_version,
    latest_event as latest_event,
    list_events as list_events,
    update_explanation as update_explanation,
    previous_referral as previous_referral,
    list_facts as list_facts,
    add_decision as add_decision,
    next_card_version as next_card_version,
    add_card as add_card,
    latest_card as latest_card,
    get_card as get_card,
    list_cards as list_cards,
    get_decision as get_decision,
    list_decisions as list_decisions,
)
from modules.chat.repositories.messages import (
    add_message as add_message,
    get_message as get_message,
    list_messages as list_messages,
    list_messages_page as list_messages_page,
    list_bookmarks_page as list_bookmarks_page,
    set_message_flag as set_message_flag,
    message_attempt as message_attempt,
    save_message_response as save_message_response,
    remove_failed_attempt as remove_failed_attempt,
    start_turn as start_turn,
    request_cancel as request_cancel,
    complete_turn as complete_turn,
    fail_turn as fail_turn,
    get_turn as get_turn,
)
from modules.chat.repositories.records import (
    add_material as add_material,
    list_materials as list_materials,
    add_reminder as add_reminder,
    list_reminders as list_reminders,
    add_summary as add_summary,
    latest_summary as latest_summary,
    summary_for_advice as summary_for_advice,
    list_summaries as list_summaries,
    list_personal_records as list_personal_records,
)
from modules.chat.repositories.schema import SCHEMA as SCHEMA, init_schema as init_schema
from modules.chat.repositories.sessions import (
    iso as iso,
    guest_key_hash as guest_key_hash,
    create_session as create_session,
    get_session as get_session,
    guest_key_hash_for_session as guest_key_hash_for_session,
    list_sessions as list_sessions,
    list_guest_sessions as list_guest_sessions,
    set_pin as set_pin,
    set_archive as set_archive,
    replace_tags as replace_tags,
    search_sessions as search_sessions,
    touch_session as touch_session,
    rename_session as rename_session,
    delete_session as delete_session,
    session_count as session_count,
    purge_guest_sessions as purge_guest_sessions,
)


def export_session(session_id: str) -> dict[str, Any] | None:
    """导出单个会话的全部记录（隐私条款里的"导出"入口）。"""
    session = get_session(session_id)
    if not session:
        return None
    return {
        "session": session,
        "facts": list_facts(session_id),
        "messages": list_messages(session_id),
        "events": list_events(session_id),
        "decisions": list_decisions(session_id),
        "cards": list_cards(session_id),
        "materials": list_materials(session_id),
        "reminders": list_reminders(session_id),
        "summary": latest_summary(session_id),
        "summaries": list_summaries(session_id),
    }
