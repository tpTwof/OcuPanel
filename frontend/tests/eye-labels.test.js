// 眼健康档案与成长册共用同一套中文标签：同一个后端枚举不能在两页显示不同字样。
// 这里锁住三件事：标签同源、枚举全覆盖、占位串与规划依据组装只有一份口径。

import assert from 'node:assert/strict'
import test from 'node:test'

import {
  CORRECTIONS, CYCLOPLEGIA, EYES, REVIEWS, SOURCES, hasValue,
} from '../src/components/eyeRecords/archiveData.js'
import * as examDetails from '../src/components/eyeRecords/examDetails.js'
import {
  CORRECTION, CYCLOPLEGIA as LABEL_CYCLOPLEGIA, CYCLOPLEGIA_TITLE, REVIEW, PLACEHOLDERS,
} from '../src/components/eyeRecords/eyeLabels.js'
import { buildAdvice } from '../src/components/eyeRecords/planText.js'
import { recorded } from '../src/components/eyeRecords/trend.js'

test('标签只有一份：档案与成长册引用同一对象', () => {
  assert.equal(REVIEWS, REVIEW)
  assert.equal(CORRECTIONS, CORRECTION)
  assert.equal(CYCLOPLEGIA, LABEL_CYCLOPLEGIA)
  assert.equal(SOURCES, examDetails.SOURCES)
  assert.equal(EYES, examDetails.EYES)
  assert.equal(examDetails.CYCLOPLEGIA_TITLE, CYCLOPLEGIA_TITLE)
})

test('每个后端枚举值都有中文标签，且不出现空串', () => {
  assert.deepEqual(Object.keys(REVIEW), ['confirmed', 'pending', 'laterality_conflict'])
  assert.deepEqual(Object.keys(CORRECTION), ['uncorrected', 'corrected'])
  assert.deepEqual(Object.keys(LABEL_CYCLOPLEGIA), ['yes', 'no'])
  assert.deepEqual(Object.keys(SOURCES), ['school', 'clinic', 'other'])
  assert.deepEqual(Object.keys(EYES), ['right', 'left'])
  for (const labels of [REVIEW, CORRECTION, LABEL_CYCLOPLEGIA, CYCLOPLEGIA_TITLE, SOURCES, EYES]) {
    for (const value of Object.values(labels)) assert.ok(value.trim().length > 0)
  }
  // 字段值本身是完整说法，页面不要再拼「矫正」「散瞳」这类前缀。
  assert.equal(CORRECTION.uncorrected, '裸眼')
  assert.equal(LABEL_CYCLOPLEGIA.yes, '已散瞳')
  assert.equal(CYCLOPLEGIA_TITLE.yes, '散瞳')
})

test('「没写」的占位串两页共用同一份白名单', () => {
  const expected = ['未注明', '未填', '未载明', '未记录', '不详', '—', '-', '/', '／']
  assert.deepEqual([...PLACEHOLDERS], expected)
  for (const raw of expected) {
    assert.equal(hasValue(raw), false, `档案应把 ${raw} 当作没写`)
    assert.equal(recorded(raw), false, `走势应把 ${raw} 当作没写`)
  }
  assert.equal(hasValue('0.8'), true)
  assert.equal(recorded('0.8'), true)
  assert.equal(hasValue(''), false)
})

test('依据记录的 advice 只收写了原文的条目', () => {
  const records = new Map([
    ['a', { id: 'a', source: 'school' }],
    ['b', { id: 'b', source: 'clinic' }],
  ])
  const resolve = (id) => records.get(id) || null
  const advice = buildAdvice({
    picked: ['a', 'b', 'c'],
    quotes: { a: ' 半年后复查 ', b: '   ', c: '三个月后复查' },
    sources: { a: 'clinic' },
    resolve,
  })
  assert.deepEqual(advice, [
    { exam_id: 'a', quote: '半年后复查', source: 'clinic' },
    { exam_id: 'c', quote: '三个月后复查', source: 'clinic' },
  ])
})
