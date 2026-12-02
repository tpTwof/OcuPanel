import { t } from '../i18n.js'
import { newMessageId } from '../api.js'
import { formatCalendarDate } from '../patient/formatTime.js'
// 路径常量与详情路由的唯一来源是 `routes.js`：这里只做转出。
// 否则 `next` 白名单与准备单路由会各写一份正则，改一处必漏一处。
import { detailRoute, EDIT_PATH, isVisitPath, LIST_PATH } from '../routes.js'

export { detailRoute, EDIT_PATH, isVisitPath, LIST_PATH }

export const scopeLabels = { local: '本机', account: '账号' }
export const fallbackTitle = '就诊准备单'
export const limits = { title: 60, subject_label: 80, location: 180, items: 50, item: 160, questions: 3, question: 300 }

export const sheetPath = (scope, id) => `${LIST_PATH}/${scope}/${id}`

export function makeItem(text, included = false) {
  return { id: newMessageId(), text, included }
}

export function newDraft() {
  return {
    title: '', subject_label: '', location: '', date: '', time: '',
    items: ['检查单原件', '已有就诊资料', '预约凭证'].map((text) => makeItem(t(text))),
    questions: ['', '', ''],
    newItem: '',
  }
}

export function toDraft(content) {
  return {
    title: content.title ?? '', subject_label: content.subject_label ?? '', location: content.location ?? '',
    date: content.appointment?.date ?? '', time: content.appointment?.time ?? '',
    items: content.items,
    questions: Array.from({ length: limits.questions }, (_, index) => content.questions[index] ?? ''),
    newItem: '',
  }
}

const optionalText = (value) => value.trim() || null

export function toContent(draft) {
  return {
    title: optionalText(draft.title),
    subject_label: optionalText(draft.subject_label),
    location: optionalText(draft.location),
    appointment: draft.date ? { date: draft.date, time: draft.time || null } : null,
    items: draft.items.map(({ id, text, included }) => ({ id, text: text.trim(), included })),
    questions: draft.questions.map((text) => text.trim()).filter(Boolean),
  }
}

export function hasPrintableContent(content) {
  return Boolean(content.title || content.subject_label || content.location || content.appointment ||
    content.items.some((item) => item.included) || content.questions.length)
}

export function formatAppointment(appointment) {
  return [formatCalendarDate(appointment?.date), appointment?.time].filter(Boolean).join(' ')
}

export function validAppointment(date, time) {
  if (!date) return !time
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || date.startsWith('0000') ||
      (time && !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(time))) return false
  const parsed = new Date(`${date}T00:00:00Z`)
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === date
}

const tooLong = (value, limit) => value && [...value].length > limit

export function validateDraft(draft, scope) {
  if (draft.time && !draft.date) return t('请补充预约日期，或清空预约时间。')
  if (!validAppointment(draft.date, draft.time)) return t('请填写有效的预约日期和时间。')
  if (draft.newItem.trim()) return t('请先添加或清空正在填写的自定义物品。')
  if (scope === 'account') {
    const content = toContent(draft)
    if (content.items.length > limits.items) return t('账号准备单最多保存 50 项物品，请先移除多余物品。')
    if (tooLong(content.title, limits.title) || tooLong(content.subject_label, limits.subject_label) ||
        tooLong(content.location, limits.location) || content.items.some((item) => tooLong(item.text, limits.item)) ||
        content.questions.some((text) => tooLong(text, limits.question))) {
      return t('旧版准备单含有超出长度限制的文字，请调整后再保存到账号。')
    }
  }
  return ''
}
