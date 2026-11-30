// 时间展示：全站只此一份，避免每个页面各写一套 toLocaleString。
// 空值留空；无法解析时原样显示服务端字符串，不猜日期。

const DATE_TIME = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
})

const DATE_ONLY = new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: 'numeric', day: 'numeric' })

function parse(value) {
  if (!value) return null
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

export function formatDateTime(value) {
  const date = parse(value)
  return date ? DATE_TIME.format(date) : String(value || '')
}

export function formatDate(value) {
  const date = parse(value)
  return date ? DATE_ONLY.format(date) : String(value || '')
}
