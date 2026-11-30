// 对话页底部的保存提示：显示什么、留多久，都集中在这里。
// 摘要保存后正文不再铺回消息下面，用户靠这条提示去「摘要与日历」看全文。

/** 提示停留多久后自动消失。 */
export const SAVED_NOTICE_MS = 3000

/**
 * 底部提示当前该显示什么。
 *
 * @param {{ pending?: boolean, section?: string | null }} [state]
 *   `pending` 是摘要正在生成；`section` 是刚保存成功的分区。
 * @returns {{ text: string, section: string | null } | null} 没有提示时返回 null。
 */
export function saveNotice({ pending = false, section = null } = {}) {
  if (pending) return { text: '正在生成摘要…', section: null }
  if (section === 'summaries') return { text: '摘要已保存', section }
  if (section === 'reminders') return { text: '提醒已保存', section }
  return null
}
