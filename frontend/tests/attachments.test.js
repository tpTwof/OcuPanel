// 附件展示口径：图片/文件判断、类型角标，以及消息与附件的对应关系。

import assert from 'node:assert/strict'
import test from 'node:test'

import { attachmentKind, attachmentLabel, attachmentsOfMessage } from '../src/patient/attachments.js'

test('图片按扩展名判断，大小写都认，其余都算文件', () => {
  assert.equal(attachmentKind('photo.png'), 'image')
  assert.equal(attachmentKind('PHOTO.JPG'), 'image')
  assert.equal(attachmentKind('scan.jpeg'), 'image')
  assert.equal(attachmentKind('visit-note.pdf'), 'file')
  assert.equal(attachmentKind('notes.txt'), 'file')
  assert.equal(attachmentKind('no-extension'), 'file')
  assert.equal(attachmentKind(undefined), 'file')
})

test('类型角标取扩展名大写，没有扩展名时显示 FILE', () => {
  assert.equal(attachmentLabel('report.pdf'), 'PDF')
  assert.equal(attachmentLabel('doc.docx'), 'DOCX')
  assert.equal(attachmentLabel('notes.MD'), 'MD')
  assert.equal(attachmentLabel('README'), 'FILE')
})

test('消息只认自己带的附件 ID，找不到文件就跳过', () => {
  const files = [
    { attachment_id: 'a', file_name: 'photo.png' },
    { attachment_id: 'b', file_name: 'note.pdf' },
    { attachment_id: 'c', file_name: 'unused.txt' },
  ]
  const message = { meta: { attachment_ids: ['a', 'b', 'missing'] } }
  assert.deepEqual(attachmentsOfMessage(message, files), [files[0], files[1]])
  assert.deepEqual(attachmentsOfMessage({ meta: {} }, files), [])
  assert.deepEqual(attachmentsOfMessage({}, files), [])
})
