// 把服务端返回的摘要对象整理成可读文本。
// 摘要就是那条建议的全文；前端不补充判断，也不改写任何一句。

export function formatSummary(payload) {
  if (!payload) return ''
  const lines = [
    payload.title ? `就医摘要：${payload.title}` : '就医摘要（AI 生成）',
    '',
    `生成时间：${payload.generated_at?.replace('T', ' ') || '—'}`,
    '',
    '【AI 建议】',
    payload.advice_text || '暂无记录'
  ]
  lines.push(
    '',
    '【说明】',
    payload.disclosure || '由 AI 生成，仅供健康信息与就医准备。',
    ...(payload.limits || []).map((item) => `· ${item}`)
  )
  return lines.join('\n')
}
