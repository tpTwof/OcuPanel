const DAY_MS = 24 * 60 * 60 * 1000
const RECENT_GROUPS = ['置顶', '今天', '昨天', '7 天内', '30 天内']
const UNKNOWN_DATE = '日期未知'

function localDay(date) {
  // 按本地日历日期比较，避免夏令时切换日的实际长度影响分档。
  return Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / DAY_MS
}

function groupLabel(session, today) {
  if (session.pinned_at) return '置顶'

  const updated = new Date(session.updated_at ?? '')
  const date = Number.isNaN(updated.getTime()) ? new Date(session.created_at ?? '') : updated
  if (Number.isNaN(date.getTime())) return UNKNOWN_DATE

  const age = today - localDay(date)
  if (age <= 0) return '今天'
  if (age === 1) return '昨天'
  if (age <= 7) return '7 天内'
  if (age <= 30) return '30 天内'
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`
}

export function groupSessionHistory(sessions, now = new Date()) {
  const groups = new Map()
  const today = localDay(now)

  for (const session of sessions) {
    const label = groupLabel(session, today)
    if (!groups.has(label)) groups.set(label, [])
    groups.get(label).push(session)
  }

  const months = [...groups.keys()].filter((label) => /^\d{4}-\d{2}$/.test(label)).sort().reverse()
  return [...RECENT_GROUPS, ...months, UNKNOWN_DATE]
    .filter((label) => groups.has(label))
    .map((label) => ({ label, sessions: groups.get(label) }))
}
