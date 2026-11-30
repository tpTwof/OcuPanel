import assert from 'node:assert/strict'
import test from 'node:test'

import { calendarStart, createCalendarEvent, formatCalendarCopy, prefillCalendarDate } from '../src/patient/calendar.js'

const now = new Date('2026-11-28T02:00:00Z')

test('prefills a single explicit date and time from existing reminder text', () => {
  for (const [text, time] of [
    ['2026 年 12 月 8 日上午 9 点复查', '09:00'],
    ['复诊：２０２６/１２/８ 下午 ３ 点半', '15:30'],
    ['请于2026年12月8日凌晨0点05分复诊。', '00:05'],
    ['2026-12-08T23:59:00', '23:59'],
  ]) {
    assert.deepEqual(prefillCalendarDate(text), { date: '2026-12-08', time, allDay: false }, text)
  }
  assert.deepEqual(prefillCalendarDate('2026年12月8日复查'), { date: '2026-12-08', time: '', allDay: true })
  assert.deepEqual(prefillCalendarDate('2026年12月8日上午复查'), { date: '2026-12-08', time: '', allDay: false })
})

test('leaves the date blank for relative, vague, ambiguous and invalid dates', () => {
  for (const text of [
    '两周后复查', '定期复查', '12月8日', '2026年12月8日左右', '2026年12月8日晚上12点复诊',
    '2026-12-08 至 2026-12-09', '2026年2月29日', '2026年12月8日之后',
  ]) {
    assert.deepEqual(prefillCalendarDate(text), { date: '', time: '', allDay: true }, text)
  }
})

test('exports all-day dates literally and converts times near midnight to UTC', () => {
  const originalTimeZone = process.env.TZ
  try {
    for (const [timeZone, time, expected] of [
      ['Asia/Shanghai', '00:05', '20261207T160500Z'],
      ['America/Los_Angeles', '23:55', '20261209T075500Z'],
    ]) {
      process.env.TZ = timeZone
      const date = '2026-12-08'
      const event = { reminderId: 'test-reminder', title: '复查安排' }
      const allDay = calendarStart({ date, time: '', allDay: true })
      assert.ok(createCalendarEvent({ ...event, start: allDay }, now).includes('DTSTART;VALUE=DATE:20261208\r\n'))
      const timed = calendarStart({ date, time, allDay: false })
      assert.ok(createCalendarEvent({ ...event, start: timed }, now).includes(`DTSTART:${expected}\r\n`))
    }
    assert.equal(calendarStart({ date: '2026-03-08', time: '02:30', allDay: false }), null)
  } finally {
    if (originalTimeZone === undefined) delete process.env.TZ
    else process.env.TZ = originalTimeZone
  }
})

test('writes a single private event with a stable UID and escaped UTF-8 text', () => {
  const event = {
    reminderId: '75bdc57db7f2488991de031a109b1587',
    title: `${'个人安排📅'.repeat(8)},;\\\nDESCRIPTION:换行后的标题文字`,
    start: { date: '20261208' },
    source_text: '诊单原文',
    due_text: '两周后复查',
    note: '症状记录',
    session_id: '/sessions/test',
    guest_key: 'test-guest-key',
  }
  const ics = createCalendarEvent(event, now)
  assert.ok(ics.split('\r\n').every((line) => Buffer.byteLength(line) <= 75))
  const unfolded = ics.replace(/\r\n /g, '')
  assert.deepEqual(unfolded.trimEnd().split('\r\n').map((line) => line.split(':')[0].split(';')[0]), [
    'BEGIN', 'VERSION', 'PRODID', 'BEGIN', 'UID', 'DTSTAMP', 'DTSTART', 'SUMMARY', 'END', 'END',
  ])
  assert.ok(unfolded.includes(`SUMMARY:${'个人安排📅'.repeat(8)}\\,\\;\\\\\\nDESCRIPTION:换行后的标题文字\r\n`))
  for (const extra of [event.source_text, event.due_text, event.note, event.session_id, event.guest_key]) {
    assert.ok(!ics.includes(extra))
  }
  const edited = createCalendarEvent({ ...event, title: '个人安排', start: { date: '20261209' } }, new Date())
  assert.equal(edited.match(/^UID:.*$/m)[0], unfolded.match(/^UID:.*$/m)[0])
  assert.notEqual(
    createCalendarEvent({ ...event, reminderId: 'other-reminder' }, now).match(/^UID:.*$/m)[0],
    unfolded.match(/^UID:.*$/m)[0],
  )
})

test('copies only the confirmed title and calendar date or local time', () => {
  const event = { title: '个人安排', date: '2026-12-08', time: '09:00', allDay: false }
  assert.equal(formatCalendarCopy(event, 'Asia/Shanghai'), '个人安排\n2026-12-08 09:00（Asia/Shanghai）')
  assert.equal(formatCalendarCopy({ ...event, allDay: true }, 'Asia/Shanghai'), '个人安排\n2026-12-08 全天')
})
