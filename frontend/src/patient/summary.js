// 把服务端返回的摘要对象整理成可读文本。
// 摘要就是那条建议的全文；前端不补充判断，也不改写任何一句。

import { t } from '../i18n.js'
import { formatDateTime } from './formatTime.js'

export function formatSummary(payload) {
  if (!payload) return ''
  const lines = [
    payload.title ? t('就医摘要：{title}', { title: payload.title }) : t('就医摘要（AI 生成）'),
    '',
    t('生成时间：{date}', { date: formatDateTime(payload.generated_at) || '—' }),
    '',
    t('【AI 建议】'),
    payload.advice_text || t('暂无记录')
  ]
  lines.push(
    '',
    t('【说明】'),
    t(payload.disclosure || '由 AI 生成，仅供健康信息与就医准备。'),
    ...(payload.degraded ? [t('部分资料暂未获取。')] : []),
    ...(payload.limits || []).map((item) => `· ${t(item)}`)
  )
  return lines.join('\n')
}
