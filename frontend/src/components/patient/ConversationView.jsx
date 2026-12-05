import { t } from '../../i18n.js'
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react'

import { cancelMessage, fetchFundusSkills, newMessageId } from '../../api.js'
import { attachmentKind, attachmentsOfMessage, isFundusImage } from '../../patient/attachments.js'
import {
  chatSkillInput,
  clearChatSkill,
  filterChatSkills,
  isFundusSkill,
  mergeFundusSkills,
  parseSlashSkillQuery,
  selectChatSkill
} from '../../patient/chatSkills.js'
import { SAVED_NOTICE_MS, saveNotice } from '../../patient/chatNotice.js'
import { useScrollIndicator } from '../../useScrollIndicator.js'
import AnalysisProgress from '../chat/AnalysisProgress.jsx'
import AttachmentItems from '../chat/AttachmentItems.jsx'
import AttachmentPicker from '../chat/AttachmentPicker.jsx'
import SkillAutocomplete from '../chat/SkillAutocomplete.jsx'
import Markdown from '../Markdown.jsx'
import PatientHome from './PatientHome.jsx'
import SessionPanel, { ReminderDialog } from './SessionPanel.jsx'

// 单独发送 /suggest 时，后端也按这句话保存。
const ADVICE_REQUEST = '给我一份建议'
// 只发附件、没有任何正文时，后端也是这样记的。
const FILES_ONLY_REQUEST = '发送了一份资料'

export default function ConversationView({
  current, onMessage, onUpload, onRemoveAttachment, error, busy, hidden, inputMaxChars,
  onReminder, onSummary, onDelete, onPersonal
}) {
  const [text, setText] = useState('')
  const [skillError, setSkillError] = useState('')
  const [pending, setPending] = useState(null)
  // 用户停止后的轮：保留已写正文，等“继续”带 resume 接着写。
  const [stopped, setStopped] = useState(null)
  const [expandedAnalysis, setExpandedAnalysis] = useState({})
  // 已点过"继续"的未完成轮：不重复提示，等下一轮结果覆盖。
  const [resumed, setResumed] = useState(null)
  // 选好但还没发送的附件：先留在输入框里，可以逐个移除。
  const [draft, setDraft] = useState([])
  const [uploading, setUploading] = useState(false)
  const [inFlight, setInFlight] = useState([])
  const [summaryPending, setSummaryPending] = useState(false)
  const [managementOpen, setManagementOpen] = useState(false)
  const [reminderOpen, setReminderOpen] = useState(false)
  const [savedSection, setSavedSection] = useState(null)
  const [started, setStarted] = useState(false)
  const [fundusCatalog, setFundusCatalog] = useState(null)
  const [fundusCatalogRequest, setFundusCatalogRequest] = useState(0)
  const [slashDismissed, setSlashDismissed] = useState(false)
  const [slashIndex, setSlashIndex] = useState(0)
  const [slashBounds, setSlashBounds] = useState(null)
  const [dragActive, setDragActive] = useState(false)
  const [copiedMessageId, setCopiedMessageId] = useState(null)
  const [showScrollBottom, setShowScrollBottom] = useState(false)
  const slashMenuId = useId()
  const fundusNotice = fundusCatalog?.online_vision_disclosure?.trim() || ''
  const availableSkills = mergeFundusSkills(fundusNotice ? fundusCatalog.skills : null)
  const recognizedSkills = useRef(availableSkills)
  const sending = useRef(false)
  const uploadPending = useRef(false)
  const analysisExpanded = useRef(null)
  const input = useRef(null)
  const highlight = useRef(null)
  const inputBox = useRef(null)
  const dragDepth = useRef(0)
  const slashQuery = parseSlashSkillQuery(text)
  const matchedSkills = useMemo(
    () => (slashQuery ? filterChatSkills(availableSkills, slashQuery.query) : []),
    [availableSkills, slashQuery?.query]
  )
  const slashOpen = Boolean(slashQuery) && !slashDismissed && !busy
  // 对话区：可滚动时常驻显示圆角位置指示条，停在最新消息处时贴在底边。
  const { area: scroll, content: scrollContent, thumb: scrollThumb } = useScrollIndicator()
  const messages = current?.messages || []
  const files = current?.attachments || []
  const archived = Boolean(current?.session?.archived_at)
  const messageInput = chatSkillInput(text, recognizedSkills.current)
  const inputLength = Array.from(messageInput.text).length
  const tooLong = inputLength > inputMaxChars
  const hasPendingText = Boolean(pending?.text.trim())
  const pendingProgress = pending?.analysis || (
    pending && !hasPendingText ? t('正在提交消息，等待服务响应。') : ''
  )
  // 附件预览保留欢迎页。重新打开有断点的空会话时，直接显示对话。
  const hasCheckpoint = current?.pending?.some((item) => item.stale)
  const showWelcome = !archived && !messages.length && !started && !hasCheckpoint
  const notice = saveNotice({ pending: summaryPending, section: savedSection })

  useLayoutEffect(() => {
    if (!hidden && scroll.current) {
      scroll.current.scrollTop = scroll.current.scrollHeight
      setShowScrollBottom(false)
    }
  }, [messages.at(-1)?.id, pending, hidden])

  useEffect(() => {
    const area = scroll.current
    if (!area || showWelcome) {
      setShowScrollBottom(false)
      return undefined
    }
    const updateScrollBottom = () => {
      const distance = area.scrollHeight - area.scrollTop - area.clientHeight
      setShowScrollBottom(distance > 140)
    }
    updateScrollBottom()
    area.addEventListener('scroll', updateScrollBottom, { passive: true })
    window.addEventListener('resize', updateScrollBottom)
    return () => {
      area.removeEventListener('scroll', updateScrollBottom)
      window.removeEventListener('resize', updateScrollBottom)
    }
  }, [showWelcome, scroll])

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

  useEffect(() => {
    if (!copiedMessageId) return undefined
    const timer = setTimeout(() => setCopiedMessageId(null), 1800)
    return () => clearTimeout(timer)
  }, [copiedMessageId])

  useLayoutEffect(() => {
    const field = input.current
    if (!field) return
    field.style.height = 'auto'
    const maxHeight = Math.min(144, Math.floor(window.innerHeight * 0.3))
    field.style.height = `${Math.min(field.scrollHeight, maxHeight)}px`
  }, [text])

  useEffect(() => {
    setSlashIndex(0)
  }, [slashQuery?.query, matchedSkills.length])

  useEffect(() => {
    if (!slashOpen) return undefined
    const updatePosition = () => {
      const box = inputBox.current?.getBoundingClientRect()
      if (box) {
        setSlashBounds({
          left: box.left,
          bottom: window.innerHeight - box.top + 8,
          maxWidth: box.width,
          maxHeight: Math.max(0, box.top - 16),
        })
      }
    }
    const outside = (event) => {
      if (!inputBox.current?.contains(event.target)
          && !document.getElementById(slashMenuId)?.contains(event.target)) {
        setSlashDismissed(true)
      }
    }
    updatePosition()
    document.addEventListener('pointerdown', outside)
    window.addEventListener('resize', updatePosition)
    window.addEventListener('scroll', updatePosition, true)
    return () => {
      document.removeEventListener('pointerdown', outside)
      window.removeEventListener('resize', updatePosition)
      window.removeEventListener('scroll', updatePosition, true)
    }
  }, [slashOpen, slashMenuId])

  const send = async (payload, label, attachments = [], flow = payload.skill) => {
    if (archived || busy || sending.current || uploadPending.current) return false
    sending.current = true
    setStarted(true)
    setStopped(null)
    const turn = { sessionId: '', clientMessageId: '' }
    let cancelled = false
    setPending({ label, text: '', analysis: '', expanded: true, fundus: isFundusSkill(flow) })
    analysisExpanded.current = null
    // 附件先离开输入框，进入待发气泡；失败再放回去，别让用户以为已经发出去了。
    if (attachments.length) {
      setDraft((previous) => previous.filter((item) => !attachments.includes(item)))
      setInFlight(attachments)
    }
    try {
      const ok = await onMessage({ ...payload, client_message_id: payload.client_message_id || newMessageId() }, (event) => {
        if (event.type === 'start') {
          turn.sessionId = event.session_id
          turn.clientMessageId = event.client_message_id
          setPending((reply) => ({ ...reply, ...turn }))
        }
        if (event.type === 'cancelled') {
          cancelled = true
          setStopped({ client_message_id: turn.clientMessageId, flow, text: event.text })
        }
        if (event.type === 'delta') setPending((reply) => ({ ...reply, text: reply.text + event.text }))
        if (event.type === 'progress_delta') {
          setPending((reply) => ({ ...reply, analysis: reply.analysis + event.text }))
        }
        if (event.type === 'done' && analysisExpanded.current) {
          setExpandedAnalysis((current) => ({ ...current, [event.data.assistant_message.id]: true }))
        }
      })
      // 这一轮没发出去（比如输入被拒绝），退回欢迎页，别把用户留在空对话里。
      if (!ok && !cancelled) {
        setStopped(stopped)
        if (showWelcome) setStarted(false)
        if (attachments.length) setDraft((previous) => [...previous, ...attachments])
      }
      return ok || cancelled
    } finally {
      sending.current = false
      setPending(null)
      setInFlight([])
    }
  }

  const submit = async () => {
    if (archived || uploadPending.current || tooLong) return
    const { skill, text: message } = messageInput
    const wantAdvice = skill === 'suggest'
    const selectedSkill = availableSkills.find((item) => item.id === skill)
    if (!skill && !message && !draft.length) return
    if (skill && !selectedSkill) {
      setSkillError('眼底分析暂不可用，请重新打开技能菜单。')
      return
    }
    const attachments = draft
    if (selectedSkill?.fundus && (attachments.length !== 1 || !isFundusImage(attachments[0].file_name))) {
      setSkillError('眼底分析需要一张 JPEG 或 PNG 图片。')
      return
    }
    if (skill === 'ocr' && (!attachments.length
        || !attachments.every((item) => attachmentKind(item.file_name) === 'image' || /\.pdf$/i.test(item.file_name)))) {
      setSkillError('OCR 识别需要图片或 PDF 附件。')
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
  const interrupted = archived ? [] : stopped ? [stopped] : (current?.pending || []).filter(
    (item) => item.stale && item.client_message_id !== resumed)
  const stop = async () => {
    if (!pending?.clientMessageId || pending.stopping) return
    setPending((reply) => ({ ...reply, stopping: true }))
    try {
      await cancelMessage(pending.sessionId, pending.clientMessageId)
    } catch {
      setPending((reply) => (reply ? { ...reply, stopping: false } : reply))
    }
  }
  const resumeTurn = async (item) => {
    if (busy || sending.current) return
    setResumed(item.client_message_id)
    const ok = await send({ text: '', resume: true, client_message_id: item.client_message_id },
      t('继续上次生成'), [], item.flow)
    if (!ok) setResumed(null)
  }

  const uploadFiles = async (picked) => {
    if (archived || busy || sending.current || uploadPending.current) return
    uploadPending.current = true
    setUploading(true)
    try {
      const uploaded = await onUpload(picked)
      if (uploaded?.length) setDraft((previous) => [...previous, ...uploaded])
    } finally {
      uploadPending.current = false
      setUploading(false)
    }
  }

  const removeDraft = async (item) => {
    if (busy || sending.current || uploadPending.current) return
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

  const copyMessage = async (message) => {
    if (!message?.text || !navigator.clipboard?.writeText) return
    try {
      await navigator.clipboard.writeText(message.text)
      setCopiedMessageId(message.id)
    } catch {
      // 忽略剪贴板权限拒绝
    }
  }

  const applySlashSkill = (skillId) => {
    setText(`/${skillId} `)
    setSlashDismissed(false)
    setSkillError('')
    input.current?.focus()
  }

  const activeCommand = messageInput.skill
  const activeSkillItem = availableSkills.find((skill) => skill.id === activeCommand)
  const activeFundusSkill = Boolean(activeSkillItem?.fundus)
  const activeSkillHint = activeFundusSkill
    ? t('需附 1 张眼底图片')
    : activeCommand === 'ocr'
      ? t('需附图片或 PDF')
      : activeCommand === 'suggest'
        ? t('生成眼科建议')
        : ''

  const composer = () => (
    <form className="chat-composer" onSubmit={(event) => { event.preventDefault(); void submit() }}
      aria-label={t('发送消息')} aria-busy={(busy && !uploading) || Boolean(pending)}>
      <div
        ref={inputBox}
        className={`chat-input-box${dragActive ? ' is-drag-over' : ''}`}
        onDragEnter={(event) => {
          if (busy || !event.dataTransfer?.types?.includes('Files')) return
          event.preventDefault()
          dragDepth.current += 1
          setDragActive(true)
        }}
        onDragOver={(event) => {
          if (busy || !event.dataTransfer?.types?.includes('Files')) return
          event.preventDefault()
        }}
        onDragLeave={(event) => {
          if (!event.dataTransfer?.types?.includes('Files')) return
          dragDepth.current = Math.max(0, dragDepth.current - 1)
          if (dragDepth.current === 0) setDragActive(false)
        }}
        onDrop={(event) => {
          event.preventDefault()
          dragDepth.current = 0
          setDragActive(false)
          if (busy) return
          const dropped = Array.from(event.dataTransfer?.files || [])
          if (dropped.length) void uploadFiles(dropped)
        }}
      >
        <AttachmentItems items={draft} className="chat-drafts" onRemove={removeDraft} disabled={uploading} />
        {uploading ? <p className="chat-upload-status" role="status">{t('正在上传…')}</p> : null}
        {activeCommand ? (
          <div className="chat-skill-bar">
            <span className="chat-skill-pill">
              <span className="chat-skill-pill-name">/{activeCommand}</span>
              {activeSkillHint ? <span className="chat-skill-pill-hint">{activeSkillHint}</span> : null}
              <button
                type="button"
                className="chat-skill-pill-clear"
                aria-label={t('取消技能')}
                onClick={() => {
                  setText((previous) => clearChatSkill(previous, recognizedSkills.current))
                  setSkillError('')
                  input.current?.focus()
                }}
              >
                ×
              </button>
            </span>
          </div>
        ) : null}
        <div className="chat-message-field">
          {activeCommand ? (() => {
            const match = text.match(/^(\s*)(\/[a-z0-9_-]+)/i)
            return match ? (
              <div ref={highlight} className="chat-message-highlight" aria-hidden="true">
                {match[1]}
                <span className="chat-message-skill">{match[2]}</span>
                {text.slice(match[0].length)}
                {'\u200b'}
              </div>
            ) : null
          })() : null}
          <textarea ref={input} className={`chat-message-input${activeCommand ? ' has-skill-highlight' : ''}`}
            aria-label={t('消息')} rows={1}
            aria-invalid={tooLong || undefined}
            aria-describedby={tooLong ? 'chat-input-limit' : undefined}
            aria-expanded={slashOpen} aria-controls={slashOpen ? slashMenuId : undefined}
            value={text} disabled={busy}
            onScroll={(event) => {
              if (highlight.current) highlight.current.scrollTop = event.currentTarget.scrollTop
            }}
            onChange={(event) => {
              setText(event.target.value)
              setSlashDismissed(false)
              setSkillError('')
            }}
          onPaste={(event) => {
            const pasted = Array.from(event.clipboardData?.files || [])
            if (!pasted.length) return
            event.preventDefault()
            void uploadFiles(pasted)
          }}
          placeholder={t('输入消息，或输入 / 选择技能…')}
          onKeyDown={(event) => {
            if (slashOpen) {
              if (event.key === 'Escape') {
                event.preventDefault()
                setSlashDismissed(true)
                return
              }
              if (matchedSkills.length) {
                if (event.key === 'ArrowDown') {
                  event.preventDefault()
                  setSlashIndex((index) => (index + 1) % matchedSkills.length)
                  return
                }
                if (event.key === 'ArrowUp') {
                  event.preventDefault()
                  setSlashIndex((index) => (index - 1 + matchedSkills.length) % matchedSkills.length)
                  return
                }
                if ((event.key === 'Tab' || (event.key === 'Enter' && !event.shiftKey))
                    && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) {
                  event.preventDefault()
                  const picked = matchedSkills[slashIndex] || matchedSkills[0]
                  if (picked) applySlashSkill(picked.id)
                  return
                }
              }
            }
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing
                && event.nativeEvent.keyCode !== 229) {
              event.preventDefault()
              event.currentTarget.form.requestSubmit()
            }
          }} />
        </div>
        {slashOpen ? (
          <SkillAutocomplete
            id={slashMenuId}
            bounds={slashBounds}
            skills={matchedSkills}
            activeIndex={slashIndex}
            onHover={setSlashIndex}
            onSelect={applySlashSkill}
          />
        ) : null}
        <div className="chat-input-toolbar">
          <AttachmentPicker busy={busy || uploading} skills={availableSkills} onUpload={uploadFiles}
            onOpen={() => {
              setFundusCatalog(null)
              setFundusCatalogRequest((previous) => previous + 1)
            }} onSkill={(skill) => {
            setText((previous) => selectChatSkill(previous, skill, recognizedSkills.current))
            setSkillError('')
            input.current?.focus()
          }} />
          <div className="chat-input-actions">
            {inputLength >= inputMaxChars * 0.8 ? (
              <span className="chat-char-count" aria-live="polite">{inputLength} / {inputMaxChars}</span>
            ) : null}
            {pending ? (
              <button type="button" className="chat-send chat-stop"
                aria-label={t(pending.stopping ? '正在停止…' : '停止生成')}
                title={t(pending.stopping ? '正在停止…' : '停止生成')}
                disabled={!pending.clientMessageId || pending.stopping}
                onClick={stop}>
                <span aria-hidden="true">
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
                    <rect x="6" y="6" width="12" height="12" rx="2.5" />
                  </svg>
                </span>
              </button>
            ) : (
              <button type="submit" className="chat-send" aria-label={t('发送')} title={t('发送')}
                disabled={busy || uploading || tooLong || (!text.trim() && !draft.length)}>
                <span aria-hidden="true">
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                    strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M12 19V5.5 M6 11.5l6-6 6 6" />
                  </svg>
                </span>
              </button>
            )}
          </div>
        </div>
      </div>
      {activeFundusSkill && fundusNotice ? <p className="chat-disclosure chat-fundus-notice" role="note">
        {t(fundusNotice)}
      </p> : null}
      {!activeFundusSkill && draft.length > 0 ? <p className="chat-disclosure" role="note">
        {t('发送后，在线 AI 可按需读取附件用于本会话回答。')}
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
        {archived ? <span className="muted">{t('已归档，仅供查看')}</span> : null}
        {current?.session && !archived ? <button type="button" className="link-button"
          aria-haspopup="dialog" onClick={() => setManagementOpen(true)}>{t('管理本次对话')}</button> : null}
      </header> : null}

      <div className="chat-scroll-frame">
        <div className="chat-scroll" ref={scroll} tabIndex={0} role="region" aria-label={t('本次对话')}>
          <div className="chat-scroll-content" ref={scrollContent}>
            <ol className="message-list" role="log" aria-label={t('对话消息')} aria-live="polite" aria-relevant="additions">
              {showWelcome ? <PatientHome onPrompt={(value) => {
                setText(value)
                setSlashDismissed(false)
                setSkillError('')
                input.current?.focus()
              }} /> : null}
              {messages.map((message) => {
                const assistant = message.role === 'assistant'
                // 建议由后端按模板段名判定，前端只看 kind。
                const advice = assistant && message.kind === 'advice'
                const attached = attachmentsOfMessage(message, files)
                const analysis = assistant ? message.meta?.analysis_progress : null
                return <li className={`message message-${message.role}`} key={message.id}>
                  <span className="visually-hidden">{assistant ? t('AI 眼科助手') : t('患者')}</span>
                  <AttachmentItems items={attached} className="message-attachments" />
                  {analysis ? <AnalysisProgress text={analysis} fundus={isFundusSkill(message.meta?.attachment_skill)}
                    complete expanded={Boolean(expandedAnalysis[message.id])}
                    onToggle={(expanded) => {
                      setExpandedAnalysis((current) => ({ ...current, [message.id]: expanded }))
                    }} /> : null}
                  <div className="chat-bubble">
                    {message.text ? <Markdown className="message-text" text={message.text} /> : null}
                    {message.status === 'failed' ? <p className="error">{t('本条消息处理失败。')}</p> : null}
                    {assistant && message.meta?.degraded ? <p className="muted">{t('部分资料暂未获取。')}</p> : null}
                  </div>
                  {(advice || (assistant && message.text)) ? (
                    <div className="message-actions">
                      {assistant && message.text ? (
                        <button
                          type="button"
                          className={`message-copy-button${copiedMessageId === message.id ? ' is-copied' : ''}`}
                          aria-label={copiedMessageId === message.id ? t('已复制') : t('复制')}
                          title={copiedMessageId === message.id ? t('已复制') : t('复制')}
                          onClick={() => copyMessage(message)}
                        >
                          {copiedMessageId === message.id ? (
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                              strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                              <path d="M5 13l4 4L19 7" />
                            </svg>
                          ) : (
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                              strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                              <rect x="9" y="9" width="11" height="11" rx="2" />
                              <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                            </svg>
                          )}
                        </button>
                      ) : null}
                      {advice && !archived ? <button type="button" className="link-button" disabled={busy}
                        onClick={() => saveSummary(message.id)}>{t('保存摘要')}</button> : null}
                    </div>
                  ) : null}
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
                  {pendingProgress ? <AnalysisProgress text={pendingProgress} fundus={pending.fundus}
                    complete={hasPendingText}
                    expanded={Boolean(pending.expanded && (!hasPendingText || analysisExpanded.current))}
                    onToggle={(expanded) => {
                      analysisExpanded.current = expanded
                      setPending((reply) => ({ ...reply, expanded }))
                    }} /> : null}
                  {hasPendingText ? <div className="chat-bubble">
                    <Markdown className="message-text chat-streaming" text={pending.text} />
                  </div> : null}
                </li>
              </> : null}
              {!pending && stopped?.text ? (
                <li className="message message-assistant">
                  <div className="chat-bubble"><Markdown className="message-text" text={stopped.text} /></div>
                </li>
              ) : null}
            </ol>
            {showWelcome ? <div className="chat-start-composer">{composer()}</div> : null}
          </div>
        </div>
        <span className="chat-scroll-thumb" ref={scrollThumb} aria-hidden="true" />
        {!showWelcome && showScrollBottom ? (
          <button
            type="button"
            className="chat-scroll-bottom"
            aria-label={t('回到底部')}
            title={t('回到底部')}
            onClick={() => {
              scroll.current?.scrollTo({ top: scroll.current.scrollHeight, behavior: 'smooth' })
            }}
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
              strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M12 5v14M6 13l6 6 6-6" />
            </svg>
          </button>
        ) : null}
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
          <span>{t(stopped ? '已停止生成，可以继续。' : '上次生成中断了，可以继续。')}</span>
          <button type="button" className="link-button" disabled={busy || Boolean(pending)}
            onClick={() => resumeTurn(interrupted[0])}>{t('继续')}</button>
        </div> : null}
        {tooLong && !archived ? <p id="chat-input-limit" className="error" role="alert">
          {t('消息超过 {v1} 字，请缩短后再发送。全文仍保留在输入框。', { v1: inputMaxChars })}
        </p> : null}
        {showWelcome || archived ? null : composer()}
        <p className="chat-disclosure">{t('回复由 AI 生成，仅供健康信息与就医准备。')}</p>
      </footer>
      {!hidden && current?.session && !archived && managementOpen ? (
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
