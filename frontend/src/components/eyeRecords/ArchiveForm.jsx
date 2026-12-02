import { t } from '../../i18n.js'
import { useMemo, useRef, useState } from 'react'

import { newMessageId } from '../../api.js'
import {
  CORRECTIONS, CYCLOPLEGIA, ENTRY_MODES, EYES, METRICS, PROJECTS, REVIEWS, SOURCES,
  checkDraft, editSourceText, initialDraft, keyOf, measurementSlots, payloadFor, replaceSourceRange, sourceLines, transcription,
} from './archiveData.js'
import { ArchiveRecordView } from './ArchiveViews.jsx'

function options(labels) {
  return Object.entries(labels).map(([key, label]) => <option key={key} value={key}>{t(label)}</option>)
}

function pending(review) {
  return review === 'laterality_conflict' ? review : 'pending'
}

function clearLineReferences(values) {
  return Object.fromEntries(Object.entries(values).map(([key, value]) => [key, { ...value, source_line: null }]))
}

function MeasurementFields({ draft, lines, onChange }) {
  const slots = measurementSlots(draft.project)
  return Object.entries(EYES).map(([eye, label]) => (
    <fieldset key={eye} className="archive-eye-fields">
      <legend>{t(label)}</legend>
      {slots.filter((slot) => slot.eye === eye).map((slot) => {
        const key = keyOf(slot)
        const value = draft.values[key]
        const metric = t(METRICS[slot.metric])
        return (
          <div className="archive-measurement-fields" key={key}>
            <label>{t('{metric}原值', { metric })}<input value={value?.raw_value ?? ''} maxLength={100}
                onChange={(event) => onChange(slot, { raw_value: event.target.value, source_line: null })} />
            </label>
            <label>{t('{metric}的单位或记法', { metric })}<input value={value?.unit ?? ''} maxLength={100} placeholder={t('未注明')}
                onChange={(event) => onChange(slot, { unit: event.target.value })} />
            </label>
            <label className="archive-line-field">{t('{metric}对应原文行', { metric })}<select value={value?.source_line ?? ''} disabled={!value?.raw_value?.trim()}
                onChange={(event) => onChange(slot, { source_line: Number(event.target.value) || null })}>
                <option value="">{t('未关联')}</option>
                {lines.map((line, index) => line.trim()
                  ? <option key={index} value={index + 1}>{t('第{line}行', { line: index + 1 })} · {line.trim().slice(0, 60)}</option>
                  : null)}
              </select>
            </label>
          </div>
        )
      })}
    </fieldset>
  ))
}

export default function ArchiveForm({ record, busy, onSave, onCancel, onReadLatest }) {
  const [draft, setDraft] = useState(() => initialDraft(record))
  const [expectedRevision, setExpectedRevision] = useState(record?.revision)
  const [latest, setLatest] = useState(null)
  const [error, setError] = useState('')
  const retry = useRef(null)
  const lines = useMemo(() => sourceLines(draft.source.text), [draft.source.text])

  function field(name, value) {
    setDraft((current) => ({
      ...current, [name]: value, review: pending(current.review),
      ...(name === 'exam_date' && value !== current.exam_date ? { exam_time: '' } : {}),
    }))
  }

  function source(name, value) {
    setDraft((current) => ({
      ...current, source: { ...current.source, [name]: value }, review: pending(current.review),
      values: name === 'text' ? clearLineReferences(current.values) : current.values,
    }))
  }

  function changeProject(nextProject) {
    setDraft((current) => ({
      ...current, project: nextProject, project_label: '', correction: '', cycloplegia: '', values: {},
      review: 'pending',
    }))
  }

  function changeValue(slot, changes) {
    const key = keyOf(slot)
    setDraft((current) => ({
      ...current, review: pending(current.review),
      values: { ...current.values, [key]: { ...slot, raw_value: '', ...current.values[key], ...changes } },
    }))
  }

  function fillTranscription() {
    setDraft((current) => {
      const { text, values } = transcription(current)
      return { ...current, source: { ...current.source, text }, values, review: pending(current.review) }
    })
  }

  function pasteOriginal(event) {
    const textarea = event.currentTarget
    const text = event.clipboardData.getData('text/plain')
    if (!text) return
    event.preventDefault()
    const start = textarea.selectionStart
    const merged = replaceSourceRange(draft.source.text, start, textarea.selectionEnd, text)
    if (merged.length > 4000) {
      setError(t('原文最多保留 4000 个字符。请缩小粘贴范围。'))
      return
    }
    setError('')
    source('text', merged)
    const caret = start + text.replace(/\r\n/g, '\n').length
    requestAnimationFrame(() => {
      if (document.activeElement === textarea) textarea.setSelectionRange(caret, caret)
    })
  }

  async function submit(event) {
    event.preventDefault()
    const data = payloadFor(draft)
    const message = checkDraft(data)
    if (message) {
      setError(message)
      return
    }
    setError('')
    const form = { data, ...(record ? { expected_revision: expectedRevision } : {}) }
    const signature = JSON.stringify(form)
    if (retry.current?.signature !== signature) retry.current = { signature, request_id: newMessageId() }
    try {
      await onSave(record?.id, { ...form, request_id: retry.current.request_id })
    } catch (failure) {
      setError(failure.message)
      // 这个接口只有一种 409：记录已被别处更新（版本号对不上）。
      // 按状态码判断，不再依赖后端中文文案。
      if (record && failure.status === 409) {
        try {
          const detail = await onReadLatest(record.id)
          if (detail) setLatest(detail.record)
        } catch (readFailure) {
          setError(readFailure.message)
        }
      }
    }
  }

  return (
    <form className="tool-form archive-form" onSubmit={submit}>
      <fieldset className="tool-form-fields" disabled={busy}>
        <div className="tool-fields">
          <label>{t('检查项目')}<select value={draft.project} disabled={Boolean(record)} onChange={(event) => changeProject(event.target.value)}>
              {options(PROJECTS)}
            </select>
          </label>
          {draft.project === 'other' ? (
            <label>{t('原件项目名称')}<input value={draft.project_label ?? ''} required maxLength={100} onChange={(event) => field('project_label', event.target.value)} />
            </label>
          ) : null}
          <label>{t('检查日期（可留空）')}<input type="date" value={draft.exam_date ?? ''} onChange={(event) => field('exam_date', event.target.value)} />
          </label>
          {draft.project !== 'other' ? (
            <label>{t('原件所载的测量时间')}<input type="time" value={draft.exam_date ? draft.exam_time ?? '' : ''} disabled={!draft.exam_date}
                onChange={(event) => field('exam_time', event.target.value)} />
            </label>
          ) : null}
          <label>{t('来源类型')}<select value={draft.source.type} onChange={(event) => source('type', event.target.value)}>{options(SOURCES)}</select>
          </label>
          <label>{t('来源名称')}<input value={draft.source.name ?? ''} maxLength={100} onChange={(event) => source('name', event.target.value)} />
          </label>
          {draft.project !== 'other' ? (
            <>
              <label>{t('测量方法')}<input value={draft.method ?? ''} maxLength={100} placeholder={t('未注明')} onChange={(event) => field('method', event.target.value)} />
              </label>
              <label>{t('原件上的计量说明')}<input value={draft.unit_note ?? ''} maxLength={100} placeholder={t('选填')} onChange={(event) => field('unit_note', event.target.value)} />
              </label>
            </>
          ) : null}
          {draft.project === 'acuity' || draft.project === 'refraction' ? (
            <label>{draft.project === 'acuity' ? t('矫正状态') : t('散瞳情况')}
              <select value={(draft.project === 'acuity' ? draft.correction : draft.cycloplegia) ?? ''}
                onChange={(event) => field(draft.project === 'acuity' ? 'correction' : 'cycloplegia', event.target.value)}>
                <option value="">{t('未注明')}</option>
                {options(draft.project === 'acuity' ? CORRECTIONS : CYCLOPLEGIA)}
              </select>
            </label>
          ) : null}
          <label>{t('录入方式')}<select value={draft.source.entry_mode} onChange={(event) => source('entry_mode', event.target.value)}>
              {options({ manual: ENTRY_MODES.manual, paste: ENTRY_MODES.paste })}
            </select>
          </label>
        </div>
        {draft.project !== 'other' && draft.review !== 'laterality_conflict'
          ? <MeasurementFields draft={draft} lines={lines} onChange={changeValue} /> : null}
        {draft.source.entry_mode === 'manual' && draft.project !== 'other' && draft.review !== 'laterality_conflict' ? (
          <button type="button" className="button tool-secondary" onClick={fillTranscription}>{t('按表单生成个人抄录')}</button>
        ) : null}
        <label>{draft.source.entry_mode === 'manual' ? t('个人抄录') : t('检查单原文')}
          <textarea rows={5} maxLength={4000} value={draft.source.text} onPaste={pasteOriginal}
            onChange={(event) => source('text', editSourceText(draft.source.text, event.target.value))} />
        </label>
        {draft.source.text ? (
          <details className="tool-source">
            <summary>{t('核对原文行号')}</summary>
            <ol className="archive-source-lines">{lines.map((line, index) => <li key={index}>{line || '\u00a0'}</li>)}</ol>
          </details>
        ) : null}
        <label>{t('原文、数值及测量条件的核对状态')}<select value={draft.review} onChange={(event) => setDraft({ ...draft, review: event.target.value })}>
            {options(REVIEWS)}
          </select>
        </label>
        {draft.review === 'laterality_conflict' ? <p className="tool-note">{t('这条记录将保留原文和眼别冲突标记。')}</p> : null}
        {error ? <p className="tool-error" role="alert">{error}</p> : null}
        {latest ? (
          <aside className="archive-version">
            <h3>{t('刚保存的版本') + ' '}{latest.revision}</h3>
            <ArchiveRecordView record={latest} />
            <button type="button" className="button tool-secondary" onClick={() => {
              setExpectedRevision(latest.revision)
              setLatest(null)
              setError('')
            }}>{t('已核对差异，继续编辑草稿')}</button>
          </aside>
        ) : null}
        <div className="tool-actions">
          <button type="submit" className="button" disabled={busy || Boolean(latest)}>{busy ? t('处理中…') : record ? t('保存更正') : t('保存记录')}</button>
          <button type="button" className="button tool-secondary" onClick={onCancel}>{t('取消')}</button>
        </div>
      </fieldset>
    </form>
  )
}
