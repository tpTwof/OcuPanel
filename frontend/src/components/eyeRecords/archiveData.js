export const PROJECTS = {
  eye_pressure: '眼压', acuity: '视力', refraction: '屈光', axial_length: '眼轴', other: '其他项目',
}
export const EYES = { right: '右眼', left: '左眼' }
export const METRICS = { value: '读数', sphere: '球镜', cylinder: '柱镜', axis: '轴位' }
export const SOURCES = { school: '学校筛查', clinic: '门诊', other: '其他来源' }
export const ENTRY_MODES = { manual: '个人抄录', paste: '粘贴原文', legacy: '录入方式未注明' }
export const REVIEWS = { confirmed: '已核对', pending: '待核对', laterality_conflict: '眼别冲突，待核对' }
export const CORRECTIONS = { uncorrected: '未矫正', corrected: '已矫正' }
export const CYCLOPLEGIA = { yes: '已散瞳', no: '未散瞳' }
export const REASONS = {
  project_mismatch: '检查项目不同', project_unsupported: '其他项目只保存原文',
  date_pending: '检查日期待核对', same_date: '两条记录是同一天', laterality_conflict: '眼别有冲突',
  review_pending: '原文和数值尚未核对', method_missing: '测量方法未注明', method_mismatch: '测量方法不同',
  time_missing: '测量时间未注明', time_mismatch: '测量时间不同', condition_missing: '矫正或散瞳情况未注明',
  condition_mismatch: '矫正或散瞳情况不同', measurements_missing: '两条记录均无逐眼读数',
  measurement_missing: '至少一条记录缺少该读数', source_line_missing: '至少一条读数缺少原文行',
  unit_missing: '单位或计量方式未注明', unit_mismatch: '单位或计量方式不同',
  unit_unsupported: '眼压单位超出支持范围', value_unparsable: '原值无法读取为单个数字',
}

const ABSENT = new Set(['', '未注明', '未填', '未载明', '未记录', '不详', '—', '-', '/', '／'])
export const sourceLines = (text) => text.split(/\r\n|\n|\r/)
const browserNewlines = (text) => text.replace(/\r\n|\r/g, '\n')
export const hasValue = (text) => !ABSENT.has((text ?? '').trim())
export const keyOf = ({ eye, metric }) => `${eye}:${metric}`
export const selectedProject = (data) => data.project_label || PROJECTS[data.project]
export const sourceName = (source) => source.name || SOURCES[source.type]
export const displayed = (text) => hasValue(text) ? text : '未注明'

const timeFormat = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })
export const localTime = (timestamp) => timeFormat.format(new Date(timestamp))

// textarea 的选择区按 LF 计数，保存的原文可以包含 CRLF。
export function replaceSourceRange(raw, start, end, replacement) {
  let rawStart = 0
  let rawEnd = 0
  for (let offset = 0; offset < end; offset += 1) {
    rawEnd += raw[rawEnd] === '\r' && raw[rawEnd + 1] === '\n' ? 2 : 1
    if (offset + 1 === start) rawStart = rawEnd
  }
  return raw.slice(0, rawStart) + replacement + raw.slice(rawEnd)
}

export function editSourceText(raw, edited) {
  const displayed = browserNewlines(raw)
  let start = 0
  while (start < displayed.length && displayed[start] === edited[start]) start += 1
  let tail = 0
  while (tail < Math.min(displayed.length, edited.length) - start && displayed.at(-1 - tail) === edited.at(-1 - tail)) tail += 1
  return replaceSourceRange(raw, start, displayed.length - tail, edited.slice(start, edited.length - tail))
}

export function measurementSlots(project) {
  if (project === 'other') return []
  const metrics = project === 'refraction' ? ['sphere', 'cylinder', 'axis'] : ['value']
  return Object.keys(EYES).flatMap((eye) => metrics.map((metric) => ({ eye, metric })))
}

export function initialDraft(record) {
  if (!record) {
    return {
      project: 'eye_pressure', project_label: '', exam_date: '', exam_time: '',
      source: { type: 'clinic', name: '', entry_mode: 'manual', text: '' }, review: 'pending',
      method: '', unit_note: '', correction: '', cycloplegia: '', values: {},
    }
  }
  const { source, measurements, ...data } = record.data
  return {
    ...data,
    source: { ...source, entry_mode: source.entry_mode === 'legacy' ? 'paste' : source.entry_mode },
    review: source.entry_mode === 'legacy' && data.review === 'confirmed' && measurements.length ? 'pending' : data.review,
    values: Object.fromEntries(measurements.map((item) => [keyOf(item), item])),
  }
}

const textOrNull = (value) => value?.trim() || null

export function payloadFor(draft) {
  const { values, ...data } = draft
  const measurements = data.review === 'laterality_conflict' ? [] : measurementSlots(data.project)
    .map((key) => values[keyOf(key)])
    .filter((value) => value?.raw_value.trim())
    .map((value) => ({ ...value, unit: textOrNull(value.unit), source_line: value.source_line || null }))
  return {
    ...data,
    project_label: data.project === 'other' ? textOrNull(data.project_label) : null,
    exam_date: data.exam_date || null, exam_time: data.exam_date && data.exam_time ? data.exam_time : null,
    source: { ...data.source, name: textOrNull(data.source.name) },
    method: textOrNull(data.method), unit_note: textOrNull(data.unit_note),
    correction: data.project === 'acuity' ? data.correction || null : null,
    cycloplegia: data.project === 'refraction' ? data.cycloplegia || null : null,
    measurements,
  }
}

export function transcription(draft) {
  const data = payloadFor(draft)
  const lines = [`个人抄录 · ${selectedProject(data) || '检查记录'}`]
  if (data.exam_date) lines.push(`检查日期 ${data.exam_date}${data.exam_time ? ` ${data.exam_time}` : ''}`)
  lines.push(`来源 ${sourceName(data.source)}`)
  if (data.method) lines.push(`测量方法 ${data.method}`)
  if (data.unit_note) lines.push(`计量说明 ${data.unit_note}`)
  if (data.correction) lines.push(`矫正状态 ${CORRECTIONS[data.correction]}`)
  if (data.cycloplegia) lines.push(`散瞳情况 ${CYCLOPLEGIA[data.cycloplegia]}`)
  const values = { ...draft.values }
  for (const item of data.measurements) {
    lines.push(`${EYES[item.eye]} ${METRICS[item.metric]} ${item.raw_value}${item.unit ? ` ${item.unit}` : ''}`)
    values[keyOf(item)] = { ...item, source_line: lines.length }
  }
  return { text: lines.join('\n'), values }
}

export function checkDraft(data) {
  if (data.project === 'other' && !data.project_label) return '请填写原件项目名称。'
  if (!data.source.text.trim()) return '请先填写原文，或从表单生成个人抄录供核对。'
  if (data.source.text.length > 4000) return '原文最多保留 4000 个字符。'
  const lines = sourceLines(data.source.text)
  for (const value of data.measurements) {
    if (value.source_line && !lines[value.source_line - 1]?.trim()) return '数值引用的原文行不存在或为空。'
    if (data.review === 'confirmed' && !value.source_line) return '请为每个已核对的数值选择原文行。'
  }
  return ''
}

function match(first, second, field) {
  if (!hasValue(first) || !hasValue(second)) return `${field}_missing`
  return first.trim().toLowerCase() === second.trim().toLowerCase() ? null : `${field}_mismatch`
}

export function sampleComparison(records) {
  const [a, b] = records.map((record) => record.data)
  const same = a.project === b.project
  const project = a.project
  const reasons = []
  if (!same) reasons.push('project_mismatch')
  if ([a, b].some((item) => item.project === 'other')) reasons.push('project_unsupported')
  if (!a.exam_date || !b.exam_date) reasons.push('date_pending')
  else if (a.exam_date === b.exam_date) reasons.push('same_date')
  if ([a, b].some((item) => item.review === 'laterality_conflict')) reasons.push('laterality_conflict')
  if ([a, b].some((item) => item.review === 'pending')) reasons.push('review_pending')
  if (same && project !== 'other') {
    const checks = []
    if (['eye_pressure', 'axial_length'].includes(project) || hasValue(a.method) || hasValue(b.method)) {
      checks.push(match(a.method, b.method, 'method'))
    }
    if (project === 'eye_pressure') checks.push(match(a.exam_time, b.exam_time, 'time'))
    if (project === 'acuity') checks.push(match(a.correction, b.correction, 'condition'))
    if (project === 'refraction') checks.push(match(a.cycloplegia, b.cycloplegia, 'condition'))
    reasons.push(...checks.filter(Boolean))
    if (!a.measurements.length && !b.measurements.length) reasons.push('measurements_missing')
  }
  const pairs = []
  if (!reasons.length) {
    for (const slot of measurementSlots(project)) {
      const [first, second] = [a, b].map((item) => item.measurements.find((value) => keyOf(value) === keyOf(slot)))
      if (!first && !second) continue
      const pairReasons = []
      if (!hasValue(first?.raw_value) || !hasValue(second?.raw_value)) pairReasons.push('measurement_missing')
      else {
        if (!first.source_line || !second.source_line) pairReasons.push('source_line_missing')
        const unit = match(first.unit, second.unit, 'unit')
        if (unit) pairReasons.push(unit)
        if (project === 'eye_pressure' && [first, second].some(({ unit }) => hasValue(unit) && !['mmhg', 'kpa'].includes(unit.trim().toLowerCase()))) {
          pairReasons.push('unit_unsupported')
        }
        if ([first, second].some(({ raw_value }) => !/^[+-]?[0-9]+(?:\.[0-9]+)?$/.test(raw_value.trim()))) {
          pairReasons.push('value_unparsable')
        }
      }
      pairs.push({ ...slot, comparable: !pairReasons.length, reasons: pairReasons })
    }
  }
  return { records, reasons, pairs }
}

export const SAMPLE_MEMBER = { id: 'sample', nickname: '贺女士（虚构样例）' }

function sampleExam(id, date, value) {
  const timestamp = `${date}T02:00:00Z`
  const data = {
    project: 'eye_pressure', project_label: null, exam_date: date, exam_time: '09:15',
    source: { type: 'clinic', name: '示例眼科门诊', entry_mode: 'paste', text: `${date} 09:15 Goldmann\n\n左眼眼压 ${value} mmHg` },
    review: 'confirmed', method: 'Goldmann', unit_note: null, correction: null, cycloplegia: null,
    measurements: [{ eye: 'left', metric: 'value', raw_value: value, unit: 'mmHg', source_line: 3 }],
  }
  return { id, revision: 1, created_at: timestamp, updated_at: timestamp, data }
}

function newestFirst(a, b) {
  return (b.data.exam_date || '').localeCompare(a.data.exam_date || '') || b.created_at.localeCompare(a.created_at) || b.id.localeCompare(a.id)
}

export function makeSampleTransport() {
  const initial = [sampleExam('sample-new', '2026-11-24', '17'), sampleExam('sample-old', '2026-11-10', '16')]
  const stored = new Map(initial.map((record) => [record.id, { record, history: [] }]))
  function detail(id) {
    const value = stored.get(id)
    if (!value) throw Object.assign(new Error('档案或记录不存在'), { status: 404 })
    return value
  }
  return {
    async timeline(status) {
      const items = [...stored.values()].map(({ record }) => record).sort(newestFirst)
        .filter(({ data }) => Boolean(data.exam_date) === (status === 'dated'))
        .map(({ data, id, revision, created_at }) => ({
          id, revision, created_at, exam_date: data.exam_date, project: data.project, project_label: data.project_label,
          review: data.review, source_type: data.source.type, source_name: data.source.name,
        }))
      return { items, next_cursor: null }
    },
    async detail(id) { return detail(id) },
    async save(id, { request_id, data }) {
      const now = new Date().toISOString()
      const current = id ? detail(id) : null
      const previous = current?.record
      if (previous && JSON.stringify(previous.data) === JSON.stringify(data)) return { record: previous }
      const record = { id: id || request_id, data, revision: (previous?.revision ?? 0) + 1, created_at: previous?.created_at ?? now, updated_at: now }
      const history = previous ? [{ revision: previous.revision, updated_at: previous.updated_at, data: previous.data }, ...current.history] : []
      stored.set(record.id, { record, history })
      return { record }
    },
    async remove(id) { stored.delete(id) },
    async compare(ids) { return sampleComparison(ids.map((id) => detail(id).record)) },
    async print(ids) { return { member: SAMPLE_MEMBER, records: ids.map((id) => detail(id).record).sort(newestFirst) } },
  }
}
