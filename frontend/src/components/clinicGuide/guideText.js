import { t } from '../../i18n.js'
import { formatCalendarDate } from '../../patient/formatTime.js'

// 门诊宣教的中文标签与本地表单整理（纯函数）。标签只描述状态与统计口径，
// 不出现「已预约」「已接诊」，不出现患者身份字段。

const GUIDE_STATUS = {
  draft: '草稿（尚未发布）',
  published: '已发布',
  paused: '暂无可用版本',
  ended: '服务已结束',
}

const VERSION_STATE = {
  active: '当前生效',
  withdrawn: '已撤回',
  expired: '已过期',
  draft: '草稿',
}

const RESULT_LABEL = {
  view: '查看',
  print: '打印',
  official_link_open: '打开官方链接',
}

export function guideStatusLabel(status) {
  return t(GUIDE_STATUS[status] || '状态待确认')
}

export function versionStateLabel(state) {
  return t(VERSION_STATE[state] || '历史版本')
}

export function resultLabel(result) {
  return t(RESULT_LABEL[result] || '其他')
}

/** 带时区的 ISO 串只做展示截断，不换算、不改写后端数据。 */
export function formatMoment(value) {
  if (!value) return '—'
  const match = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/.exec(String(value))
  return match ? `${formatCalendarDate(match[1])} ${match[2]}` : String(value)
}

/** 适用院区输入按换行或中英文逗号拆分，最多 5 项（与契约一致）。 */
export function parseScope(text) {
  return String(text || '')
    .split(/[\n,，]/)
    .map((item) => item.trim())
    .filter(Boolean)
    .slice(0, 5)
}

export function scopeText(items) {
  return (items || []).join('\n')
}

/** 创建门店指南前必须填写的公开字段。 */
export function draftReady(draft) {
  return Boolean(
    draft?.store_name?.trim()
      && (draft?.campus_scope || []).length
      && draft?.contact_label?.trim()
      && draft?.contact_phone?.trim(),
  )
}

/** 草稿条目：key / 问题 / 短答 / 依据都要填写，发布才不会被后端拒绝。 */
export function itemReady(item) {
  return Boolean(
    item?.key?.trim() && item?.question?.trim()
      && item?.answer?.trim() && item?.source_label?.trim(),
  )
}
