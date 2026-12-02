import { formatCalendarDate } from '../../patient/formatTime.js'
import { t } from '../../i18n.js'
// 复诊摘要页：只输出家长抄录的资料，不作任何判断。
// 根元素必须带 `tool-preview`，否则打印时整页会被隐藏（tools.css 的 @media print）。

import { useEffect, useRef } from 'react'
import ExamDetails, { ExamSource } from './ExamDetails.jsx'
import { PROJECTS, formatDateTime } from './examDetails.js'
import { MISSING_REASONS } from './trend.js'

export const NATURE_NOTICE = '本页由家长抄录检查单信息生成，不是医疗机构出具的诊断、病历或医学报告。'
export const AI_NOTICE = '本业务不包含 AI 生成内容。'
// Q3 裁决的必显提示。单独导出，供用例 import 断言，避免文案漂移。
// 后半句「需要保留请先打印或另存 PDF」只给出口、不改裁决原句，故拼在 JSX 里。
export const QUESTION_NOTICE = '离开页面后问题不再保存。'

function MissingSummary({ summary, byExam }) {
  return (
    <section className="tool-summary-missing">
      <h3>{t('缺项与待核对项')}</h3>
      {summary.records.map((record) => {
        const codes = byExam.get(record.id) || []
        return (
          <div key={record.id}>
            <p className="tool-note">
              {formatCalendarDate(record.exam_date) || t('日期待核对')} / {t(PROJECTS[record.project]?.label) || record.project}
            </p>
            {codes.length ? (
              <ul>
                {codes.map((code) => (
                  <li key={code}>{t(MISSING_REASONS[code]) || code}</li>
                ))}
              </ul>
            ) : <p className="tool-note">{t('没有缺项。')}</p>}
          </div>
        )
      })}
    </section>
  )
}

export default function SummaryPage({ summary, busy, error, onBack, onPrint, onReread }) {
  const heading = useRef(null)
  useEffect(() => { heading.current?.focus() }, [])
  const byExam = new Map()
  for (const item of summary.missing || []) {
    const list = byExam.get(item.exam_id) || []
    list.push(item.code)
    byExam.set(item.exam_id, list)
  }
  const nickname = summary.child?.nickname || t('孩子')
  return (
    <section className="tool-preview tool-summary" aria-labelledby="growth-summary-title">
      {/* 打印时由 position: fixed 重复绘制到每一页 */}
      <p className="tool-running-head" aria-hidden="true">{nickname}{t('的复诊资料')}</p>
      <div className="tool-actions tool-no-print">
        <button type="button" className="button tool-secondary" disabled={busy} onClick={onBack}>{t('返回成长册')}</button>
        <button type="button" className="button" disabled={busy} onClick={onPrint}>
          {busy ? t('正在准备…') : t('打印或另存 PDF')}
        </button>
        {onReread ? (
          <button type="button" className="button tool-secondary" disabled={busy} onClick={onReread}>{t('重新读取记录')}</button>
        ) : null}
      </div>
      {error ? <p role="alert" className="tool-error tool-no-print">{error}</p> : null}
      <h2 id="growth-summary-title" tabIndex={-1} ref={heading}>{nickname}{t('的复诊资料')}</h2>
      <p className="tool-note">{t('生成于') + ' '}{formatDateTime(summary.generated_at)}{' ' + t('/ 本摘要共') + ' '}{summary.records.length}{' ' + t('条记录')}</p>
      <p className="tool-note">{t(NATURE_NOTICE)}</p>
      <p className="tool-note">{t(AI_NOTICE)}</p>
      <p className="tool-note tool-no-print">{t('打印时请保留浏览器页码。摘要里的记录按检查日期从早到晚排列。')}</p>
      {summary.records.map((record, index) => (
        <section key={record.id} className="tool-print-record">
          <h3>{index + 1}. {t(PROJECTS[record.project]?.label) || record.project}</h3>
          <ExamSource record={record} />
          <ExamDetails record={record} print />
        </section>
      ))}
      <MissingSummary summary={summary} byExam={byExam} />
      {summary.question ? (
        <section>
          <h3>{t('想问医生（家长自填）')}</h3>
          <p className="tool-original">{summary.question}</p>
          {/* 只在摘要带问题时渲染；带 tool-no-print——纸本身已印有问题原文，屏上提示与打印件职责不同。 */}
          <p className="tool-note tool-no-print">{t(QUESTION_NOTICE)}{t('需要保留请先打印或另存 PDF。')}</p>
        </section>
      ) : null}
    </section>
  )
}
