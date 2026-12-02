import { t } from '../../i18n.js'
// 儿童视力规划的中文标签、窗口文案、来源标注与日期格式化。
//
// 这里只有纯数据与纯函数：不 import React、不发请求，方便逐条核对文案，
// 也方便 `node --test` 直接导入。分级、日期与来源一律来自后端，
// 前端不推算、不补日期、不改写时限。

import { PROJECTS, REVIEW, SOURCES } from './examDetails.js'
import { formatCalendarDate, formatDateTime as formatLocalizedTime } from '../../patient/formatTime.js'
import { getLanguage } from '../../preferences.js'

/**
 * 规划说明版本。后端 `modules/eye_records/service.py` 的 `NOTICE_VERSION`，
 * 接口（`/availability`、`/rules`）没有返回它，只能在这里固定。
 * 后端升版后创建会被 422 拒绝并给出「规划说明已更新，请刷新页面并重新确认」，
 * 页面把这句话原样显示给家长，不做静默重试。
 */
export const PLAN_NOTICE_VERSION = 'child-vision-plan-v1'

/** 依据最多选几条检查记录（后端限制 1–5）。 */
export const MAX_BASIS_EXAMS = 5
/** 单条医嘱原文长度上限（后端限制 1–500 字）。 */
export const MAX_ADVICE_QUOTE = 500
/** 家长自定安排与跳过备注的长度上限。 */
export const MAX_NOTE = 200

export const PLAN_STATUS = {
  draft: '草稿 · 待逐项核对',
  active: '进行中',
  paused: '已暂停',
  completed: '已结束',
  revoked: '已撤回',
}

export const MILESTONE_STATUS = {
  pending: '待完成',
  done: '已完成',
  skipped: '未完成',
  superseded: '已被新安排替代',
}

export const VISIT_TYPES = {
  screening: '筛查（学校或社区）',
  eye_clinic: '眼科门诊',
  optometry: '视光门诊（按医嘱）',
}

/** 依据的三类来源，对应 `basis_kind`。 */
const BASIS_KINDS = {
  advice: '医嘱原文',
  rule: '平台规则',
  parent: '家长自定',
}

/** 展示数值时的来源标注：原件摘录 / 家长自填 / 平台规则。 */
const VALUE_SOURCES = {
  advice: '原件摘录',
  rule: '平台规则',
  parent: '家长自填',
}

export const REMINDER_STATES = {
  upcoming: '还没到时间',
  due: '这段时间可以去了',
  overdue: '已经逾期，仍然要去',
}

/** 标记未完成的原因，与后端 `SkipMilestone.reason` 一一对应。 */
export const SKIP_REASONS = [
  { value: 'already_checked', label: '其实已经查过了' },
  { value: 'no_time', label: '这段时间没空去' },
  { value: 'cost', label: '费用上先缓一缓' },
  { value: 'moved', label: '搬家、换城市或换了医院' },
  { value: 'other', label: '其它原因' },
]

const pad = (value) => String(value).padStart(2, '0')

/**
 * 后端 ISO 8601（UTC）→ 本地 `YYYY-MM-DD HH:mm`。不引日期库。
 * @param {string} value 后端时间字符串
 * @returns {string} 可读时间；无法解析时为「时间待核对」
 */
export function formatDateTime(value) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return t('时间待核对')
  if (getLanguage() === 'en') return formatLocalizedTime(date)
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} `
    + `${pad(date.getHours())}:${pad(date.getMinutes())}`
}

/** 本机今天的日期，`YYYY-MM-DD`，用于完成日期预填。 */
export function todayISO() {
  const now = new Date()
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
}

/**
 * 复查窗口的写法。两端都为空时只有「按接诊机构安排」，绝不补日期。
 * @param {string|null} start `due_start`
 * @param {string|null} end `due_end`
 * @returns {string} 窗口文案
 */
export function windowOf(start, end) {
  if (!start && !end) return t('按接诊机构安排')
  if (start && end && start === end) return formatCalendarDate(start)
  if (start && end) return t('{start} 至 {end}', { start: formatCalendarDate(start), end: formatCalendarDate(end) })
  if (start) return t('{start} 起（结束日期按接诊机构安排）', { start: formatCalendarDate(start) })
  return t('{end} 前', { end: formatCalendarDate(end) })
}

/**
 * 节点的窗口文案：有 `date_note` 且两端都为空时用它（「按接诊机构安排」等）。
 * @param {{due_start: string|null, due_end: string|null, date_note: string|null}} milestone 节点
 * @returns {string} 窗口文案
 */
export function windowText(milestone) {
  if (!milestone.due_start && !milestone.due_end && milestone.date_note) return t(milestone.date_note)
  return windowOf(milestone.due_start, milestone.due_end)
}

/**
 * 窗口的来源标注。依据是三选一，日期来源与依据同源；
 * 家长改过日期的节点，后端会把 `date_note` 写成「家长自定」「家长提前」
 * （规则节点还会把 `basis_kind` 直接改成 `parent`）。
 * @param {{basis_kind: string, date_note: string|null}} milestone 节点
 * @returns {string} 来源标注
 */
export function windowSource(milestone) {
  if (milestone.date_note && milestone.date_note.startsWith('家长')) return t(VALUE_SOURCES.parent)
  return t(VALUE_SOURCES[milestone.basis_kind] || '来源未注明')
}

/**
 * 依据的完整写法：`rule:<rule_id>@<version>` / `advice:<exam_id>` / `parent`。
 * @param {{basis_kind: string, basis_ref: string}} milestone 节点
 * @returns {string} 依据文案
 */
export function basisText(milestone) {
  const label = t(BASIS_KINDS[milestone.basis_kind] || '来源未注明')
  if (milestone.basis_kind === 'parent') return label
  return `${label}（${milestone.basis_ref}）`
}

/**
 * 取节点依据的那条医嘱原文。
 * @param {{basis?: {advice?: Array<object>}}} plan 计划详情
 * @param {{basis_kind: string, basis_ref: string}} milestone 节点
 * @returns {{exam_id: string, quote: string, written_on: string|null, source: string}|null} 医嘱，找不到为 null
 */
export function adviceOf(plan, milestone) {
  if (milestone.basis_kind !== 'advice') return null
  const examId = String(milestone.basis_ref).replace(/^advice:/, '')
  const list = plan?.basis?.advice || []
  return list.find((item) => item.exam_id === examId) || null
}

/**
 * 结算「携带资料」的一条：引用检查记录时按当前孩子的记录显示日期与项目。
 * 打印数据不含孩子的检查记录，此时只说「按原件核对」，不臆断记录是否还在。
 * @param {{kind: string, exam_id?: string, text?: string}} item 携带项
 * @param {Map<string, object>|null} recordsById 孩子的检查记录（id → 记录），打印件传 null
 * @returns {string} 文案
 */
export function bringText(item, recordsById) {
  if (item.kind === 'text') return item.text || t('家长补充的资料')
  if (!recordsById) return t('一份检查记录（按原件核对）')
  const exam = recordsById.get(item.exam_id)
  if (!exam) return t('一条已删除的检查记录（请对照原件）')
  return t('检查记录：{exam}', { exam: examSummary(exam) })
}

/**
 * 检查记录的一行摘要：日期 + 项目 + 结论状态。
 * @param {{exam_date: string|null, project: string, review: string}} exam 检查记录
 * @returns {string} 摘要
 */
export function examSummary(exam) {
  const project = t(PROJECTS[exam.project]?.label || '检查')
  const date = formatCalendarDate(exam.exam_date) || t('日期待核对')
  return `${date} · ${project} · ${t(REVIEW[exam.review] || '核对状态未注明')}`
}

/**
 * 眼别冲突的记录不能作为计划依据（后端会 422），界面直接禁用。
 * @param {{review: string}} exam 检查记录
 * @returns {boolean} 冲突返回 true
 */
export function isBlockedExam(exam) {
  return exam.review === 'laterality_conflict'
}

/** 检查记录的来源中文名。 */
export function sourceLabel(source) {
  return t(SOURCES[source] || '来源未注明')
}

/**
 * 列表里的「下一次复查」文案。
 * @param {{due_start: string|null, due_end: string|null}|null} nextDue 列表里的 next_due
 * @returns {string} 文案
 */
export function nextDueText(nextDue) {
  if (!nextDue) return t('没有待完成的节点')
  return t('下一次：{window}', { window: windowOf(nextDue.due_start, nextDue.due_end) })
}

/**
 * 逐项否认的结论：只有每一项都回答了「没有」，才允许出现「可以按计划观察」。
 * 任一未答或任一选了「有」，都只给「尽快到眼科门诊」。
 * @param {Array<{code: string}>} items 规则表给的观察项
 * @param {Record<string, 'none'|'has'>} answers 家长逐项的回答
 * @returns {{cleared: boolean, unanswered: number, reported: boolean}} 结论
 */
export function watchConclusion(items, answers) {
  const unanswered = items.filter((item) => !answers?.[item.code]).length
  const reported = items.some((item) => answers?.[item.code] === 'has')
  return { cleared: items.length > 0 && unanswered === 0 && !reported, unanswered, reported }
}

/**
 * 401 被动登出会清空服务端的检查记录，勾选项仍留在草稿里。
 * 用勾选时存下的快照补回可选项，家长才看得懂自己勾了哪几条；不改动草稿本身。
 * @param {Array<object>} records 服务端返回的检查记录
 * @param {string[]} picked 已勾选的 id
 * @param {Record<string, object>} snapshots 勾选时留下的记录快照
 * @returns {Array<object>} 供勾选清单展示的记录
 */
export function visibleRecords(records, picked, snapshots) {
  const current = records || []
  const restored = (picked || [])
    .filter((id) => snapshots?.[id] && !current.some((exam) => exam.id === id))
    .map((id) => snapshots[id])
  return restored.length ? [...current, ...restored] : current
}

/**
 * 计划头部的一句状态说明：这一份现在能不能改。
 * @param {string} status 计划状态
 * @returns {string} 说明
 */
export function planStatusHint(status) {
  if (status === 'draft') return t('草稿还没生效。逐项核对并确认后才会开始提醒。')
  if (status === 'active') return t('计划已生效。可以记录完成与未完成，也可以暂停或结束。')
  if (status === 'paused') return t('计划已暂停，暂停期间不出现在提醒列表里。')
  if (status === 'completed') return t('计划已结束。已完成的节点仍留在打印件里。')
  return t('计划已撤回。')
}

/**
 * 把依据记录与抄录原文组装成接口要的 `advice`：只收写了原文的那些。
 * @param {{picked: string[], quotes: Record<string, string>, sources: Record<string, string>,
 *   resolve: (id: string) => object|null}} basis 依据状态
 * @returns {Array<{exam_id: string, quote: string, source: string}>} advice
 */
export function buildAdvice({ picked, quotes, sources, resolve }) {
  return (picked || [])
    .filter((id) => (quotes?.[id] || '').trim())
    .map((id) => ({
      exam_id: id,
      quote: quotes[id].trim().slice(0, MAX_ADVICE_QUOTE),
      source: sources?.[id] || resolve(id)?.source || 'clinic',
    }))
}

