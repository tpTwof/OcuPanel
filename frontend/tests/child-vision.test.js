// 儿童视力规划的纯函数：窗口文案、来源标注、逐项否认的结论。
// 这些函数决定页面会不会凭空补日期、会不会提前给出「可以按计划观察」，
// 所以单独立回归，不用起浏览器。

import assert from 'node:assert/strict'
import test from 'node:test'

import {
  PLAN_STATUS, SKIP_REASONS, basisText, nextDueText, visibleRecords, watchConclusion, windowOf,
  windowSource, windowText,
} from '../src/components/eyeRecords/planText.js'

const WATCH = [
  { code: 'squint_or_tilt', text: '看远处时眯眼、歪头或凑得很近' },
  { code: 'rub_eyes_often', text: '频繁揉眼、眨眼或说眼睛累' },
]

test('未核定的节点只说「按接诊机构安排」，不补日期', () => {
  const undated = { due_start: null, due_end: null, date_note: '按接诊机构安排', basis_kind: 'rule' }
  assert.equal(windowOf(null, null), '按接诊机构安排')
  assert.equal(windowText(undated), '按接诊机构安排')
  assert.equal(windowSource(undated), '平台规则')
  // 没有 date_note 也不能编一个日期出来
  assert.equal(windowText({ due_start: null, due_end: null, date_note: null }), '按接诊机构安排')
})

test('窗口按起止两个日期写，单边缺失时不假装完整', () => {
  assert.equal(windowOf('2027-02-20', '2027-02-20'), '2027-02-20')
  assert.equal(windowOf('2027-02-20', '2027-03-20'), '2027-02-20 至 2027-03-20')
  assert.equal(windowOf('2027-02-20', null), '2027-02-20 起（结束日期按接诊机构安排）')
  assert.match(windowOf(null, '2027-03-20'), /^2027-03-20 前$/)
})

test('来源标注跟着依据走，家长改过日期的标成家长自填', () => {
  assert.equal(windowSource({ basis_kind: 'advice', date_note: null }), '原件摘录')
  assert.equal(windowSource({ basis_kind: 'rule', date_note: null }), '平台规则')
  assert.equal(windowSource({ basis_kind: 'parent', date_note: '家长自定' }), '家长自填')
  // 医嘱节点被家长改早：basis_kind 仍是 advice，但日期来自家长
  assert.equal(windowSource({ basis_kind: 'advice', date_note: '家长提前' }), '家长自填')
})

test('依据写成三种可回溯的形态', () => {
  assert.equal(basisText({ basis_kind: 'rule', basis_ref: 'rule:school_age_annual@2026-11-29' }),
    '平台规则（rule:school_age_annual@2026-11-29）')
  assert.equal(basisText({ basis_kind: 'advice', basis_ref: 'advice:abcdef' }), '医嘱原文（advice:abcdef）')
  assert.equal(basisText({ basis_kind: 'parent', basis_ref: 'parent' }), '家长自定')
})

test('逐项否认：每一项都选「没有」才给观察结论', () => {
  assert.deepEqual(watchConclusion(WATCH, { squint_or_tilt: 'none', rub_eyes_often: 'none' }),
    { cleared: true, unanswered: 0, reported: false })
  // 选了一项「有」
  assert.equal(watchConclusion(WATCH, { squint_or_tilt: 'none', rub_eyes_often: 'has' }).cleared, false)
  // 有一项没答
  assert.deepEqual(watchConclusion(WATCH, { squint_or_tilt: 'none' }),
    { cleared: false, unanswered: 1, reported: false })
  // 一项都没答
  assert.equal(watchConclusion(WATCH, {}).unanswered, 2)
  // 没有观察项时也不给结论
  assert.equal(watchConclusion([], {}).cleared, false)
  // 空对象、undefined 不能抛
  assert.equal(watchConclusion(WATCH, undefined).cleared, false)
})

test('被动登出后用勾选时的快照补回可选项，不丢草稿', () => {
  const saved = { id: 'exam-a', summary: '左眼检查单' }
  // 服务端记录被清空，但勾选还在：快照补回，勾选框不会变成「还没有可用记录」
  assert.deepEqual(visibleRecords([], ['exam-a'], { 'exam-a': saved }), [saved])
  // 服务端记录仍在时不重复添加
  assert.deepEqual(visibleRecords([saved], ['exam-a'], { 'exam-a': saved }), [saved])
  // 没勾选项时不凭空造记录
  assert.deepEqual(visibleRecords([], [], { 'exam-a': saved }), [])
  // 空值与未命中快照都不能抛
  assert.deepEqual(visibleRecords(undefined, ['x'], {}), [])
})

test('列表里的下一次复查同样不给无据日期', () => {
  assert.equal(nextDueText(null), '没有待完成的节点')
  assert.equal(nextDueText({ due_start: null, due_end: null }), '下一次：按接诊机构安排')
  assert.equal(nextDueText({ due_start: '2027-02-20', due_end: '2027-02-20' }), '下一次：2027-02-20')
})

test('状态与原因的中文都是描述，不是结论', () => {
  for (const label of [...Object.values(PLAN_STATUS), ...SKIP_REASONS.map((item) => item.label)]) {
    assert.doesNotMatch(label, /控制住|没问题|治愈|恢复正常/)
  }
  assert.deepEqual(SKIP_REASONS.map((item) => item.value),
    ['already_checked', 'no_time', 'cost', 'moved', 'other'])
})
