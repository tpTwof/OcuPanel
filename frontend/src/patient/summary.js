// 把服务端返回的摘要对象整理成可读文本。
// 患者可以保存、出示给医生；内容全部来自服务端已保存的记录，前端不补充判断。

import { SAFETY_FALLBACK } from './safetyFallback.js'

const LATERALITY_LABEL = {
  right: '右眼',
  left: '左眼',
  both: '双眼',
  unknown: '眼别未确认'
}

export function formatSummary(payload, { partial = false } = {}) {
  if (!payload) return ''
  const card = payload.card || {}
  const lines = [
    '患者自助就医摘要（AI 生成）',
    '',
    `生成时间：${payload.generated_at?.replace('T', ' ') || '—'}`,
    '',
    '【主诉】',
    payload.complaint || '（未填写文字描述）',
    '',
    '【发作时间与眼别】',
    `时间：${payload.onset || '未确认'}　眼别：${LATERALITY_LABEL[payload.laterality] || payload.laterality || '未确认'}`
  ]
  if (!partial || Object.hasOwn(payload, 'card')) lines.push(
    '',
    '【AI 建议】',
    `本次分级：${card.level_label || '—'}`,
    `最晚何时：${card.timeframe || '—'}`,
    `去向：${card.destination || '—'}`,
    '',
    '【现在可以做的事】',
    ...(card.self_actions?.length
      ? card.self_actions.map((item, index) => `${index + 1}. ${item}`)
      : ['（没有可自行操作的内容）']),
    '',
    '【什么情况需要升级】',
    ...(card.escalation?.length
      ? card.escalation.map((item) => `· ${item}`)
      : ['（暂无行动卡）']),
    '',
    '【依据】',
    ...(card.basis?.length ? card.basis.map((item) => `· ${item}`) : ['· 见平台记录'])
  )

  const reminders = payload.reminders || []
  if (reminders.length) {
    lines.push('', '【已记录的提醒】')
    reminders.forEach((item) => {
      const source = item.source_kind === 'original_order' ? '原医嘱' : '本人计划'
      const location = item.material_id ? `，资料 ${item.material_id} 第 ${item.material_line} 行` : ''
      lines.push(
        `· ${item.due_text}（来源：${source}${location}${item.source_text ? `，${item.source_text}` : ''}）`
      )
    })
  }

  const materials = payload.materials || []
  if (materials.length) {
    lines.push('', '【已保存的资料原文（逐行保留，未改写）】')
    materials.forEach((item) => lines.push(`资料 ${item.material_id}`, item.text))
  }

  if (payload.material_checks?.length) {
    const labels = { correct: '抄录正确', uncertain: '无法核对', corrected: '更正抄录' }
    lines.push('', '【患者对抄录的核对记录】')
    payload.material_checks.forEach((item) => lines.push(
      `· 资料 ${item.material_id} 第 ${item.line} 行 · ${labels[item.status]}` +
      (item.corrected_text ? ` · ${item.corrected_text}` : '')
    ))
  }

  if (payload.material_comparisons?.length) {
    lines.push('', '【当时核对的眼压读数】')
    for (const comparison of payload.material_comparisons) {
      lines.push(comparison.text)
      for (const item of comparison.excerpts) lines.push(`· 资料 ${item.material_id} 第 ${item.line} 行 · ${item.text}`)
    }
  }

  if (!partial || payload.disclosure) lines.push(
    '',
    '【说明】',
    payload.disclosure || SAFETY_FALLBACK.disclosure,
    ...(payload.limits || []).map((item) => `· ${item}`)
  )
  return lines.join('\n')
}
