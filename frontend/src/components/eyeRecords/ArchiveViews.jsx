import { formatCalendarDate } from '../../patient/formatTime.js'
import { t } from '../../i18n.js'
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'

import {
  CORRECTIONS, CYCLOPLEGIA, ENTRY_MODES, EYES, METRICS, REASONS, REVIEWS,
  displayed, hasValue, keyOf, localTime, selectedProject, sourceLines, sourceName,
} from './archiveData.js'

function reading(item) {
  if (!item || !hasValue(item.raw_value)) return t('未注明')
  return `${item.raw_value}${hasValue(item.unit) ? ` ${item.unit}` : t('（单位或记法未注明）')}`
}

function SourceOriginal({ data, target, expanded = false }) {
  const disclosure = useRef(null)
  const selected = useRef(null)
  useEffect(() => {
    if (!target || !disclosure.current) return
    disclosure.current.open = true
    const anchor = selected.current ?? disclosure.current.querySelector('summary')
    anchor?.focus()
    anchor?.scrollIntoView({ block: 'nearest' })
  }, [target])
  return (
    <details className="tool-source" ref={disclosure} open={expanded || undefined}>
      <summary>{t(ENTRY_MODES[data.source.entry_mode])}{' ' + t('· 查看出处')}</summary>
      <ol className="archive-source-lines">
        {sourceLines(data.source.text).map((line, index) => {
          const active = index + 1 === target?.line
          return <li key={index} ref={active ? selected : undefined} tabIndex={active ? -1 : undefined}
            className={active ? 'archive-selected-line' : undefined}>{line || '\u00a0'}</li>
        })}
      </ol>
    </details>
  )
}

function Context({ data }) {
  const when = data.exam_date ? `${formatCalendarDate(data.exam_date)}${data.exam_time ? ` ${data.exam_time}` : ''}` : t('日期待核对')
  return (
    <>
      <p>{when} · {sourceName(data.source)} · {t(REVIEWS[data.review])}</p>
      {data.project !== 'other' ? (
        <p className="archive-context">{t('方法') + ' '}{displayed(data.method)}
          {data.project === 'acuity' ? ` · ${t(CORRECTIONS[data.correction] ?? '矫正状态未注明')}` : ''}
          {data.project === 'refraction' ? t(' · 散瞳情况 {v1}', { v1: t(CYCLOPLEGIA[data.cycloplegia] ?? '未注明') }) : ''}
          {data.unit_note ? ` · ${data.unit_note}` : ''}
          {data.project === 'eye_pressure' && data.exam_date && !data.exam_time ? t(' · 时间未注明') : ''}
        </p>
      ) : null}
    </>
  )
}

export function ArchiveRecordView({ record }) {
  const { data } = record
  const [target, setTarget] = useState(null)
  return (
    <div className="archive-record-view">
      <Context data={data} />
      {record.created_at ? (
        <p className="tool-note">{t('录入') + ' '}{localTime(record.created_at)}{record.revision > 1 ? t(' · 修订于 {v1}', { v1: localTime(record.updated_at) }) : ''}</p>
      ) : <p className="tool-note">{t('本版本保存于') + ' '}{localTime(record.updated_at)}</p>}
      {data.measurements.length ? (
        <ul className="archive-readings">
          {data.measurements.map((item) => (
            <li key={keyOf(item)}>
              <span>{t(EYES[item.eye])} {t(METRICS[item.metric])}</span>
              {item.source_line ? (
                <button type="button" className="archive-source-link" onClick={() => setTarget({ line: item.source_line })}>
                  {reading(item)}<span className="archive-line-label">{t('第{line}行', { line: item.source_line })}</span>
                </button>
              ) : <span>{reading(item)}{' ' + t('· 原文行未注明')}</span>}
            </li>
          ))}
        </ul>
      ) : data.project !== 'other' ? <p className="tool-note">{t('逐眼读数未载明。')}</p> : null}
      <SourceOriginal data={data} target={target} />
    </div>
  )
}

function Reasons({ reasons }) {
  return <ul className="archive-reasons">{reasons.map((reason) => <li key={reason}>{t(REASONS[reason])}</li>)}</ul>
}

export function ArchiveComparisonView({ comparison, onClose }) {
  const [target, setTarget] = useState(null)
  const heading = useId()
  const { records, reasons, pairs } = comparison
  return (
    <section className="archive-panel" aria-labelledby={heading}>
      <div className="tool-heading-row">
        <h2 id={heading}>{t('两次检查对照')}</h2>
        <button type="button" className="button tool-secondary" onClick={onClose}>{t('关闭对照')}</button>
      </div>
      {reasons.length ? <><p>{t('这两条记录的数值无法直接对照。')}</p><Reasons reasons={reasons} /></> : null}
      {pairs.length ? (
        <div className="archive-table-scroll">
          <table className="exam-table archive-compare-table">
            <thead>
              <tr><th scope="col">{t('眼别和指标')}</th>{records.map((record) => <th key={record.id} scope="col">{formatCalendarDate(record.data.exam_date)}</th>)}</tr>
            </thead>
            <tbody>
              {pairs.map((pair) => (
                <tr key={keyOf(pair)}>
                  <th scope="row">{t(EYES[pair.eye])} {t(METRICS[pair.metric])}
                    {pair.reasons.length ? <Reasons reasons={pair.reasons} /> : null}
                  </th>
                  {records.map((record) => {
                    const item = record.data.measurements.find((value) => keyOf(value) === keyOf(pair))
                    return (
                      <td key={record.id}>
                        {pair.comparable && item?.source_line ? (
                          <button type="button" className="archive-source-link" onClick={() => setTarget({ id: record.id, line: item.source_line })}>
                            {reading(item)}<span className="archive-line-label">{t('第{line}行', { line: item.source_line })}</span>
                          </button>
                        ) : (
                          <button type="button" className="archive-source-link"
                            onClick={() => setTarget({ id: record.id, line: item?.source_line })}>{t('查看本次原文')}</button>
                        )}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      <div className="archive-compare-sources">
        {records.map((record) => (
          <article key={record.id}>
            <h3>{selectedProject(record.data)}{t('原文')}</h3>
            <Context data={record.data} />
            <SourceOriginal data={record.data} target={target?.id === record.id ? target : null} expanded={Boolean(reasons.length)} />
          </article>
        ))}
      </div>
    </section>
  )
}

function PrintSheet({ preview, sample }) {
  return (
    <article className="archive-print-sheet">
      <h2>{t('眼健康档案 · 就诊资料')}</h2>
      <p className="archive-print-name">{preview.member.nickname}</p>
      <p>{sample ? t('虚构样例。') : ''}{t('本页汇总所选检查记录，供就诊时核对原件。')}</p>
      {preview.records.map(({ id, data }) => (
        <section className="archive-print-record" key={id}>
          <h3>{selectedProject(data)}</h3>
          <Context data={data} />
          <p>{t(ENTRY_MODES[data.source.entry_mode])}</p>
          {data.measurements.length ? (
            <ul className="archive-print-values">
              {data.measurements.map((item) => (
                <li key={keyOf(item)}>{t(EYES[item.eye])} {t(METRICS[item.metric])} {reading(item)}
                  {item.source_line ? t(' · 原文第 {v1} 行', { v1: item.source_line }) : t(' · 原文行未注明')}</li>
              ))}
            </ul>
          ) : <p>{data.project === 'other' ? t('原文记录') : t('逐眼读数未载明')}</p>}
          <p className="archive-print-excerpt">{data.source.text.length <= 150 ? data.source.text : t('{v1}…（完整原文见档案）', { v1: data.source.text.slice(0, 150) })}</p>
        </section>
      ))}
    </article>
  )
}

export function ArchivePrintPreview({ preview, sample, busy, onPrint, onClose }) {
  const sheet = useRef(null)
  const page = useRef(null)
  const [overflow, setOverflow] = useState(false)
  useLayoutEffect(() => {
    const measure = () => {
      if (sheet.current && page.current) setOverflow(sheet.current.scrollHeight > page.current.clientHeight)
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(sheet.current)
    return () => observer.disconnect()
  }, [preview])
  return (
    <section className="tool-preview archive-print-preview" aria-label={t('打印预览')}>
      <div className="archive-print-controls tool-no-print">
        <div className="tool-heading-row">
          <h2>{t('打印预览')}</h2>
          <button type="button" className="button tool-secondary" onClick={onClose} disabled={busy}>{t('返回选择记录')}</button>
        </div>
        {overflow ? <p role="status">{t('所选内容超过一页。可返回减选记录，或分页打印。')}</p> : null}
        <div className="tool-actions">
          <button type="button" className="button" onClick={onPrint} disabled={busy}>
            {overflow ? t('分页打印或另存 PDF') : t('打印或另存 PDF')}
          </button>
        </div>
      </div>
      <PrintSheet preview={preview} sample={sample} />
      <div aria-hidden="true" className="archive-print-measure tool-no-print">
        <div ref={page} className="archive-print-page-height" />
        <div ref={sheet}><PrintSheet preview={preview} sample={sample} /></div>
      </div>
    </section>
  )
}
