import { t } from '../../i18n.js'
import { useRef, useState } from 'react'
import { newMessageId } from '../../api.js'
import { CORRECTION, CYCLOPLEGIA, EYES, PROJECTS, REVIEW, SOURCES } from './examDetails.js'

const PATCH_FIELDS = [
  'source', 'source_name', 'exam_date', 'unit', 'method', 'correction', 'cycloplegia', 'source_text',
  'review', 'eyes',
]

/** 逐眼数值去掉未填的键：`null` 与缺键等价，避免把 null 键当成用户改动。 */
function normalizeEyes(eyes) {
  const out = {}
  for (const [eye, values] of Object.entries(eyes || {})) {
    const filled = Object.fromEntries(
      Object.entries(values || {}).filter(([, value]) => value !== null && value !== undefined && value !== ''),
    )
    if (Object.keys(filled).length) out[eye] = filled
  }
  return out
}

/** 深比较用的规范化：键按字典序，null 与缺键等价。 */
function canon(value) {
  if (value === null || value === undefined || value === '') return null
  if (typeof value !== 'object') return value
  if (Array.isArray(value)) return value.map(canon)
  return Object.fromEntries(Object.keys(value).sort().map((key) => [key, canon(value[key])]))
}

const sameValue = (a, b) => JSON.stringify(canon(a)) === JSON.stringify(canon(b))

/**
 * 只提交真正改动的键。
 *
 * 全部提交会让后端的「改了结构化字段而未提交 review 就回落 pending」判定失效
 * （因为 eyes 每次都出现），所以这里必须先与 `initial` 比对再过滤。
 */
export function diffPatch(draft, initial) {
  const patch = { expected_revision: initial.revision }
  for (const key of PATCH_FIELDS) {
    const next = key === 'eyes' ? normalizeEyes(draft.eyes) : draft[key]
    const previous = key === 'eyes' ? normalizeEyes(initial.eyes) : initial[key]
    if (!sameValue(next, previous)) patch[key] = next === undefined ? null : next
  }
  return patch
}

function options(labels) {
  return Object.entries(labels).map(([value, label]) => <option key={value} value={value}>{t(label)}</option>)
}

export default function ExamForm({ busy, onSave, onCancel, mode = 'create', initial = null }) {
  const editing = mode === 'patch' && initial
  const [project, setProject] = useState(initial?.project || 'acuity')
  const [review, setReview] = useState(initial?.review || 'pending')
  const attempt = useRef(null)
  const submit = (event) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const field = (key) => data.get(key)?.trim() || null
    const eyes = {}
    if (review !== 'laterality_conflict') {
      for (const eye of Object.keys(EYES)) {
        const values = {}
        for (const key of Object.keys(PROJECTS[project].fields)) {
          const value = field(`${eye}-${key}`)
          if (value) values[key] = value
        }
        if (Object.keys(values).length) eyes[eye] = values
      }
    }
    const draft = {
      project, review, eyes,
      source: field('source'), source_name: field('source_name'), exam_date: field('exam_date'),
      unit: field('unit'), method: field('method'), source_text: data.get('source_text'),
      correction: field('correction'), cycloplegia: field('cycloplegia'),
    }
    if (editing) {
      onSave(diffPatch(draft, initial))
      return
    }
    // 新增：同一份内容重试复用同一个 request_id（沿用既有幂等语义）。
    const snapshot = JSON.stringify(draft)
    if (attempt.current?.snapshot !== snapshot) attempt.current = { snapshot, id: newMessageId() }
    onSave({ ...draft, request_id: attempt.current.id })
  }

  return (
    <form className="tool-form" onSubmit={submit} autoComplete="off">
      <fieldset disabled={busy} className="tool-form-fields">
        <div className="tool-fields">
          <label>{editing ? t('检查项目（不可修改）') : t('检查项目')}
            <select value={project} disabled={editing} onChange={(event) => setProject(event.target.value)}>{options(
              Object.fromEntries(Object.entries(PROJECTS).map(([key, value]) => [key, value.label]))
            )}</select>
          </label>
          <label>{t('资料来源')}<select name="source" required defaultValue={initial?.source || ''}>
              <option value="">{t('请选择')}</option>{options(SOURCES)}
            </select>
          </label>
          <label>{t('学校或机构名称（选填）')}<input name="source_name" maxLength={100} defaultValue={initial?.source_name || ''} />
          </label>
          <label>{t('检查日期（待确认可留空）')}<input name="exam_date" type="date" defaultValue={initial?.exam_date || ''} />
          </label>
        </div>
        <label>{t('检查单原文摘录')}<textarea name="source_text" rows="4" required maxLength={4000}
            defaultValue={initial?.source_text || ''} />
        </label>
        <p className="tool-note">{t('请保留原文的眼别、正负号和测量条件。')}</p>
        <label>{t('原文核对状态')}<select value={review} onChange={(event) => setReview(event.target.value)}>{options(REVIEW)}</select>
        </label>
        {review !== 'laterality_conflict' ? (
          <div key={project} className="tool-form-fields">
            <div className="tool-fields">
              <label>{t(PROJECTS[project].unit)}
                <input name="unit" maxLength={100} defaultValue={initial?.unit || ''} />
              </label>
              <label>{t('原件载明的测量方法')}<input name="method" maxLength={100} defaultValue={initial?.method || ''} />
              </label>
              {project === 'acuity' ? (
                <label>{t('矫正状态')}<select name="correction" defaultValue={initial?.correction || ''}>
                    <option value="">{t('未注明')}</option>{options(CORRECTION)}
                  </select>
                </label>
              ) : null}
              {project === 'refraction' ? (
                <label>{t('散瞳情况')}<select name="cycloplegia" defaultValue={initial?.cycloplegia || ''}>
                    <option value="">{t('未注明')}</option>{options(CYCLOPLEGIA)}
                  </select>
                </label>
              ) : null}
            </div>
            <div className="tool-fields">
              {Object.entries(EYES).map(([eye, label]) => (
                <fieldset key={eye} className="tool-eye">
                  <legend>{t(label)}</legend>
                  {Object.entries(PROJECTS[project].fields).map(([key, fieldLabel]) => (
                    <label key={key}>{t(fieldLabel)}
                      <input name={`${eye}-${key}`} maxLength={100}
                        defaultValue={initial?.eyes?.[eye]?.[key] || ''} />
                    </label>
                  ))}
                </fieldset>
              ))}
            </div>
          </div>
        ) : <p className="tool-note">{t('此次将保存原文及眼别冲突标记。')}</p>}
        <div className="tool-actions">
          <button type="submit" className="button">
            {busy ? t('正在保存…') : (editing ? t('保存修改') : t('保存检查'))}
          </button>
          <button type="button" className="button tool-secondary" onClick={onCancel}>
            {editing ? t('取消修改') : t('取消录入')}
          </button>
        </div>
      </fieldset>
    </form>
  )
}
