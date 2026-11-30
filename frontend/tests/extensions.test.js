// 三个拓展业务的展示口径回归：过期值撤下、发布/草稿分离文案、占位 OCR 不伪装。

import assert from 'node:assert/strict'
import test from 'node:test'

import { canOpenLink, factNotice, factValue, linkPrompt, stateLabel, verificationDetail } from '../src/components/careNav/factText.js'
import { draftReady, formatMoment, guideStatusLabel, itemReady, parseScope, resultLabel, versionStateLabel } from '../src/components/clinicGuide/guideText.js'
import { confirmProgress, confirmationText, fileError, hasRecognition, issueText, splitLines, statusLabel } from '../src/components/files/fileText.js'

test('就医导航：过期字段不显示值、不显示「已核实」', () => {
  const expired = {
    key: 'clinic_floor', label: '眼科门诊位置', value: '3 层', verification_state: 'expired',
    source_label: '医院官微公告', verified_at: '2026-09-01', valid_until: '2026-11-01',
    pending_text: '楼层信息待院区确认，请以医院总机核实',
  }
  assert.equal(factValue(expired), '')
  assert.equal(stateLabel(expired.verification_state), '已过期')
  assert.match(factNotice(expired), /待院区确认/)
  // 出处与核实时间仍在，但不能把旧值当事实展示
  assert.match(verificationDetail(expired), /有效期至：2026-11-01/)
  assert.doesNotMatch(verificationDetail(expired), /已核实/)

  const pending = { ...expired, verification_state: 'pending_review', valid_until: null, value: '待定' }
  assert.equal(factValue(pending), '')
  assert.equal(stateLabel(pending.verification_state), '待院区确认')
  assert.match(verificationDetail(pending), /有效期：长期/)

  const verified = { ...expired, verification_state: 'verified', value: '4 层', valid_until: null }
  assert.equal(factValue(verified), '4 层')
  assert.equal(factNotice(verified), '')
})

test('就医导航：只有核实有效且为公开 http(s) 的入口才跳转', () => {
  const base = { target_org: '杭州市第一人民医院官网', url: 'https://www.example.cn/booking', label: '官方预约入口' }
  assert.equal(canOpenLink({ ...base, verification_state: 'verified' }), true)
  assert.equal(canOpenLink({ ...base, verification_state: 'expired' }), false)
  assert.equal(canOpenLink({ ...base, verification_state: 'pending_review' }), false)
  assert.equal(canOpenLink({ ...base, verification_state: 'verified', url: 'javascript:alert(1)' }), false)
  const prompt = linkPrompt({ ...base, verification_state: 'verified' })
  assert.match(prompt, /杭州市第一人民医院官网/)
  assert.match(prompt, /https:\/\/www\.example\.cn\/booking/)
})

test('门诊宣教：状态与统计标签只描述公开事实', () => {
  assert.equal(guideStatusLabel('paused'), '暂无可用版本')
  assert.equal(guideStatusLabel('published'), '已发布')
  assert.equal(versionStateLabel('withdrawn'), '已撤回')
  assert.equal(resultLabel('view'), '查看')
  assert.equal(resultLabel('print'), '打印')
  assert.equal(resultLabel('official_link_open'), '打开官方链接')
  for (const text of ['已发布', '暂无可用版本', '查看', '打印', '打开官方链接']) {
    assert.doesNotMatch(text, /已预约|已接诊|评分/)
  }
})

test('门诊宣教：院区拆分、必填校验与发布时间格式化', () => {
  assert.deepEqual(parseScope('院区 A\n院区 B，院区 C'), ['院区 A', '院区 B', '院区 C'])
  assert.equal(parseScope(['1', '2', '3', '4', '5', '6'].join('\n')).length, 5)
  assert.equal(draftReady({ store_name: '店', campus_scope: ['院区'], contact_label: '前台', contact_phone: '0571' }), true)
  assert.equal(draftReady({ store_name: '店', campus_scope: [], contact_label: '前台', contact_phone: '0571' }), false)
  assert.equal(itemReady({ key: 'route', question: '怎么走', answer: '3 层', source_label: '前台确认' }), true)
  assert.equal(itemReady({ key: 'route', question: '怎么走', answer: '', source_label: '前台确认' }), false)
  assert.equal(formatMoment('2026-11-28T10:20:00+08:00'), '2026-11-28 10:20')
  assert.equal(formatMoment(null), '—')
})

test('文件附件：占位识别不算已识别，空行也占一行', () => {
  assert.equal(splitLines('').length, 1)
  assert.deepEqual(splitLines('复查记录\n携带原检查单'), [
    { line: 1, text: '复查记录' }, { line: 2, text: '携带原检查单' },
  ])
  assert.equal(hasRecognition([{ recognized_text: null }]), false)
  assert.equal(hasRecognition([{ recognized_text: '   ' }]), false)
  assert.equal(hasRecognition([{ recognized_text: '复查记录' }]), true)
  assert.equal(issueText('no_text'), '尚未识别，请等待或重试')
  assert.equal(statusLabel('needs_confirmation'), '待逐项核对')
})

test('文件附件：逐项确认未完成时不能进入问询', () => {
  const pages = [{ page: 1, original_text: '第一行\n第二行', recognized_text: null }]
  const one = ['1:1']
  const state = confirmProgress(pages, one)
  assert.equal(state.total, 2)
  assert.equal(state.done, 1)
  assert.equal(state.pending, 1)
  assert.equal(state.complete, false)
  assert.equal(confirmProgress(pages, ['1:1', '1:2']).complete, true)
  assert.equal(confirmProgress([], []).complete, false)
  const text = confirmationText([
    { page: 1, line: 2, confirmed_text: '携带原检查单' },
  ])
  assert.equal(text, '第 1 页 第 2 行：携带原检查单')
  assert.doesNotMatch(text, /诊断|分级|眼压/)
})

test('文件附件：客户端硬性限制与不支持类型', () => {
  assert.equal(fileError(null), '请先选择文件。')
  assert.match(fileError({ name: 'a.pdf', size: 11 * 1024 * 1024, type: 'application/pdf' }), /10 MiB/)
  assert.match(fileError({ name: 'a.gif', size: 100, type: 'image/gif' }), /PDF、JPEG 或 PNG/)
  assert.equal(fileError({ name: 'a.png', size: 100, type: 'image/png' }), '')
})
