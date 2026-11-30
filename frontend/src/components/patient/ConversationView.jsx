import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import { newMessageId } from '../../api.js'
import { formatSummary } from '../../patient/summary.js'
import ActionCardView from './ActionCardView.jsx'
import EmergencyForm from './EmergencyForm.jsx'
import FollowUpForm from './FollowUpForm.jsx'
import AttachmentPicker from '../chat/AttachmentPicker.jsx'
import PatientHome from './PatientHome.jsx'
import SessionPanel from './SessionPanel.jsx'

const EYE_LABEL = { right: '右眼', left: '左眼', both: '双眼', unknown: '未知', conflict: '冲突，待核对' }
const CHECK_LABEL = { correct: '抄录正确', uncertain: '无法核对', corrected: '已提交更正' }
const QUOTE_LABEL = { conclusion: '原报告结论', original_order: '原医嘱' }

function MaterialAnalysis({ analysis, materialId, checks, onMessage, busy }) {
  const [lineToEdit, setLineToEdit] = useState(null)
  const [correction, setCorrection] = useState('')
  if (!analysis) return null
  const sendCheck = (line, status, corrected_text = '') => onMessage({
    material_checks: [{ material_id: materialId, line, status, corrected_text }],
    client_message_id: newMessageId(),
  })
  return (
    <details className="material-analysis" open>
      <summary>原文与提取项（资料 {materialId?.slice(0, 8)}）</summary>
      <div className="table-scroll" tabIndex={0} role="region" aria-label="检查单逐行核对">
        <table>
          <caption>仅为抄录，未知项保持未知；患者核对不代表医学诊断确认</caption>
          <thead><tr><th>位置与原文</th><th>眼别</th><th>日期</th><th>数值与单位</th></tr></thead>
          <tbody>{analysis.quotes.map((quote) => {
            const check = checks.get(`${materialId}:${quote.line}`)
            return <tr key={quote.line}>
              <td>第 {quote.line} 行{QUOTE_LABEL[quote.kind] ? ` · ${QUOTE_LABEL[quote.kind]}` : ''}：{quote.text}
                {check ? <p className="small">最近核对：{CHECK_LABEL[check.status]}
                  {check.corrected_text ? ` · ${check.corrected_text}` : ''}</p> : null}
                <div className="button-row">
                  <button type="button" className="button" disabled={busy} onClick={() => sendCheck(quote.line, 'correct')}>抄录正确</button>
                  <button type="button" className="button" disabled={busy} onClick={() => sendCheck(quote.line, 'uncertain')}>无法核对</button>
                  <button type="button" className="button" disabled={busy} aria-expanded={lineToEdit === quote.line}
                    onClick={() => {
                      setLineToEdit(quote.line)
                      setCorrection((check?.corrected_text || quote.text).slice(0, 400))
                    }}>更正抄录</button>
                </div>
                {lineToEdit === quote.line ? <form className="field" onSubmit={async (event) => {
                  event.preventDefault()
                  if (await sendCheck(quote.line, 'corrected', correction.trim())) setLineToEdit(null)
                }}>
                  <label className="field">
                    <span>第 {quote.line} 行核对后的原文</span>
                    <input className="input" value={correction} maxLength={400} required disabled={busy}
                      onChange={(event) => setCorrection(event.target.value)} />
                  </label>
                  <div className="button-row">
                    <button type="submit" className="button primary" disabled={busy || !correction.trim()}>保存更正</button>
                    <button type="button" className="button" onClick={() => setLineToEdit(null)}>取消</button>
                  </div>
                </form> : null}
              </td>
              <td>{EYE_LABEL[quote.laterality] || '未知'}</td>
              <td>{quote.date || '未知'}</td>
              <td>{quote.numbers.length ? quote.numbers.map((number, i) => (
                <div key={i}>{number.value} {number.unit ||
                  (number.raw_unit ? `单位「${number.raw_unit}」待核对` : '单位缺失，待核对')}</div>
              )) : '未提取到数值'}</td>
            </tr>
          })}</tbody>
        </table>
      </div>
      {analysis.conflict ? <p className="error">眼别存在冲突，请核对原件；这些信息不会被合并判断。</p> : null}
      {analysis.missing.map((item) => <p className="muted small" key={item}>{item}</p>)}
      <p className="muted small">{analysis.note}</p>
    </details>
  )
}

function ReportComparison({ quotes, busy, onMessage }) {
  const [first, setFirst] = useState('')
  const [second, setSecond] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  if (new Set(quotes.map((quote) => quote.material_id)).size < 2) return null
  const earlier = quotes.find((quote) => quote.id === first)
  const later = quotes.find((quote) => quote.id === second)
  const canCompare = confirmed && earlier && later && earlier.material_id !== later.material_id
  const options = (placeholder) => (
    <>
      <option value="">{placeholder}</option>
      {quotes.map((quote) => <option key={quote.id} value={quote.id}>
        资料 {quote.material_id.slice(0, 8)} 第 {quote.line} 行 · {quote.text}
      </option>)}
    </>
  )
  return <details className="secondary">
    <summary>对照两份检查单的眼压读数</summary>
    <form className="secondary-body" onSubmit={async (event) => {
      event.preventDefault()
      if (!canCompare) return
      const location = ({ material_id, line }) => ({ material_id, line })
      const saved = await onMessage({
        material_comparison: { first: location(earlier), second: location(later), confirmed_comparable: true },
        client_message_id: newMessageId(),
      })
      if (saved) setConfirmed(false)
    }}>
      <label className="field">
        <span>较早的原文</span>
        <select className="input" value={first} disabled={busy}
          onChange={(event) => { setFirst(event.target.value); setConfirmed(false) }}>
          {options('选择较早的检查单')}
        </select>
      </label>
      <label className="field">
        <span>较晚的原文</span>
        <select className="input" value={second} disabled={busy}
          onChange={(event) => { setSecond(event.target.value); setConfirmed(false) }}>
          {options('选择较晚的检查单')}
        </select>
      </label>
      <label>
        <input type="checkbox" checked={confirmed} disabled={busy}
          onChange={(event) => setConfirmed(event.target.checked)} />
        我已核对同一人的同一只眼，检查方法、单位相同，且这两次记录可以对照。
      </label>
      <button className="button" type="submit" disabled={busy || !canCompare}>对照原文读数</button>
    </form>
  </details>
}

function cardDelivery(message, card) {
  if (!card) return 'reference'
  if (message.meta?.card_delivery) return message.meta.card_delivery
  if (['explanation', 'material_comparison'].includes(message.kind)) return 'reference'
  if (card.level === 'undetermined' && message.meta?.questions?.length) return 'pending'
  return message.kind === 'action_card' ? 'final' : 'reference'
}

const EMERGENCY_TEXT = '我有急症'
const ADVICE_TEXT = '给出建议'

export default function ConversationView({
  current, guide, onMessage, onUpload, error, busy, hidden, onReminder, showGuestScope,
  onSummary, onDelete, onPersonal
}) {
  const [text, setText] = useState('')
  const [material, setMaterial] = useState('')
  const [showMaterial, setShowMaterial] = useState(false)
  const [pendingText, setPendingText] = useState('')
  const [pendingReply, setPendingReply] = useState(null)
  const [summaryPreview, setSummaryPreview] = useState(null)
  const [emergencyOpen, setEmergencyOpen] = useState(false)
  const [dismissedEmergency, setDismissedEmergency] = useState(null)
  const [tools, setTools] = useState(null)
  const [savedSection, setSavedSection] = useState(null)
  // 首屏是「标题 + 输入框」的居中块；用户第一次点发送就立刻切成常规聊天
  // （标题消失、输入框移到底部），不等服务端回复。失败重试也留在聊天态。
  const [started, setStarted] = useState(false)
  const sending = useRef(false)
  const scroll = useRef(null)
  const newestTurn = useRef(null)
  const emergencyPanel = useRef(null)
  const toolsPanel = useRef(null)
  const summaryPanel = useRef(null)
  const input = useRef(null)
  const messages = current?.messages || []
  const restoredCard = messages.length === 0 ? current?.card : null
  const latest = messages.findLast((message) => message.role === 'assistant')
  const cards = new Map((current?.cards || []).map((card) => [card.card_id, card]))
  if (current?.card) cards.set(current.card.card_id, current.card)
  const assessmentTurn = messages.findLast((message) =>
    message.role === 'assistant' && cardDelivery(message, cards.get(message.card_id)) !== 'reference')
  const currentCard = cards.get(assessmentTurn?.card_id)
  const delivery = assessmentTurn && cardDelivery(assessmentTurn, currentCard)
  const question = delivery === 'pending'
    ? assessmentTurn.meta?.card_delivery ? assessmentTurn.meta.chat_question : assessmentTurn.meta?.questions?.[0]
    : null
  const reference = question ? assessmentTurn.id : undefined
  const showEmergency = current?.card?.level !== 'emergency' && (emergencyOpen
    || (latest?.kind === 'emergency_intake' && latest.id !== dismissedEmergency))
  const showWelcome = !messages.length && !current?.attachments?.length && !restoredCard && !showEmergency && !started
  const checks = new Map(messages.filter((message) => message.role === 'assistant')
    .flatMap((message) => (message.meta?.material_checks || [])
      .map((check) => [`${check.material_id}:${check.line}`, check])))
  const comparableQuotes = messages.flatMap(({ meta }) => (meta?.material_analysis?.quotes || []).flatMap((quote) => {
    const material_id = meta.material_id
    const id = `${material_id}:${quote.line}`
    if (!meta.material_analysis.conflict && quote.metric === 'eye_pressure' && quote.method && quote.date
        && quote.numbers?.length === 1 && quote.numbers[0].unit && checks.get(id)?.status === 'correct') {
      return [{ ...quote, id, material_id }]
    }
    return []
  }))

  const send = async (payload, outgoing = '') => {
    if (busy || sending.current) return false
    sending.current = true
    setStarted(true)
    setPendingText(outgoing)
    setPendingReply({ text: '', advice: null, phase: null })
    try {
      return await onMessage({ ...payload, client_message_id: payload.client_message_id || newMessageId() }, (event) => {
        if (event.type === 'progress') setPendingReply((reply) => ({ ...reply, phase: event.phase }))
        if (event.type === 'delta') setPendingReply((reply) => ({ ...reply, text: reply.text + event.text }))
        if (event.type === 'advice') setPendingReply((reply) => ({ ...reply, advice: { ...reply.advice, ...event.data } }))
      })
    } finally {
      sending.current = false
      setPendingText('')
      setPendingReply(null)
    }
  }

  const sendText = (value) => send({ text: value, reply_to: reference }, value)
  const openEmergency = () => {
    setTools(null)
    setDismissedEmergency(null)
    setEmergencyOpen(true)
    void sendText(EMERGENCY_TEXT)
  }

  useLayoutEffect(() => {
    if (hidden || !scroll.current) return
    if (showEmergency) {
      emergencyPanel.current?.scrollIntoView({ block: 'start' })
    } else if (pendingReply) {
      scroll.current.scrollTop = scroll.current.scrollHeight
    } else if (tools) {
      toolsPanel.current?.scrollIntoView({ block: 'start' })
    } else if (newestTurn.current) {
      const urgentTurn = latest && cards.get(latest.card_id)?.level === 'emergency'
      newestTurn.current.scrollIntoView({ block: urgentTurn ? 'start' : 'nearest' })
    }
  }, [messages.at(-1)?.id, pendingReply, showEmergency, tools, hidden])

  useLayoutEffect(() => {
    summaryPanel.current?.scrollIntoView({ block: 'nearest' })
  }, [summaryPreview?.messageId])

  const submit = async (requestAdvice = false) => {
    const message = text.trim()
    const report = material.trim()
    if (!requestAdvice && !message && !report) return
    const asksEmergency = !report && ['我有急症', '我可能有急症', '我感觉有急症'].includes(message.replace(/[。！!？? ]+$/, ''))
    if (asksEmergency) {
      setEmergencyOpen(true)
      setDismissedEmergency(null)
    }
    const outgoing = [message || (report ? '粘贴了一份检查单' : ''), requestAdvice ? ADVICE_TEXT : '']
      .filter(Boolean).join('\n')
    const ok = await send({
      text: message, material_text: report, reply_to: reference, finish_assessment: requestAdvice,
    }, outgoing)
    if (ok) {
      setText('')
      setMaterial('')
      setShowMaterial(false)
      if (!asksEmergency) setEmergencyOpen(false)
    }
  }

  const submitEmergency = async ({ flags }) => {
    const title = guide.guide.find((item) => item.flag === flags[0])?.title
    if (await send({ flags }, title)) {
      setEmergencyOpen(false)
      setDismissedEmergency(latest?.id)
    }
  }

  const openMaterial = () => {
    setShowMaterial(true)
    setTools(null)
  }

  useEffect(() => {
    if (showMaterial) input.current?.focus()
  }, [showMaterial])

  const saveSummary = async (previewId, messageId) => {
    if (busy || sending.current) return
    setSavedSection(null)
    setSummaryPreview({ messageId: previewId, data: null })
    const saved = await onSummary(messageId, (event) => {
      if (event.type === 'summary') setSummaryPreview((preview) => ({ ...preview, data: { ...preview.data, ...event.data } }))
    })
    if (saved) {
      setTools(null)
      setSavedSection('summaries')
    } else {
      setSummaryPreview(null)
    }
  }

  const saveReminder = async (payload) => {
    if (await onReminder(payload)) {
      setTools(null)
      setSavedSection('reminders')
      return true
    }
    return false
  }

  const renderAdvice = (card, messageId) => {
    const previewId = messageId || card.card_id
    return <>
      <ActionCardView card={card} rulesVersion={guide?.rules_version} busy={busy}
        onSummary={() => saveSummary(previewId, messageId)} onReminder={() => setTools('reminder')} />
      {summaryPreview?.messageId === previewId ? <div className="chat-summary" ref={summaryPanel}>
        {summaryPreview.data ? <pre className="message-text" aria-live="off">
          {formatSummary(summaryPreview.data, { partial: true })}
        </pre> : <p role="status">正在生成摘要…</p>}
      </div> : null}
    </>
  }

  // 输入框只挂载一处：首屏紧跟标题，进入对话后移到底部 footer。
  // 写成函数，保证两处是各自独立的 element，切换位置时干净地卸载/重挂。
  const composerBlock = () => (
    <form className="chat-composer" onSubmit={(event) => { event.preventDefault(); void submit() }}
      aria-label="发送消息" aria-busy={busy || Boolean(pendingReply)}>
      {showMaterial ? <label className="field chat-material-input">
        <span className="field-label">检查单原文</span>
        <textarea ref={input} className="input" rows={3} maxLength={4000} value={material}
          onChange={(event) => setMaterial(event.target.value)} disabled={busy}
          placeholder="粘贴检查结论，先去掉姓名、证件号等个人信息" />
      </label> : null}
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
            <button type="button" className="chat-chip" onClick={openEmergency}><span>{EMERGENCY_TEXT}</span></button>
          </div>
          <div className="chat-input-actions">
            <AttachmentPicker busy={busy} onUpload={onUpload} />
            <button type="submit" className="chat-send" aria-label="发送" title="发送"
              disabled={busy || Boolean(pendingText) || (!text.trim() && !material.trim())}>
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
      {error ? <p className="error chat-error" role="alert">{error}</p> : null}
    </form>
  )

  return (
    <section className={showWelcome ? 'chat chat-start' : 'chat'} aria-label="眼科健康助手" hidden={hidden}>
      {showWelcome ? null : (
        <header className="chat-heading">
          <div className="chat-heading-title">
            <h1 title={current?.session?.title}>{current?.session?.title || 'AI 眼科健康助手'}</h1>
            {showGuestScope ? <span className="small">本机访客对话</span> : null}
          </div>
          {current?.session ? <button type="button" className="link-button"
            aria-expanded={Boolean(tools)} onClick={() => setTools(tools ? null : 'records')}>管理本次对话</button> : null}
        </header>
      )}

      <div className="chat-scroll" ref={scroll} tabIndex={0} role="region" aria-label="本次对话">
        <div className="chat-scroll-content">
          <ol className="message-list" role="log" aria-label="对话消息" aria-live="polite" aria-relevant="additions">
            {restoredCard ? <li className="message message-assistant">
              <span className="visually-hidden">AI 眼科助手</span>
              <div className="chat-bubble">{renderAdvice(restoredCard)}</div>
            </li> : null}
            {showWelcome ? <PatientHome /> : null}
            {messages.map((message) => {
              const card = cards.get(message.card_id)
              const displaysAdvice = message.role === 'assistant' && cardDelivery(message, card) === 'final'
              const activeQuestion = message.id === assessmentTurn?.id ? question : null
              const newest = message.id === messages.at(-1)?.id
              const messageText = !message.meta?.card_delivery && activeQuestion && message.kind === 'question'
                ? activeQuestion.question : message.text
              const attachments = (
                <>
                  {message.meta?.material_comparison ? <ul className="basis-list">
                    {message.meta.material_comparison.excerpts.map((item) => <li key={item.material_id}>
                      资料 {item.material_id.slice(0, 8)} 第 {item.line} 行 · {item.text}
                    </li>)}
                  </ul> : null}
                  <MaterialAnalysis analysis={message.meta?.material_analysis} materialId={message.meta?.material_id}
                    checks={checks} onMessage={send} busy={busy} />
                </>
              )
              const emergencyCard = card?.level === 'emergency'
              return (
                <li className={`message message-${message.role}`}
                  ref={newest ? newestTurn : undefined} key={message.id}>
                  <span className="visually-hidden">{message.role === 'user' ? '患者' : 'AI 眼科助手'}</span>
                  <div className="chat-bubble">
                    {messageText ? <p className="message-text">{messageText}</p> : null}
                    {message.status === 'failed' ? <div>
                      <p className="error">本条消息处理失败。</p>
                      {message.meta?.input ? <button type="button" className="chat-chip" disabled={busy}
                        onClick={() => send(message.meta.input, message.text)}>重试</button> : null}
                    </div> : null}
                    {activeQuestion ? <FollowUpForm question={activeQuestion} showQuestion={!messageText.endsWith(activeQuestion.question)}
                      onAnswer={(payload) => send({ ...payload, reply_to: reference },
                        payload.text || ({ yes: '有', no: '没有', unknown: '不清楚' })[payload.answers[activeQuestion.key]])}
                      busy={busy} /> : null}
                    {message.meta?.sources?.map((source) => <p className="small" key={source.url}>
                      <a href={source.url} target="_blank" rel="noreferrer">{source.label}</a>
                    </p>)}
                    {displaysAdvice ? renderAdvice(card, message.id) : null}
                    {emergencyCard ? ((message.meta?.material_analysis || message.meta?.material_comparison) ?
                      <details className="secondary">
                        <summary>查看随消息提交的检查资料</summary>
                        {attachments}
                      </details> : null) : attachments}
                  </div>
                </li>
              )
            })}
            {pendingText ? <li className="message message-user">
              <span className="visually-hidden">患者</span>
              <div className="chat-bubble"><p className="message-text">{pendingText}</p></div>
            </li> : null}
            {showEmergency ? <li className="message message-assistant message-emergency-options" ref={emergencyPanel}>
              <div className="chat-bubble">
                <EmergencyForm guide={guide} onSubmit={submitEmergency} busy={busy || Boolean(pendingText)}
                  onCancel={() => { setEmergencyOpen(false); setDismissedEmergency(latest?.id) }} />
              </div>
            </li> : null}
            {pendingReply ? <li className="message message-assistant" aria-live="off">
              <span className="visually-hidden">AI 眼科助手</span>
              <div className="chat-bubble">
                {pendingReply.text ? <p className="message-text">{pendingReply.text}</p>
                  : <span className="chat-pending" role="status" aria-live="polite">
                    <span className="spinner" aria-hidden="true" />
                    {pendingReply.phase === 'reviewing' ? '正在核对回复…' :
                      pendingReply.phase === 'generating' ? '正在生成回复…' : '正在分析你的问题…'}
                  </span>}
                {pendingReply.advice ? <ActionCardView card={pendingReply.advice} readOnly /> : null}
              </div>
            </li> : null}
          </ol>
          {current?.attachments?.length ? <details className="chat-attachments" open>
            <summary>已上传附件（{current.attachments.length}）</summary>
            <ul>{current.attachments.map((file) =>
              <li key={file.attachment_id}>{file.file_name}</li>)}</ul>
          </details> : null}
          {showWelcome ? <div className="chat-start-composer">{composerBlock()}</div> : null}
          {current?.card?.level !== 'emergency' ? <ReportComparison quotes={comparableQuotes}
            busy={busy} onMessage={send} /> : null}
          {tools && current?.session ? <div ref={toolsPanel}>
            {tools === 'records' ? <button type="button" className="link-button"
              onClick={openMaterial} disabled={busy}>粘贴检查单原文</button> : null}
            <SessionPanel current={current} busy={busy} mode={tools}
              onClose={() => setTools(null)} onReminder={saveReminder} onOpenReminder={() => setTools('reminder')}
              onDelete={onDelete} />
          </div> : null}
        </div>
      </div>

      <footer className="chat-footer">
        {!showWelcome && savedSection ? <div className="chat-save-feedback">
          <span role="status">{savedSection === 'summaries' ? '摘要已保存' : '提醒已保存'}</span>
          <button type="button" className="link-button" onClick={() => {
            onPersonal(savedSection)
            setSavedSection(null)
          }}>查看</button>
        </div> : null}
        {showWelcome ? null : composerBlock()}
        <p className="chat-disclosure">回复由 AI 生成，仅供健康信息与就医准备。</p>
      </footer>
    </section>
  )
}
