// 附件展示口径：图片/文件判断、类型角标，以及消息与附件的对应关系。

import assert from 'node:assert/strict'
import test from 'node:test'

import {
  attachmentKind, attachmentLabel, attachmentsOfMessage, isFundusImage, needsPreviewTranscode
} from '../src/patient/attachments.js'
import { CHAT_ACCEPT, chatFilesError } from '../src/uploads.js'

test('图片按扩展名判断，大小写都认，其余都算文件', () => {
  assert.equal(attachmentKind('photo.png'), 'image')
  assert.equal(attachmentKind('PHOTO.JPG'), 'image')
  assert.equal(attachmentKind('scan.jpeg'), 'image')
  assert.equal(attachmentKind('scan.TIFF'), 'image')
  assert.equal(attachmentKind('image.webp'), 'image')
  assert.equal(attachmentKind('visit-note.pdf'), 'file')
  assert.equal(attachmentKind('notes.txt'), 'file')
  assert.equal(attachmentKind('no-extension'), 'file')
  assert.equal(attachmentKind(undefined), 'file')
})

test('聊天格式、剪贴板文件预检和技能图片限制各自使用对应范围', () => {
  assert.equal(CHAT_ACCEPT.split(',').length, 20)
  for (const name of ['检查表.XLSX', 'clipboard.png', '扫描.TIFF', '导出.HTML']) {
    assert.equal(chatFilesError([{ name, size: 30 }]), '')
  }
  assert.match(chatFilesError([{ name: 'empty.pdf', size: 0 }]), /empty\.pdf/)
  assert.match(chatFilesError([{ name: 'archive.zip', size: 30 }]), /archive\.zip/)
  assert.equal(needsPreviewTranscode('扫描.TIFF'), true)
  assert.equal(needsPreviewTranscode('普通.png'), false)
  assert.equal(isFundusImage('彩照.JPEG'), true)
  assert.equal(isFundusImage('检查单.tif'), false)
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
