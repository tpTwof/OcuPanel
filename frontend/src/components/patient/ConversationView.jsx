import { t } from '../../i18n.js'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import { fetchFundusSkills, newMessageId } from '../../api.js'
import { attachmentKind, attachmentsOfMessage } from '../../patient/attachments.js'
import { chatSkillInput, mergeFundusSkills, selectChatSkill } from '../../patient/chatSkills.js'
import { SAVED_NOTICE_MS, saveNotice } from '../../patient/chatNotice.js'
import { useScrollIndicator } from '../../useScrollIndicator.js'
import AnalysisProgress from '../chat/AnalysisProgress.jsx'
import AttachmentItems from '../chat/AttachmentItems.jsx'
import AttachmentPicker from '../chat/AttachmentPicker.jsx'
import Markdown from '../Markdown.jsx'
import PatientHome from './PatientHome.jsx'
import SessionPanel, { ReminderDialog } from './SessionPanel.jsx'

// 单独发送 /suggest 时，后端也按这句话保存。
const ADVICE_REQUEST = '给我一份建议'
// 只发附件、没有任何正文时，后端也是这样记的。
const FILES_ONLY_REQUEST = '发送了一份资料'

export default function ConversationView({
  current, onMessage, onUpload, onRemoveAttachment, error, busy, hidden,
  onReminder, onSummary, onDelete, onPersonal
}) {
  const [text, setText] = useState('')
  const [skillError, setSkillError] = useState('')
  const [pending, setPending] = useState(null)
  const [expandedAnalysis, setExpandedAnalysis] = useState({})
  // 已点过"继续"的未完成轮：不重复提示，等下一轮结果覆盖。
  const [resumed, setResumed] = useState(null)
  // 选好但还没发送的附件：先留在输入框里，可以逐个移除。
  const [draft, setDraft] = useState([])
  const [inFlight, setInFlight] = useState([])
  const [summaryPending, setSummaryPending] = useState(false)
  const [managementOpen, setManagementOpen] = useState(false)
  const [reminderOpen, setReminderOpen] = useState(false)
  const [savedSection, setSavedSection] = useState(null)
  const [started, setStarted] = useState(false)
  const [fundusCatalog, setFundusCatalog] = useState(null)
  const [fundusCatalogRequest, setFundusCatalogRequest] = useState(0)
  const fundusNotice = fundusCatalog?.online_vision_disclosure?.trim() || ''
  const availableSkills = mergeFundusSkills(fundusNotice ? fundusCatalog.skills : null)
  const recognizedSkills = useRef(availableSkills)
  const sending = useRef(false)
  const analysisExpanded = useRef(null)
  const input = useRef(null)
  // 对话区：可滚动时常驻显示圆角位置指示条，停在最新消息处时贴在底边。
  const { area: scroll, content: scrollContent, thumb: scrollThumb } = useScrollIndicator()
  const messages = current?.messages || []
  const files = current?.attachments || []
  // 欢迎页只看有没有消息：附件在输入框里，预览阶段不切换版面。
  const showWelcome = !messages.length && !started
  const notice = saveNotice({ pending: summaryPending, section: savedSection })

  useLayoutEffect(() => {
    if (!hidden && scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight
  }, [messages.at(-1)?.id, pending, hidden])

  // 换一段对话就别留着上一段的保存提示。
  useEffect(() => {
    setSavedSection(null)
  }, [current?.session?.session_id])

  useEffect(() => {
    let active = true
    fetchFundusSkills().then((body) => {
      if (!active) return
      if (body?.online_vision_disclosure?.trim()) {
        const known = new Map(recognizedSkills.current.map((skill) => [skill.id, skill]))
        for (const skill of mergeFundusSkills(body.skills)) known.set(skill.id, skill)
        recognizedSkills.current = [...known.values()]
      }
      setFundusCatalog(body)
    }).catch(() => {
      if (active) setFundusCatalog(null)
    })
    return () => { active = false }
  }, [fundusCatalogRequest])

  useEffect(() => {
    if (!savedSection) return undefined
    const timer = setTimeout(() => setSavedSection(null), SAVED_NOTICE_MS)
    return () => clearTimeout(timer)
  }, [savedSection])

  const send = async (payload, label, attachments = []) => {
    if (busy || sending.current) return false
    sending.current = true
    setStarted(true)
    setPending({ label, text: '', analysis: '', expanded: true })
    analysisExpanded.current = null
    // 附件先离开输入框，进入待发气泡；失败再放回去，别让用户以为已经发出去了。
    if (attachments.length) {
      setDraft((previous) => previous.filter((item) => !attachments.includes(item)))
      setInFlight(attachments)
    }
    try {
      const ok = await onMessage({ ...payload, client_message_id: payload.client_message_id || newMessageId() }, (event) => {
        if (event.type === 'delta') setPending((reply) => ({ ...reply, text: reply.text + event.text }))
        if (event.type === 'progress_delta') {
          setPending((reply) => ({ ...reply, analysis: reply.analysis + event.text }))
        }
        if (event.type === 'done' && analysisExpanded.current) {
          setExpandedAnalysis((current) => ({ ...current, [event.data.assistant_message.id]: true }))
        }
      })
      // 这一轮没发出去（比如输入被拒绝），退回欢迎页，别把用户留在空对话里。
      if (!ok && showWelcome) setStarted(false)
      if (!ok && attachments.length) setDraft((previous) => [...previous, ...attachments])
      return ok
    } finally {
      sending.current = false
      setPending(null)
      setInFlight([])
    }
  }

  const submit = async () => {
    const { skill, text: message } = chatSkillInput(text, recognizedSkills.current)
    const wantAdvice = skill === 'suggest'
    const selectedSkill = availableSkills.find((item) => item.id === skill)
    if (!skill && !message && !draft.length) return
    if (skill && !selectedSkill) {
      setSkillError('眼底分析暂不可用，请重新打开技能菜单。')
      return
    }
    const attachments = draft
    const images = attachments.filter((item) => attachmentKind(item.file_name) === 'image')
    if (selectedSkill?.fundus && (images.length !== 1 || attachments.length !== 1)) {
      setSkillError('眼底分析需要一张 JPEG 或 PNG 图片。')
      return
    }
    if (skill === 'ocr' && (!attachments.length
        || !attachments.every((item) => attachmentKind(item.file_name) === 'image' || /\.pdf$/i.test(item.file_name)))) {
      setSkillError('OCR 识别需要 JPEG、PNG 图片或 PDF 附件。')
      return
    }
    setSkillError('')
    const label = message || (wantAdvice ? t(ADVICE_REQUEST)
      : t(selectedSkill?.name || FILES_ONLY_REQUEST))
    const ok = await send({
      text: message, want_advice: wantAdvice,
      skill: skill && !wantAdvice ? skill : undefined,
      attachment_ids: attachments.map((item) => item.attachment_id),
    }, label, attachments)
    if (ok) setText('')
  }

  // 刷新后未完成的一轮：只带 client_message_id 与 resume，原话由后端从 run 快照补回。
  const interrupted = (current?.pending || []).filter(
    (item) => item.stale && item.client_message_id !== resumed)
  const resumeTurn = async (item) => {
    if (busy || sending.current) return
    setResumed(item.client_message_id)
    const ok = await send({ text: '', resume: true, client_message_id: item.client_message_id },
      t('继续上次生成'))
    if (!ok) setResumed(null)
  }

  const uploadFiles = async (picked) => {
    if (busy || sending.current) return
    const known = new Set(files.map((item) => item.attachment_id))
    const uploaded = await onUpload(picked)
    if (!uploaded) return
    const added = uploaded.filter((item) => !known.has(item.attachment_id))
    if (!added.length) return
    // 连续选两次时两次返回的都是会话全量列表，按 ID 去重再并入草稿。
    setDraft((previous) => {
      const existing = new Set(previous.map((item) => item.attachment_id))
      const fresh = added.filter((item) => !existing.has(item.attachment_id))
      return fresh.length ? [...previous, ...fresh] : previous
    })
  }

  const removeDraft = async (item) => {
    if (busy || sending.current) return
    if (await onRemoveAttachment(item.attachment_id)) {
      setDraft((previous) => previous.filter((entry) => entry.attachment_id !== item.attachment_id))
    }
  }

  const saveSummary = async (messageId) => {
    if (busy || sending.current || summaryPending) return
    setSavedSection(null)
    setSummaryPending(true)
    try {
      if (await onSummary(messageId)) setSavedSection('summaries')
    } finally {
      setSummaryPending(false)
    }
  }

  const saveReminder = async (payload) => {
    if (!await onReminder(payload)) return
    setReminderOpen(false)
    setManagementOpen(false)
    setSavedSection('reminders')
  }

  const activeCommand = chatSkillInput(text, recognizedSkills.current).skill
  const activeFundusSkill = availableSkills.some((skill) => skill.id === activeCommand && skill.fundus)

  const composer = () => (
    <form className="chat-composer" onSubmit={(event) => { event.preventDefault(); void submit() }}
      aria-label={t('发送消息')} aria-busy={busy || Boolean(pending)}>
      <div className="chat-input-box">
        <AttachmentItems items={draft} className="chat-drafts" onRemove={removeDraft} />
        <textarea ref={input} className="chat-message-input" aria-label={t('消息')} rows={1} maxLength={4000}
          value={text} disabled={busy}
          onChange={(event) => { setText(event.target.value); setSkillError('') }}
          placeholder={t('输入消息…')}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing
                && event.nativeEvent.keyCode !== 229) {
              event.preventDefault()
              event.currentTarget.form.requestSubmit()
            }
          }} />
        <div className="chat-input-toolbar">
          <AttachmentPicker busy={busy} skills={availableSkills} onUpload={uploadFiles}
            onOpen={() => {
              setFundusCatalog(null)
              setFundusCatalogRequest((previous) => previous + 1)
            }} onSkill={(skill) => {
            setText((previous) => selectChatSkill(previous, skill, recognizedSkills.current))
            setSkillError('')
            input.current?.focus()
          }} />
          <div className="chat-input-actions">
            <button type="submit" className="chat-send" aria-label={t('发送')} title={t('发送')}
              disabled={busy || Boolean(pending) || (!text.trim() && !draft.length)}>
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
      {activeFundusSkill && fundusNotice ? <p className="chat-disclosure chat-fundus-notice" role="note">
        {t(fundusNotice)}
      </p> : null}
      {(skillError || error) && !reminderOpen ? <p className="error chat-error" role="alert">
        {t(skillError || error)}
      </p> : null}
    </form>
  )

  return (
    <section className={showWelcome ? 'chat chat-start' : 'chat'} aria-label={t('眼科健康助手')} hidden={hidden}>
      {!showWelcome ? <header className="chat-heading">
        <div className="chat-heading-title">
          <h1 title={current?.session?.title}>{current?.session?.title || t('AI 眼科健康助手')}</h1>
        </div>
        {current?.session ? <button type="button" className="link-button"
          aria-haspopup="dialog" onClick={() => setManagementOpen(true)}>{t('管理本次对话')}</button> : null}
      </header> : null}

      <div className="chat-scroll-frame">
        <div className="chat-scroll" ref={scroll} tabIndex={0} role="region" aria-label={t('本次对话')}>
          <div className="chat-scroll-content" ref={scrollContent}>
            <ol className="message-list" role="log" aria-label={t('对话消息')} aria-live="polite" aria-relevant="additions">
              {showWelcome ? <PatientHome /> : null}
              {messages.map((message) => {
                const assistant = message.role === 'assistant'
                // 建议由后端按模板段名判定，前端只看 kind。
                const advice = assistant && message.kind === 'advice'
                const attached = attachmentsOfMessage(message, files)
                const analysis = assistant ? message.meta?.analysis_progress : null
                return <li className={`message message-${message.role}`} key={message.id}>
                  <span className="visually-hidden">{assistant ? t('AI 眼科助手') : t('患者')}</span>
                  <AttachmentItems items={attached} className="message-attachments" />
                  {analysis ? <AnalysisProgress text={analysis} complete expanded={Boolean(expandedAnalysis[message.id])}
                    onToggle={(expanded) => {
                      setExpandedAnalysis((current) => ({ ...current, [message.id]: expanded }))
                    }} /> : null}
                  <div className="chat-bubble">
                    {message.text ? <Markdown className="message-text" text={message.text} /> : null}
                    {message.status === 'failed' ? <p className="error">{t('本条消息处理失败。')}</p> : null}
                    {advice ? <button type="button" className="link-button" disabled={busy}
                      onClick={() => saveSummary(message.id)}>{t('保存摘要')}</button> : null}
                  </div>
                </li>
              })}
              {pending ? <>
                <li className="message message-user">
                  <AttachmentItems items={inFlight} className="message-attachments" />
                  <div className="chat-bubble">
                    <Markdown className="message-text" text={pending.label} />
                  </div>
                </li>
                <li className="message message-assistant" aria-live="off">
                  {pending.analysis.trim() ? <AnalysisProgress text={pending.analysis} complete={Boolean(pending.text)}
                    expanded={Boolean(pending.expanded && (!pending.text || analysisExpanded.current))}
                    onToggle={(expanded) => {
                      analysisExpanded.current = expanded
                      setPending((reply) => ({ ...reply, expanded }))
                    }} /> : null}
                  {pending.text || !pending.analysis.trim() ? <div className="chat-bubble">
                    {pending.text ? <Markdown className="message-text chat-streaming" text={pending.text} />
                      : <span className="chat-pending" role="status">
                        <span className="spinner" aria-hidden="true" />{t('正在生成回复…')}</span>}
                  </div> : null}
                </li>
              </> : null}
            </ol>
            {showWelcome ? <div className="chat-start-composer">{composer()}</div> : null}
          </div>
        </div>
        <span className="chat-scroll-thumb" ref={scrollThumb} aria-hidden="true" />
      </div>

      <footer className="chat-footer">
        {!showWelcome && notice ? <div className="chat-save-feedback">
          <span role="status">{t(notice.text)}</span>
          {notice.section ? <button type="button" className="link-button" onClick={() => {
            onPersonal(notice.section)
            setSavedSection(null)
          }}>{t('查看')}</button> : null}
        </div> : null}
        {interrupted.length ? <div className="chat-save-feedback" role="status">
          <span>{t('上次生成中断了，可以继续。')}</span>
          <button type="button" className="link-button" disabled={busy || Boolean(pending)}
            onClick={() => resumeTurn(interrupted[0])}>{t('继续')}</button>
        </div> : null}
        {showWelcome ? null : composer()}
        <p className="chat-disclosure">{t('回复由 AI 生成，仅供健康信息与就医准备。')}</p>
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
