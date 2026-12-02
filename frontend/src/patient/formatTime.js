// 时间展示：全站只此一份，避免每个页面各写一套 toLocaleString。
// 空值留空；无法解析时原样显示服务端字符串，不猜日期。

import { getLanguage } from '../preferences.js'

const DATE_ONLY = { year: 'numeric', month: 'numeric', day: 'numeric' }
const DATE_TIME = { ...DATE_ONLY, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }
const CALENDAR_DATE = { ...DATE_ONLY, timeZone: 'UTC' }
const DATE_MONTH = { year: 'numeric', month: 'short', timeZone: 'UTC' }
const dateOnlyPattern = /^\d{4}-\d{2}-\d{2}$/

function parse(value) {
  if (!value) return null
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

export function formatDateTime(value) {
  const date = parse(value)
  return date ? date.toLocaleString(getLanguage(), DATE_TIME) : String(value || '')
}

export function formatDate(value) {
  const date = parse(value)
  const options = dateOnlyPattern.test(value) ? CALENDAR_DATE : DATE_ONLY
  return date ? date.toLocaleDateString(getLanguage(), options) : String(value || '')
}

export function formatCalendarDate(value) {
  return getLanguage() === 'en' && dateOnlyPattern.test(value) ? formatDate(value) : value
}

export function formatHistoryMonth(value) {
  if (getLanguage() !== 'en' || !/^\d{4}-\d{2}$/.test(value)) return value
  return new Date(`${value}-01`).toLocaleDateString(getLanguage(), DATE_MONTH)
}
