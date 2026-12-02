import { t } from '../i18n.js'
import { useEffect, useState } from 'react'

import { fetchPersonalRecords } from '../api.js'
import { downloadBlob } from '../patient/download.js'
import { formatDateTime } from '../patient/formatTime.js'
import { formatSummary } from '../patient/summary.js'
import Markdown from './Markdown.jsx'
import ReminderCalendar from './patient/ReminderCalendar.jsx'

const SECTION = {
  reminders: { title: '提醒', empty: '还没有提醒。可以在聊天里记录已有的复查安排。' },
  summaries: { title: '摘要', empty: '还没有摘要。可以在聊天建议下点「保存摘要」。' },
}

function downloadSummary(item) {
  const blob = new Blob([formatSummary(item.payload)], { type: 'text/plain;charset=utf-8' })
  downloadBlob(`ocupanel-summary-${item.created_at?.slice(0, 10) || 'saved'}.txt`, blob)
}

function ReminderRecord({ item }) {
  return (
    <li className="personal-record">
      <div className="personal-record-head">
        <h2>{item.due_text}</h2>
        <span className="personal-source">{item.source_kind === 'original_order' ? t('原医嘱') : t('我的计划')}</span>
      </div>
      {item.source_text ? <p className="personal-record-text">{item.source_text}</p> : null}
      {item.note ? <p className="personal-record-text">{item.note}</p> : null}
      <p className="personal-record-meta">{t('记录于') + ' '}<time dateTime={item.created_at}>{formatDateTime(item.created_at)}</time>
        {item.session_title ? ` · ${item.session_title}` : ''}
        {item.material_line ? t(' · 原文第 {v1} 行', { v1: item.material_line }) : ''}
      </p>
      <ReminderCalendar reminderId={item.reminder_id} dueText={item.due_text} />
    </li>
  )
}

function SummaryRecord({ item }) {
  const title = item.payload.title || t('眼科就医摘要')
  return (
    <li className="personal-record">
      <div className="personal-record-head">
        <h2>{title}</h2>
        <span className="personal-source">{t('AI 生成')}</span>
      </div>
      <p className="personal-record-meta">{t('保存于') + ' '}<time dateTime={item.created_at}>{formatDateTime(item.created_at)}</time>
      </p>
      <details className="personal-preview">
        <summary>{t('查看摘要')}</summary>
        <Markdown className="summary-text" text={formatSummary(item.payload)} />
      </details>
      <button type="button" className="button" onClick={() => downloadSummary(item)}>{t('下载摘要')}</button>
    </li>
  )
}

export default function PersonalView({ initialSection = 'reminders', onBack }) {
  const [section, setSection] = useState(initialSection)
  const [records, setRecords] = useState(null)
  const [error, setError] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    fetchPersonalRecords()
      .then((data) => { if (active) setRecords(data) })
      .catch(() => { if (active) setError(true) })
    return () => { active = false }
  }, [attempt])

  const items = records?.[section] || []
  const Record = section === 'summaries' ? SummaryRecord : ReminderRecord

  return (
    <section className="personal-page" aria-label={t('摘要与日历')}>
      <header className="personal-heading">
        <div>
          <h1>{t('摘要与日历')}</h1>
          <p>{t('在这里查看保存的提醒和就医摘要。')}</p>
        </div>
        <button type="button" className="button" onClick={onBack}>{t('返回聊天')}</button>
      </header>

      <div className="personal-tabs" role="group" aria-label={t('个人记录分类')}>
        {Object.entries(SECTION).map(([key, item]) => (
          <button type="button" className="personal-tab" key={key}
            aria-pressed={section === key} onClick={() => setSection(key)}>
            {t(item.title)}{records ? <span className="personal-count">{records[key].length}</span> : null}
          </button>
        ))}
      </div>

      {error ? <div className="personal-empty" role="alert">
        <p>{t('暂时没能读取个人记录。')}</p>
        <button type="button" className="button" onClick={() => {
          setError(false)
          setAttempt((count) => count + 1)
        }}>{t('重试')}</button>
      </div> : !records ? <p className="personal-empty" role="status">{t('正在读取个人记录…')}</p>
        : items.length ? (
          <ul className="personal-list">
            {items.map((item) => <Record key={item.summary_id || item.reminder_id} item={item} />)}
          </ul>
        ) : <p className="personal-empty">{t(SECTION[section].empty)}</p>}
    </section>
  )
}
