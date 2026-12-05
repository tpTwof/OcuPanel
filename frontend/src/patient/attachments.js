// 附件的展示口径：判断图片还是文件、找出一条消息带了哪些附件。

import { FUNDUS_SUFFIXES, IMAGE_SUFFIXES, suffixOf } from '../uploads.js'

export function needsPreviewTranscode(fileName) {
  return ['.tif', '.tiff'].includes(suffixOf(fileName))
}

export function isFundusImage(fileName) {
  return FUNDUS_SUFFIXES.includes(suffixOf(fileName))
}

/** `image` 显示缩略图，`file` 显示文件名。 */
export function attachmentKind(fileName) {
  return IMAGE_SUFFIXES.has(suffixOf(fileName)) ? 'image' : 'file'
}

/** 文件类型角标：PDF、DOCX、TXT…；没有扩展名时返回 FILE。 */
export function attachmentLabel(fileName = '') {
  const suffix = suffixOf(fileName)
  return suffix ? suffix.slice(1).toUpperCase().slice(0, 4) : 'FILE'
}

/** 一条消息自己带上的附件；ID 找不到对应文件时跳过，不渲染空卡片。 */
export function attachmentsOfMessage(message, files = []) {
  const ids = message?.meta?.attachment_ids || []
  return ids
    .map((id) => files.find((item) => item.attachment_id === id))
    .filter(Boolean)
}
