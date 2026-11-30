const DATE_FORMAT = /^\d{4}-\d{2}-\d{2}$/
const TIME_FORMAT = /^(?:[01]\d|2[0-3]):[0-5]\d$/
const PERIOD = /^(凌晨|早上|上午|中午|下午|傍晚|晚上)\s*/
const PM_PERIODS = ['下午', '傍晚', '晚上']
const encoder = new TextEncoder()

function validDate(value) {
  if (!DATE_FORMAT.test(value) || value.startsWith('0000')) return false
  const date = new Date(`${value}T00:00:00Z`)
  return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(value)
}

function twoDigits(value) {
  return String(value).padStart(2, '0')
}

function parseTime(text) {
  const period = text.match(PERIOD)?.[1]
  const clock = text.replace(PERIOD, '')
  const numeric = clock.match(/^(\d{1,2}):(\d{2})(?::00)?$/)
  const written = clock.match(/^(\d{1,2})\s*[点时]\s*(?:(\d{1,2})\s*分?|半)?$/)
  const parts = numeric || written
  if (!parts) return ''

  let hour = Number(parts[1])
  const minute = clock.endsWith('半') ? 30 : Number(parts[2] || 0)
  if (period) {
    if (hour > 12 || (hour === 0 && period !== '凌晨')) return ''
    if (period === '晚上' && hour === 12) return ''
    if (period === '凌晨' && hour === 12) hour = 0
    if (PM_PERIODS.includes(period) && hour < 12) hour += 12
    if (period === '中午' && hour < 12) {
      if (hour > 2) return ''
      hour += 12
    }
  }
  const time = `${twoDigits(hour)}:${twoDigits(minute)}`
  return TIME_FORMAT.test(time) ? time : ''
}

export function prefillCalendarDate(dueText) {
  const blank = { date: '', time: '', allDay: true }
  // Only prefill a single explicit date. Relative dates and ranges need patient input.
  const text = dueText.normalize('NFKC').trim()
    .replace(/^(?:(?:眼科)?复查|复诊|返诊|随访)\s*[:：]\s*/, '')
    .replace(/^(?:请)?于\s*/, '')
    .replace(/\s*(?:(?:眼科)?复查|复诊|返诊|随访)?[。.!！]?$/, '')
    .replace(/^(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]/, '$1-$2-$3 ')
  const parts = text.match(/^(\d{4})\s*([-/.])\s*(\d{1,2})\s*\2\s*(\d{1,2})(?!\d)(.*)$/)
  if (!parts) return blank

  const [, year, , month, day, remainder] = parts
  const date = `${year}-${twoDigits(month)}-${twoDigits(day)}`
  if (!validDate(date)) return blank

  const details = remainder.trim().replace(/^T(?=\d)/, '')
  if (!details || details === '全天') return { date, time: '', allDay: true }
  if (!details.replace(PERIOD, '')) return { date, time: '', allDay: false }

  const time = parseTime(details)
  return time ? { date, time, allDay: false } : blank
}

export function calendarStart({ date, time, allDay }) {
  if (!validDate(date)) return null
  if (allDay) return { date: date.replaceAll('-', '') }
  if (!TIME_FORMAT.test(time)) return null

  const local = new Date(`${date}T${time}:00`)
  // A skipped local time (for example at a DST transition) rolls forward in Date.
  const [year, month, day] = date.split('-').map(Number)
  const [hour, minute] = time.split(':').map(Number)
  if (local.getFullYear() !== year || local.getMonth() + 1 !== month || local.getDate() !== day ||
    local.getHours() !== hour || local.getMinutes() !== minute ||
    local.getUTCFullYear() < 1 || local.getUTCFullYear() > 9999) return null
  return { instant: local }
}

function utcStamp(date) {
  return date.toISOString().slice(0, 19).replace(/[-:]/g, '') + 'Z'
}

function escapeText(value) {
  return value.replace(/\\/g, '\\\\').replace(/\r\n|\r|\n/g, '\\n').replace(/[,;]/g, '\\$&')
}

function foldLine(line) {
  let result = ''
  let bytes = 0
  for (const character of line) {
    const size = encoder.encode(character).length
    if (bytes + size > 75) {
      result += '\r\n '
      bytes = 1
    }
    result += character
    bytes += size
  }
  return result
}

export function createCalendarEvent({ reminderId, title, start }, now = new Date()) {
  return [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//OcuPanel//Calendar Export//ZH',
    'BEGIN:VEVENT',
    `UID:${escapeText(reminderId)}@ocupanel`,
    `DTSTAMP:${utcStamp(now)}`,
    start.date ? `DTSTART;VALUE=DATE:${start.date}` : `DTSTART:${utcStamp(start.instant)}`,
    `SUMMARY:${escapeText(title)}`,
    'END:VEVENT',
    'END:VCALENDAR',
    '',
  ].map(foldLine).join('\r\n')
}

export function formatCalendarCopy({ title, date, time, allDay }, timeZone) {
  return `${title}\n${date} ${allDay ? '全天' : `${time}（${timeZone}）`}`
}
