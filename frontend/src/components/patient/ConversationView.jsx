import { useLayoutEffect, useRef, useState } from 'react'

import { newMessageId } from '../../api.js'
import { formatSummary, formatSavedAdvice } from '../../patient/summary.js'
import AttachmentPicker from '../chat/AttachmentPicker.jsx'
import PatientHome from './PatientHome.jsx'
import SessionPanel, { ReminderDialog } from './SessionPanel.jsx'

const ADVICE_TEXT = '给我建议'
const EMERGENCY_TEXT = '我有急症'

export default function ConversationView({
  current, onMessage, onUpload, error, busy, hidden, onReminder, onSummary, onDelete, onPersonal
}) {
  const [text, setText] = useState('')
  const [pending, setPending] = useState(null)
  const [summaryPreview, setSummaryPreview] = useState(null)
  const [managementOpen, setManagementOpen] = useState(false)
  const [reminderOpen, setReminderOpen] = useState(false)
  const [savedSection, setSavedSection] = useState(null)
  const [started, setStarted] = useState(false)
  const sending = useRef(false)
  const scroll = useRef(null)
  const scrollContent = useRef(null)
  const scrollThumb = useRef(null)
  const summaryPanel = useRef(null)
  const messages = current?.messages || []
  const files = current?.attachments || []
  const latestReply = messages.findLast((message) => message.role === 'assistant')
  const question = latestReply?.meta?.chat_question
  const cards = new Map((current?.cards || []).map((item) => [item.card_id, item]))
  if (current?.card) cards.set(current.card.card_id, current.card)
  const restored = messages.length === 0 && current?.card
  const showWelcome = !messages.length && !files.length && !restored && !started

  useLayoutEffect(() => {
    if (!hidden && scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight
  }, [messages.at(-1)?.id, pending, hidden])

  useLayoutEffect(() => {
    summaryPanel.current?.scrollIntoView({ block: 'nearest' })
  }, [summaryPreview?.messageId])

  useLayoutEffect(() => {
    const area = scroll.current
    const content = scrollContent.current
    const thumb = scrollThumb.current
    if (!area || !content || !thumb) return undefined

    // 原生滑块只保留拖动区域，可见的圆角指示条由这里驱动。
    const sync = () => {
      const { clientHeight, scrollHeight, scrollTop } = area
      const range = scrollHeight - clientHeight
      if (range <= 1) {
        thumb.removeAttribute('data-visible')
        return
      }
      thumb.style.setProperty('--chat-scroll-visible', String(clientHeight / scrollHeight))
      thumb.style.setProperty('--chat-scroll-progress', String(scrollTop / range))
      thumb.setAttribute('data-visible', '')
    }

    sync()
    area.addEventListener('scroll', sync, { passive: true })
    const observer = new ResizeObserver(sync)
    observer.observe(area)
    observer.observe(content)
    return () => {
      area.removeEventListener('scroll', sync)
      observer.disconnect()
    }
  }, [hidden])

  const send = async (payload, label) => {
    if (busy || sending.current) return false
    sending.current = true
    setStarted(true)
    setPending({ label, text: '', phase: null })
    try {
      return await onMessage({ ...payload, client_message_id: payload.client_message_id || newMessageId() }, (event) => {
        if (event.type === 'progress') setPending((reply) => ({ ...reply, phase: event.phase }))
        if (event.type === 'delta') setPending((reply) => ({ ...reply, text: reply.text + event.text }))
      })
    } finally {
      sending.current = false
      setPending(null)
    }
  }

  const submit = async (requestAdvice = false) => {
    const message = text.trim()
    if (!requestAdvice && !message) return
    const ok = await send({
      text: message, finish_assessment: requestAdvice, reply_to: question ? latestReply.id : undefined,
    }, message || ADVICE_TEXT)
    if (ok) setText('')
  }

  const saveSummary = async (messageId) => {
    if (busy || sending.current) return
    setSavedSection(null)
    setSummaryPreview({ messageId, data: null })
    const saved = await onSummary(messageId, (event) => {
      if (event.type === 'summary') setSummaryPreview((preview) => ({ ...preview, data: { ...preview.data, ...event.data } }))
    })
    if (saved) setSavedSection('summaries')
    else setSummaryPreview(null)
  }

  const saveReminder = async (payload) => {
    if (!await onReminder(payload)) return
    setReminderOpen(false)
    setManagementOpen(false)
    setSavedSection('reminders')
  }

  const composer = () => (
    <form className="chat-composer" onSubmit={(event) => { event.preventDefault(); void submit() }}
      aria-label="发送消息" aria-busy={busy || Boolean(pending)}>
      <div className="chat-input-box">
        <textarea className="chat-message-input" aria-label="消息" rows={1} maxLength={4000} value={text} disabled={busy}
          onChange={(event) => setText(event.target.value)}
          placeholder={question ? '输入回答或补充情况…' : '输入消息…'}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing
                && event.nativeEvent.keyCode !== 229) {
              event.preventDefault()
              event.currentTarget.form.requestSubmit()
            }
          }} />
        <div className="chat-input-toolbar">
          <div className="chat-shortcuts">
            <button type="button" className="chat-chip" disabled={busy}
              onClick={() => submit(true)}><span>{ADVICE_TEXT}</span></button>
            <button type="button" className="chat-chip" disabled={busy}
              onClick={() => send({ text: EMERGENCY_TEXT }, EMERGENCY_TEXT)}><span>{EMERGENCY_TEXT}</span></button>
          </div>
          <div className="chat-input-actions">
            <AttachmentPicker busy={busy} onUpload={onUpload} />
            <button type="submit" className="chat-send" aria-label="发送" title="发送"
              disabled={busy || Boolean(pending) || !text.trim()}>
              <span aria-hidden="true">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                  strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M12 19V5.5 M6 11.5l6-6 6 6" />
                </svg>
              </span>
            </button>
          </div>
        </div>
      </div>
      {error && !reminderOpen ? <p className="error chat-error" role="alert">{error}</p> : null}
    </form>
  )

  return (
    <section className={showWelcome ? 'chat chat-start' : 'chat'} aria-label="眼科健康助手" hidden={hidden}>
      {!showWelcome ? <header className="chat-heading">
        <div className="chat-heading-title">
          <h1 title={current?.session?.title}>{current?.session?.title || 'AI 眼科健康助手'}</h1>
        </div>
        {current?.session ? <button type="button" className="link-button"
          aria-haspopup="dialog" onClick={() => setManagementOpen(true)}>管理本次对话</button> : null}
      </header> : null}

      <div className="chat-scroll-frame">
        <div className="chat-scroll" ref={scroll} tabIndex={0} role="region" aria-label="本次对话">
          <div className="chat-scroll-content" ref={scrollContent}>
            <ol className="message-list" role="log" aria-label="对话消息" aria-live="polite" aria-relevant="additions">
              {restored ? <li className="message message-assistant"><div className="chat-bubble">
                <p className="message-text">{formatSavedAdvice(restored)}</p>
              </div></li> : null}
              {showWelcome ? <PatientHome /> : null}
              {messages.map((message) => {
                const assistant = message.role === 'assistant'
                const legacy = cards.get(message.card_id)
                const advice = assistant && (message.meta?.advice || message.meta?.card_delivery === 'final'
                  || (!message.meta?.card_delivery && message.kind === 'action_card' && !message.meta?.questions?.length))
                const shown = advice && legacy && !message.meta?.advice ? formatSavedAdvice(legacy) : message.text
                return <li className={`message message-${message.role}`} key={message.id}>
                  <span className="visually-hidden">{assistant ? 'AI 眼科助手' : '患者'}</span>
                  <div className="chat-bubble">
                    {shown ? <p className="message-text">{shown}</p> : null}
                    {message.status === 'failed' ? <p className="error">本条消息处理失败。</p> : null}
                    {advice ? <button type="button" className="link-button" disabled={busy}
                      onClick={() => saveSummary(message.id)}>保存摘要</button> : null}
                    {summaryPreview?.messageId === message.id ? <div className="chat-summary" ref={summaryPanel}>
                      {summaryPreview.data ? <pre className="message-text" aria-live="off">
                        {formatSummary(summaryPreview.data, { partial: true })}
                      </pre> : <p role="status">正在生成摘要…</p>}
                    </div> : null}
                  </div>
                </li>
              })}
              {pending ? <>
                <li className="message message-user"><div className="chat-bubble">
                  <p className="message-text">{pending.label}</p>
                </div></li>
                <li className="message message-assistant" aria-live="off"><div className="chat-bubble">
                  {pending.text ? <p className="message-text">{pending.text}</p>
                    : <span className="chat-pending" role="status">
                      <span className="spinner" aria-hidden="true" />
                      {pending.phase === 'reviewing' ? '正在校验回复…' : '正在生成回复…'}
                    </span>}
                </div></li>
              </> : null}
            </ol>
            {files.length ? <details className="chat-attachments" open>
              <summary>已上传附件（{files.length}）</summary>
              <ul>{files.map((file) => <li key={file.attachment_id}>{file.file_name}</li>)}</ul>
            </details> : null}
            {showWelcome ? <div className="chat-start-composer">{composer()}</div> : null}
          </div>
        </div>
        <span className="chat-scroll-thumb" ref={scrollThumb} aria-hidden="true" />
      </div>

      <footer className="chat-footer">
        {!showWelcome && savedSection ? <div className="chat-save-feedback">
          <span role="status">{savedSection === 'summaries' ? '摘要已保存' : '提醒已保存'}</span>
          <button type="button" className="link-button" onClick={() => {
            onPersonal(savedSection)
            setSavedSection(null)
          }}>查看</button>
        </div> : null}
        {showWelcome ? null : composer()}
        <p className="chat-disclosure">回复由 AI 生成，仅供健康信息与就医准备。</p>
      </footer>
      {!hidden && current?.session && managementOpen ? (
        <SessionPanel current={current} busy={busy} onClose={() => setManagementOpen(false)}
          onOpenReminder={() => setReminderOpen(true)} onDelete={onDelete} />
      ) : null}
      {!hidden && current?.session && reminderOpen ? (
        <ReminderDialog current={current} busy={busy} error={error} onClose={() => setReminderOpen(false)}
          onReminder={saveReminder} />
      ) : null}
    </section>
  )
}
