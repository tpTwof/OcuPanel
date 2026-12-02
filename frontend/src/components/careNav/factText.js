import { t } from '../../i18n.js'

// 就医导航的展示口径（纯函数）：过期字段不显示值、不显示「已核实」；
// 非 verified 的外跳一律不提供。页面和单测共用这一份判断。

const STATE_LABELS = {
  verified: '已核实',
  pending_review: '待院区确认',
  expired: '已过期',
  withdrawn: '已撤下',
}

export function stateLabel(state) {
  return t(STATE_LABELS[state] || '待院区确认')
}

/** 只有 verified 的值可以展示；其余状态一律空串。 */
export function factValue(field) {
  if (!field || field.verification_state !== 'verified') return ''
  return field.value || ''
}

/** 待复核 / 过期 / 撤下时展示的说明，不夹带具体事实值。 */
export function factNotice(field) {
  if (!field) return ''
  switch (field.verification_state) {
    case 'expired':
      return field.pending_text || t('该资料已过有效期，暂不展示。')
    case 'pending_review':
      return field.pending_text || t('待院区确认，暂不展示。')
    case 'withdrawn':
      return t('已由维护人撤下，暂不展示。')
    default:
      return ''
  }
}

/** 出处、核实时间、有效期固定随每条事实展示。 */
export function verificationDetail(field) {
  if (!field) return ''
  const parts = []
  if (field.source_label) parts.push(t('出处：{v1}', { v1: field.source_label }))
  if (field.verified_at) parts.push(t('核实：{v1}', { v1: field.verified_at }))
  parts.push(field.valid_until ? t('有效期至：{v1}', { v1: field.valid_until }) : t('有效期：长期'))
  return parts.join(' · ')
}

/** 只有核实有效且是 http(s) 公开地址的官方入口才允许跳转。 */
export function canOpenLink(link) {
  return Boolean(
    link && link.verification_state === 'verified' && /^https?:\/\//i.test(link.url || ''),
  )
}

/** 跳转前的确认文案：必须同时含目标机构与网址。 */
export function linkPrompt(link) {
  if (!link) return ''
  return t('即将打开 {v1} 的页面：{v2}。预约是否成功仍以该官方渠道为准。', { v1: link.target_org || t('目标机构'), v2: link.url || '' })
}
