import test from 'node:test'
import assert from 'node:assert/strict'

import { ARCHIVE_PATH, loginHref, safeNextPath } from '../src/routes.js'
import {
  checkDraft, editSourceText, initialDraft, makeSampleTransport, payloadFor, replaceSourceRange, sampleComparison, sourceLines, transcription,
} from '../src/components/eyeRecords/archiveData.js'

test('眼健康档案是独立回跳页面', () => {
  assert.equal(safeNextPath(ARCHIVE_PATH), ARCHIVE_PATH)
  assert.equal(loginHref(ARCHIVE_PATH), '/login?next=/eye-health-archive')
})

test('个人抄录给每个数值绑定实际原文行，粘贴的空白行计入行号', () => {
  const draft = initialDraft()
  draft.values['left:value'] = { eye: 'left', metric: 'value', raw_value: ' 16.0 ', unit: 'mmHg' }
  draft.exam_date = '2026-11-10'
  draft.exam_time = '09:15'
  const { text, values } = transcription(draft)
  draft.source.text = text
  draft.values = values
  draft.review = 'confirmed'
  const payload = payloadFor(draft)
  assert.equal(checkDraft(payload), '')
  assert.equal(payload.measurements[0].raw_value, ' 16.0 ')
  assert.match(sourceLines(text)[values['left:value'].source_line - 1], /左眼.*16.0/)
  assert.deepEqual(sourceLines('甲\r\n\n乙\r丙'), ['甲', '', '乙', '丙'])
  assert.equal(replaceSourceRange('甲\r\n乙', 2, 3, '丙\r\n丁'), '甲\r\n丙\r\n丁')
  assert.equal(editSourceText('甲\r\n乙\r\n丙', '甲\n丁\n丙'), '甲\r\n丁\r\n丙')
  assert.ok(checkDraft({ ...payload, source: { ...payload.source, text: '第一行\n\n第三行' } }))
  assert.deepEqual(payloadFor({ ...draft, review: 'laterality_conflict' }).measurements, [])
})

test('虚构记录只在当前演练中，支持对照、历史和删除', async () => {
  const workspace = makeSampleTransport()
  const { items } = await workspace.timeline('dated')
  const ids = items.map(({ id }) => id)
  const comparison = await workspace.compare(ids)
  assert.equal(comparison.pairs[0].comparable, true)
  assert.equal(comparison.records[0].data.measurements[0].source_line, 3)
  const earlier = comparison.records[1]
  const different = { ...earlier, data: { ...earlier.data, method: '回弹式', exam_time: '09:16' } }
  assert.deepEqual(sampleComparison([comparison.records[0], different]).reasons, ['method_mismatch', 'time_mismatch'])
  await workspace.save(earlier.id, { request_id: 'made-up', data: different.data })
  assert.equal((await workspace.detail(earlier.id)).history[0].data.method, 'Goldmann')
  await workspace.remove(earlier.id)
  await assert.rejects(workspace.print(ids), { status: 404 })
  assert.equal((await makeSampleTransport().timeline('dated')).items.length, 2)
})
