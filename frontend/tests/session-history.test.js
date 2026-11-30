import assert from 'node:assert/strict'
import test from 'node:test'

import { groupSessionHistory } from '../src/patient/sessionHistory.js'

test('groups by local day through day 30, then by descending month, with pinned sessions first', () => {
  const sessions = [
    { session_id: 'pinned', updated_at: '2026-06-18T09:30:00', pinned_at: '2026-11-30T09:30:00' },
    { session_id: 'older', updated_at: '2026-09-15T09:30:00' },
    { session_id: 'today', updated_at: '2026-11-30T00:00:00', created_at: '2026-08-01T09:30:00' },
    { session_id: 'yesterday', updated_at: '2026-11-29T23:59:00' },
    { session_id: 'two-days', updated_at: '2026-11-28T09:30:00' },
    { session_id: 'seven-days', updated_at: '2026-11-23T09:30:00' },
    { session_id: 'eight-days', updated_at: '2026-11-22T09:30:00' },
    { session_id: 'thirty-days', updated_at: '2026-10-31T09:30:00' },
    { session_id: 'older-recent', updated_at: '', created_at: '2026-10-30T09:30:00' },
    { session_id: 'no-date', updated_at: 'invalid' },
  ]

  const groups = groupSessionHistory(sessions, new Date(2026, 10, 30, 10))
  assert.deepEqual(groups.map((group) => [group.label, group.sessions.map((session) => session.session_id)]), [
    ['置顶', ['pinned']],
    ['今天', ['today']],
    ['昨天', ['yesterday']],
    ['7 天内', ['two-days', 'seven-days']],
    ['30 天内', ['eight-days', 'thirty-days']],
    ['2026-10', ['older-recent']],
    ['2026-09', ['older']],
    ['日期未知', ['no-date']],
  ])
})

test('the seventh local day stays in the same group across the fall clock change', (t) => {
  const originalTimeZone = process.env.TZ
  t.after(() => {
    if (originalTimeZone === undefined) delete process.env.TZ
    else process.env.TZ = originalTimeZone
  })
  process.env.TZ = 'America/Los_Angeles'

  const session = { updated_at: '2026-11-01T07:00:00Z' }
  assert.deepEqual(groupSessionHistory([session], new Date('2026-11-08T08:00:00Z')), [
    { label: '7 天内', sessions: [session] },
  ])
})
