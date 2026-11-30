// 对话页底部保存提示的口径：三种文案、谁带「查看」，以及 3 秒自动消失。

import assert from 'node:assert/strict'
import test from 'node:test'

import { SAVED_NOTICE_MS, saveNotice } from '../src/patient/chatNotice.js'

test('摘要生成中先显示进度，不挂查看入口', () => {
  assert.deepEqual(saveNotice({ pending: true }), { text: '正在生成摘要…', section: null })
  // 生成中的提示优先于上一次的成功提示，避免两个状态叠在一起。
  assert.deepEqual(saveNotice({ pending: true, section: 'summaries' }), { text: '正在生成摘要…', section: null })
})

test('保存成功的提示带查看入口，摘要和提醒分开说', () => {
  assert.deepEqual(saveNotice({ section: 'summaries' }), { text: '摘要已保存', section: 'summaries' })
  assert.deepEqual(saveNotice({ section: 'reminders' }), { text: '提醒已保存', section: 'reminders' })
})

test('没有保存状态就不出提示', () => {
  assert.equal(saveNotice(), null)
  assert.equal(saveNotice({ section: 'unknown' }), null)
})

test('提示 3 秒后自动消失，别一直挡在输入区上方', () => {
  assert.equal(SAVED_NOTICE_MS, 3000)
})
