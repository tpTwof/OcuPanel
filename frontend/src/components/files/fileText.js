// 文件与附件的本地判断（纯函数）：状态文案、逐行拆分、确认进度与可带走文字。
// 这里不解析文件、不填检查值、不给任何诊断结论。

import { MAX_FILE_BYTES, MAX_FILE_MIB } from '../../uploads.js'

const STATUS_LABEL = {
  processing: '正在抽取',
  needs_confirmation: '待逐项核对',
  ready: '已核对完成',
  failed: '识别失败',
}

const ISSUE_LABEL = {
  low_quality: '识别质量较低，请逐行核对',
  no_text: '尚未识别，请等待或重试',
  extraction_failed: '抽取失败，原文已保留，可重试',
}

export function statusLabel(status) {
  return STATUS_LABEL[status] || '状态待确认'
}

export function issueText(code) {
  return ISSUE_LABEL[code] || ''
}

/** 原文按换行编号；占位识别器的一行空文本也要占一行。 */
export function splitLines(text) {
  return String(text == null ? '' : text)
    .split('\n')
    .map((line, index) => ({ line: index + 1, text: line }))
}

/** 需要逐行核对的行：原文里有内容的行。空行没有可核对的文字，不该拦住提交。 */
export function confirmLines(pages) {
  return (pages || []).flatMap((page) => splitLines(page?.original_text)
    .filter((entry) => entry.text.trim())
    .map((entry) => ({ page: page.page, line: entry.line, text: entry.text })))
}

/** 是否真的拿到了识别文字。占位实现返回空行，不能伪装成已识别。 */
export function hasRecognition(pages) {
  return (pages || []).some((page) => Boolean(page?.recognized_text?.trim()))
}

export function confirmProgress(pages, confirmations) {
  const total = confirmLines(pages).length
  const done = (confirmations || []).length
  return { total, done, pending: Math.max(0, total - done), complete: total > 0 && done >= total }
}

/** 只把患者确认过的文字整理成可复制内容，不写检查值、诊断或分级。 */
export function confirmationText(lines) {
  return (lines || [])
    .map((item) => `第 ${item.page} 页 第 ${item.line} 行：${item.confirmed_text}`)
    .join('\n')
}

/** 客户端硬性校验：单个文件大小上限与类型；页数由后端按魔数校验。 */
export function fileError(file) {
  if (!file) return '请先选择文件。'
  if (file.size > MAX_FILE_BYTES) return `文件超过 ${MAX_FILE_MIB} MiB，请压缩后重试。`
  const name = String(file.name || '').toLowerCase()
  const okType = /\.(pdf|jpe?g|png)$/.test(name)
    && ['application/pdf', 'image/jpeg', 'image/png', ''].includes(file.type || '')
  if (!okType) return '仅支持 PDF、JPEG 或 PNG 文件。'
  return ''
}
