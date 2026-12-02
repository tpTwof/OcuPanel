// 走势与缺项的纯函数层。全部无副作用：不读 Date.now()、不读 window、不 import React，
// 因此可被 `node --test` 直接导入断言。数据只来自同一次 GET /children/{id} 的 records。
//
// 三条硬约束写在这里：
// 1. 不做单位换算、不补零、不取中位数、不猜测：解析失败就是不画。
// 2. 任一测量条件不同即独立分组，组间不连线、不共享横轴。
// 3. 输出文本不含判定性词汇（「走势」只说原始数值）。

import { t } from '../../i18n.js'
import { formatCalendarDate } from '../../patient/formatTime.js'
import { CORRECTION, CYCLOPLEGIA_TITLE, EYES, PROJECTS } from './examDetails.js'
import { PLACEHOLDERS } from './eyeLabels.js'

export const EYE_ORDER = ['right', 'left']
export const PROJECT_ORDER = { acuity: 0, refraction: 1, axial_length: 2 }

/** 未计入走势清单的两种原因。 */
export const REASONS = {
  date_pending: '日期待核对',
  unparsable: '数值无法解析为单个数值',
}

/** 缺项原因码顺序（与后端 §10.1 一致）。 */
export const MISSING_CODE_ORDER = [
  'date_pending', 'unit_missing', 'method_missing', 'eye_missing', 'review_pending', 'laterality_conflict',
]

/** 缺项原因码 → 中文。后端只给码，中文由前端维护。 */
export const MISSING_REASONS = {
  date_pending: '检查日期未填，日期待核对',
  unit_missing: '单位未注明',
  method_missing: '测量方法未注明',
  eye_missing: '有一侧眼的数值未载明',
  review_pending: '核对状态为待核对',
  laterality_conflict: '眼别冲突，需按检查单原文核对',
}

const NUMERIC = /^[+-]?\d+(?:\.\d+)?$/

// 家长手打的占位串按「未载明」处理：既不画点也不进「未计入走势」清单
// （接口文档 §14.4 表）。清单在 eyeLabels.js，与档案页共用一份。

export function blank(value) {
  return value === null || value === undefined || String(value).trim() === ''
}

/** 有家长写的原始字符串（排除空白与固定占位串）。 */
export function recorded(raw) {
  return !blank(raw) && !PLACEHOLDERS.has(String(raw).trim())
}

/** 有限数字或 null。只 trim 空白，不剥单位、不做全角转半角、不接受区间与比较符。 */
export function parseNumeric(raw) {
  if (typeof raw !== 'string') return null
  const trimmed = raw.trim()
  if (!NUMERIC.test(trimmed)) return null
  const value = Number(trimmed)
  return Number.isFinite(value) ? value : null
}

/** 该项目的「应有字段」：屈光三个，其余项目一个。 */
export function requiredFields(project) {
  return project === 'refraction' ? ['sphere', 'cylinder', 'axis'] : ['value']
}

/**
 * 该侧是否有数据（`eyes` 里有没有这个键、有没有至少一个非空字段）。
 *
 * 注意判定看的是「键是否存在 + 字段是否有值」，不是「字段是否为 null」：
 * 后端会把未填的字段序列化成 null 键，按 null 判定会把整侧误判成已载明。
 */
export function sideFilled(record, eye) {
  const values = record?.eyes?.[eye]
  if (!values) return false
  return requiredFields(record.project).some((field) => !blank(values[field]))
}

export function groupKey(record) {
  const unit = record.unit || ''
  if (record.project === 'refraction') return [record.project, unit, record.cycloplegia || ''].join('|')
  if (record.project === 'acuity') return [record.project, unit, record.correction || ''].join('|')
  return [record.project, unit].join('|')
}

export function groupTitle(record) {
  const project = t(PROJECTS[record.project]?.label) || record.project
  const parts = [project, record.unit || t('单位未注明')]
  if (record.project === 'acuity') parts.push(t(CORRECTION[record.correction] || '矫正状态未注明'))
  if (record.project === 'refraction') parts.push(t(CYCLOPLEGIA_TITLE[record.cycloplegia] || '散瞳情况未注明'))
  return parts.join(' · ')
}

/** 屈光默认画球镜，柱镜可切换；其余项目只有单值。 */
export function defaultMetric(project) {
  return project === 'refraction' ? 'sphere' : 'value'
}

function compareByDateAsc(a, b) {
  return (a.exam_date || '9999-12-31').localeCompare(b.exam_date || '9999-12-31')
    || a.created_at - b.created_at
    || a.id.localeCompare(b.id)
}

function rawText(record, metric) {
  return EYE_ORDER
    .map((eye) => record.eyes?.[eye]?.[metric])
    .filter((raw) => !blank(raw))
    .join(' / ')
}

/**
 * 按指标把一组记录拆成「可画点」「未计入」「未载明」三部分。
 *
 * 单位是记录：一条记录只要有一侧可解析就计入本组（只画可解析的那侧，也不进清单）；
 * 两侧都不可解析时才进清单；两侧都没有值（或只有固定占位串）是「未载明」，
 * 既不画也不进「未计入」清单，由界面单列一行对账。
 *
 * 恒等式（对同一组、同一指标）：
 *   图上记录数(slots) + 未载明记录数(silent) + 未计入走势条数(excluded.length) = 该组记录数(recordCount)
 * 面上再按项目汇总一次：
 *   各组图上记录数 + 各组未载明记录数 + 各组未计入走势条数 = 该项目记录总数(totalRecords)
 * QA 可直接照这两条断言。
 */
export function metricView(group, metric = group.metric) {
  const points = []
  const excluded = []
  const values = []
  let slots = 0
  let silent = 0
  for (const record of group.records) {
    if (!record.exam_date) {
      excluded.push({
        record_id: record.id, exam_date: null, raw: rawText(record, metric), reason: 'date_pending',
      })
      continue
    }
    const usable = []
    const unparsable = []
    for (const eye of EYE_ORDER) {
      const raw = record.eyes?.[eye]?.[metric]
      const value = parseNumeric(raw)
      if (value === null) {
        if (recorded(raw)) unparsable.push(raw)
        continue
      }
      usable.push({ eye, raw, value })
    }
    if (!usable.length) {
      if (unparsable.length) {
        excluded.push({
          record_id: record.id, exam_date: record.exam_date, raw: unparsable.join(' / '), reason: 'unparsable',
        })
      } else {
        // 该项根本没有抄到数值（含「未注明」这类占位串），不算读不懂，只做对账。
        silent += 1
      }
      continue
    }
    const index = slots
    slots += 1
    for (const item of usable) {
      points.push({
        index,
        exam_date: record.exam_date,
        created_at: record.created_at,
        eye: item.eye,
        raw: item.raw,
        value: item.value,
        record_id: record.id,
      })
      values.push(item.value)
    }
  }
  return { points, excluded, values, slots, silent }
}

/**
 * 该孩子全部记录 → 分组。
 *
 * `groups[0]` 是默认展开的组（最近使用的），分组已按检查日期、录入时刻、
 * 项目顺序与条件字典序排好。`recordCount` 是归入该组的记录条数，
 * 并满足 `slots + notRecorded + excluded.length === recordCount`
 * （图上记录数 + 未载明记录数 + 未计入走势条数 = 该组记录数），
 * 所以 `Σ recordCount === totalRecords` 始终成立。
 *
 * 反解出界面那行对账文案的取值：
 *   `notRecorded = recordCount − plottedRecords − excluded.length`
 * 也就是「另有 N 条记录该项未载明」里的 N。它**不含**日期为空或数值读不懂的记录
 * （那些已经列在「未计入走势」里），因此一行文案只解释一类情况，不会重复计入。
 */
export function buildGroups(records, project = '') {
  const list = (records || []).filter((record) => !project || record.project === project)
  const buckets = new Map()
  for (const record of list) {
    const key = groupKey(record)
    const bucket = buckets.get(key)
    if (bucket) bucket.push(record)
    else buckets.set(key, [record])
  }
  const groups = []
  for (const items of buckets.values()) {
    const ordered = [...items].sort(compareByDateAsc)
    const metric = defaultMetric(ordered[0].project)
    const base = {
      key: groupKey(ordered[0]),
      title: groupTitle(ordered[0]),
      project: ordered[0].project,
      metric,
      records: ordered,
    }
    const view = metricView(base, metric)
    const dated = ordered.filter((record) => record.exam_date)
    groups.push({
      ...base,
      points: view.points,
      excluded: view.excluded,
      values: view.values,
      slots: view.slots,
      recordCount: ordered.length,
      plottedRecords: view.slots,
      notRecorded: view.silent,
      lastDate: dated.length ? dated[dated.length - 1].exam_date : null,
      lastCreatedAt: dated.length ? Math.max(...dated.map((record) => record.created_at)) : 0,
    })
  }
  groups.sort((a, b) =>
    (b.lastDate || '').localeCompare(a.lastDate || '')
    || b.lastCreatedAt - a.lastCreatedAt
    || (PROJECT_ORDER[a.project] ?? 9) - (PROJECT_ORDER[b.project] ?? 9)
    || a.title.localeCompare(b.title)
  )
  return { groups, totalRecords: list.length }
}

/** SVG 坐标系常量：与界面一致，测试可直接引用。 */
export const CHART = { width: 320, height: 180, pad: { top: 16, right: 12, bottom: 28, left: 36 } }

/** 纵轴范围：单个值时按 5% 撑开，再上下各留 10% 余量。 */
export function scaleOf(values) {
  if (!values.length) return { min: 0, max: 1 }
  let rawMin = Math.min(...values)
  let rawMax = Math.max(...values)
  if (rawMax === rawMin) {
    const delta = Math.abs(rawMax) * 0.05 || 0.5
    rawMin -= delta
    rawMax += delta
  }
  const span = rawMax - rawMin
  return { min: rawMin - span * 0.1, max: rawMax + span * 0.1 }
}

export function tickLabel(value) {
  return String(Number(value.toFixed(3)))
}

/** 纵轴 3 条刻度线的文本（min、中点、max）。 */
export function axisTicks(values) {
  const { min, max } = scaleOf(values)
  const mid = (min + max) / 2
  return [tickLabel(max), tickLabel(mid), tickLabel(min)]
}

export function pointLabel(point) {
  return `${t(EYES[point.eye]) || point.eye} ${formatCalendarDate(point.exam_date) || t('日期待核对')} ${point.raw}`
}

/** 该组会渲染出的全部文本，供禁止判定词的用例断言。 */
export function chartText(group, metric = group.metric) {
  const view = metricView(group, metric)
  const parts = [
    group.title,
    '右眼（实心）',
    '左眼（空心）',
    '走势只在屏幕上查看，打印件为逐条原文',
  ]
  if (!view.points.length) parts.push('这个项目还没有可用于走势的记录')
  for (const point of view.points) parts.push(pointLabel(point))
  if (view.silent) parts.push(`另有 ${view.silent} 条记录该项未载明`)
  parts.push(...axisTicks(view.values))
  for (const item of view.excluded) {
    parts.push(`${item.raw || '未载明'} ${REASONS[item.reason]}`)
  }
  return parts.join(' ')
}

// ---------------------------------------------------------------------------
// 缺项判定：与后端 §10.2 同口径，只用于虚构样例演练的本地摘要
// ---------------------------------------------------------------------------
function sideMissing(record, eye) {
  const values = record.eyes?.[eye]
  if (!values) return true
  return requiredFields(record.project).some((field) => blank(values[field]))
}

/** 从记录本身推导缺项原因码：只读记录，不补写、不推测。 */
export function derivedMissing(record) {
  const codes = []
  if (!record.exam_date) codes.push('date_pending')
  if (blank(record.unit)) codes.push('unit_missing')
  if (blank(record.method)) codes.push('method_missing')
  if (record.review !== 'laterality_conflict' && EYE_ORDER.some((eye) => sideMissing(record, eye))) {
    codes.push('eye_missing')
  }
  if (record.review === 'pending') codes.push('review_pending')
  if (record.review === 'laterality_conflict') codes.push('laterality_conflict')
  return codes
}

/** 扁平缺项列表，顺序：记录顺序 + 码序（与后端 missing[] 一致）。 */
export function missingList(records) {
  const order = new Map(MISSING_CODE_ORDER.map((code, index) => [code, index]))
  const items = []
  for (const record of records) {
    const codes = derivedMissing(record).sort((a, b) => order.get(a) - order.get(b))
    for (const code of codes) items.push({ exam_id: record.id, code })
  }
  return items
}

/**
 * 虚构样例演练用的摘要拼装：结构与 `POST /summary` 的响应完全一致，
 * 只在本地按同一套缺项口径现算，**不发请求**。仅演练使用。
 */
export function demoSummary(child, records, question, generatedAt) {
  const ordered = [...records].sort((a, b) =>
    (a.exam_date || '9999-12-31').localeCompare(b.exam_date || '9999-12-31')
    || a.created_at - b.created_at
    || a.id.localeCompare(b.id)
  )
  return {
    child: {
      id: child.id,
      nickname: child.nickname,
      consent_version: child.consent_version ?? null,
      consent_at: child.consent_at ?? null,
    },
    generated_at: generatedAt,
    records: ordered,
    missing: missingList(ordered),
    question: typeof question === 'string' && question.trim() ? question : null,
  }
}
