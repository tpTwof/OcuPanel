import { useEffect, useState } from 'react'

import { fetchPersonalRecords } from '../api.js'
import { formatSummary } from '../patient/summary.js'
import ReminderCalendar from './patient/ReminderCalendar.jsx'

const SECTION = {
  reminders: { title: '提醒', empty: '还没有提醒。可以在聊天里记录已有的复查安排。' },
  summaries: { title: '摘要', empty: '还没有摘要。可以在聊天建议下点「生成并保存摘要」。' },
}

function displayTime(value) {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}

function downloadSummary(item) {
  const blob = new Blob([formatSummary(item.payload)], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `ocupanel-summary-${item.created_at?.slice(0, 10) || 'saved'}.txt`
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 0)
}

function ReminderRecord({ item }) {
  return (
    <li className="personal-record">
      <div className="personal-record-head">
        <h2>{item.due_text}</h2>
        <span className="personal-source">{item.source_kind === 'original_order' ? '原医嘱' : '我的计划'}</span>
      </div>
      {item.source_text ? <p className="personal-record-text">{item.source_text}</p> : null}
      {item.note ? <p className="personal-record-text">{item.note}</p> : null}
      <p className="personal-record-meta">
        记录于 <time dateTime={item.created_at}>{displayTime(item.created_at)}</time>
        {item.session_title ? ` · ${item.session_title}` : ''}
        {item.material_line ? ` · 原文第 ${item.material_line} 行` : ''}
      </p>
      <ReminderCalendar reminderId={item.reminder_id} dueText={item.due_text} />
    </li>
  )
}

function SummaryRecord({ item }) {
  const title = item.payload.title || '眼科就医摘要'
  return (
    <li className="personal-record">
      <div className="personal-record-head">
        <h2>{title}</h2>
        <span className="personal-source">AI 生成</span>
      </div>
      <p className="personal-record-meta">
        保存于 <time dateTime={item.created_at}>{displayTime(item.created_at)}</time>
        {item.payload.card?.level_label ? ` · ${item.payload.card.level_label}` : ''}
      </p>
      <details className="personal-preview">
        <summary>查看摘要</summary>
        <pre className="summary-text">{formatSummary(item.payload)}</pre>
      </details>
      <button type="button" className="button" onClick={() => downloadSummary(item)}>下载摘要</button>
    </li>
  )
}

export default function PersonalView({ initialSection = 'reminders', isGuest, onBack }) {
  const [section, setSection] = useState(initialSection)
  const [records, setRecords] = useState(null)
  const [error, setError] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    fetchPersonalRecords({ asGuest: isGuest })
      .then((data) => { if (active) setRecords(data) })
      .catch(() => { if (active) setError(true) })
    return () => { active = false }
  }, [attempt, isGuest])

  const items = records?.[section] || []
  const Record = section === 'summaries' ? SummaryRecord : ReminderRecord

  return (
    <section className="personal-page" aria-label="摘要与日历">
      <header className="personal-heading">
        <div>
          <h1>摘要与日历</h1>
          <p>在这里查看保存的提醒和就医摘要。</p>
        </div>
        <button type="button" className="button" onClick={onBack}>返回聊天</button>
      </header>
      {isGuest ? <p className="personal-scope">匿名内容凭本机浏览器的密钥找回。</p> : null}

      <div className="personal-tabs" role="group" aria-label="个人记录分类">
        {Object.entries(SECTION).map(([key, item]) => (
          <button type="button" className="personal-tab" key={key}
            aria-pressed={section === key} onClick={() => setSection(key)}>
            {item.title}{records ? <span className="personal-count">{records[key].length}</span> : null}
          </button>
        ))}
      </div>

      {error ? <div className="personal-empty" role="alert">
        <p>暂时没能读取个人记录。</p>
        <button type="button" className="button" onClick={() => {
          setError(false)
          setAttempt((count) => count + 1)
        }}>重试</button>
      </div> : !records ? <p className="personal-empty" role="status">正在读取个人记录…</p>
        : items.length ? (
          <ul className="personal-list">
            {items.map((item) => <Record key={item.summary_id || item.reminder_id} item={item} />)}
          </ul>
        ) : <p className="personal-empty">{SECTION[section].empty}</p>}
    </section>
  )
}
