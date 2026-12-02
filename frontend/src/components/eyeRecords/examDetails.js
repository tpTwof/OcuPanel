import { t } from '../../i18n.js'
import { formatDateTime as formatLocalizedTime } from '../../patient/formatTime.js'
import { getLanguage } from '../../preferences.js'
// 成长册的中文标签、时间格式化、时间线排序与演练态数据。
// 这里只放纯数据与纯函数：没有 React，没有请求，可被 `node --test` 直接导入。

import {
  CORRECTION, CYCLOPLEGIA, CYCLOPLEGIA_TITLE, EYES, REVIEW, SOURCES,
} from './eyeLabels.js'

// 标签只有一份（eyeLabels.js）；这里转出，保持既有引用路径不变。
export { CORRECTION, CYCLOPLEGIA, CYCLOPLEGIA_TITLE, EYES, REVIEW, SOURCES }

export const PROJECTS = {
  acuity: { label: '视力', unit: '视力记法', fields: { value: '视力' } },
  refraction: { label: '屈光', unit: '单位（球镜、柱镜及轴位）', fields: { sphere: '球镜', cylinder: '柱镜', axis: '轴位' } },
  axial_length: { label: '眼轴', unit: '长度单位', fields: { value: '长度' } },
}


const pad = (value) => String(value).padStart(2, '0')

/** epoch 秒 → `YYYY-MM-DD HH:mm`（本地时间，不引日期库）。 */
export function formatDateTime(seconds) {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds <= 0) return t('时间待核对')
  const date = new Date(seconds * 1000)
  if (getLanguage() === 'en') return formatLocalizedTime(date)
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} `
    + `${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export const DEMO_CHILDREN = [
  { id: 'demo-1', nickname: '小禾', consent_version: 'growth-book-1', consent_at: Date.UTC(2026, 2, 1) / 1000 },
  { id: 'demo-2', nickname: '小雨', consent_version: 'growth-book-1', consent_at: Date.UTC(2026, 2, 3) / 1000 },
]

// 虚构样例：数值原样保留，不做任何换算，也不补未载明的一侧。
export const DEMO_RECORDS = {
  'demo-1': [
    {
      id: 'demo-refraction', project: 'refraction', source: 'clinic', source_name: '示例眼科门诊',
      exam_date: '2026-04-18', created_at: Date.UTC(2026, 3, 18) / 1000, updated_at: Date.UTC(2026, 3, 18) / 1000,
      revision: 1, review: 'confirmed',
      source_text: '2026-04-18 散瞳验光\n右眼：球镜 -0.50 D，柱镜 -0.25 D，轴位 180°\n左眼：球镜 -0.25 D，柱镜 0.00 D，轴位未注明',
      unit: '球镜、柱镜 D，轴位 °', cycloplegia: 'yes',
      eyes: { right: { sphere: '-0.50', cylinder: '-0.25', axis: '180' }, left: { sphere: '-0.25', cylinder: '0.00' } },
    },
    {
      id: 'demo-acuity', project: 'acuity', source: 'school', source_name: '示例学校',
      exam_date: '2026-03-12', created_at: Date.UTC(2026, 2, 12) / 1000, updated_at: Date.UTC(2026, 2, 12) / 1000,
      revision: 1, review: 'confirmed',
      source_text: '2026-03-12 学校裸眼视力筛查（五分记录法）\n右眼 4.8，左眼 4.9',
      unit: '五分记录法', correction: 'uncorrected',
      eyes: { right: { value: '4.8' }, left: { value: '4.9' } },
    },
    {
      id: 'demo-acuity-decimal', project: 'acuity', source: 'clinic', source_name: '示例眼科门诊',
      exam_date: '2026-05-20', created_at: Date.UTC(2026, 4, 20) / 1000, updated_at: Date.UTC(2026, 4, 20) / 1000,
      revision: 1, review: 'pending',
      source_text: '2026-05-20 门诊视力（小数记录法，矫正）\n右眼 0.8-1.0，左眼 0.9',
      unit: '小数记录法', correction: 'corrected',
      eyes: { right: { value: '0.8-1.0' }, left: { value: '0.9' } },
    },
  ],
  'demo-2': [
    {
      id: 'demo-axial', project: 'axial_length', source: 'clinic', source_name: '示例眼科门诊',
      exam_date: '2026-05-06', created_at: Date.UTC(2026, 4, 6) / 1000, updated_at: Date.UTC(2026, 4, 6) / 1000,
      revision: 1, review: 'pending',
      source_text: '2026-05-06 眼轴测量\n右眼 23.10 mm',
      unit: 'mm', eyes: { right: { value: '23.10' } },
    },
  ],
}

/** 时间线排序：检查日期降序，空日期排最后，同日期按录入时刻与 ID 兜底。 */
export function sortExams(records) {
  return [...records].sort((a, b) =>
    (b.exam_date || '').localeCompare(a.exam_date || '') || b.created_at - a.created_at || b.id.localeCompare(a.id)
  )
}

const CONSENT_VERSION_LABEL = (child) =>
  t('同意版本 {v1}，{v2} 同意', { v1: child.consent_version || '未注明', v2: child.consent_at ? formatDateTime(child.consent_at) : '时间待核对' })

/** 总览行里的一句同意记录：可查证同意的是哪一版、何时同意。 */
export function consentLine(child) {
  return CONSENT_VERSION_LABEL(child)
}

/** 演练态总览：本地按现有记录现算，口径与后端 overview 一致（只计数与日期）。 */
export function buildDemoOverview(children, book) {
  return children.map((child) => {
    const records = book[child.id] || []
    const dated = records.filter((record) => record.exam_date)
    const newest = dated.length
      ? [...dated].sort((a, b) => b.exam_date.localeCompare(a.exam_date) || b.created_at - a.created_at)[0]
      : null
    return {
      id: child.id,
      nickname: child.nickname,
      record_count: records.length,
      latest_exam: newest ? { exam_date: newest.exam_date, project: newest.project, source: newest.source } : null,
      pending_count: records.filter((record) => record.review !== 'confirmed' || !record.exam_date).length,
      last_updated_at: records.length ? Math.max(...records.map((record) => record.updated_at || record.created_at)) : null,
      consent_version: child.consent_version,
      consent_at: child.consent_at,
    }
  })
}
