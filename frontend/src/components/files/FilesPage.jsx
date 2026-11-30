// 文件与附件：上传 → 读取原文/识别结果 → 逐项确认 → 进入问询。
// 不做诊断、不自动填检查值、不改分级；未确认的行不会被静默使用。
// 后端 OCR 当前是占位实现（空行 + needs_confirmation），页面如实显示「尚未识别」。

import { useEffect, useRef, useState } from 'react'

import {
  confirmAttachment, createSession, deleteAttachment, fetchAttachment,
  retryAttachment, uploadAttachment,
} from '../../api.js'
import { HOME_PATH } from '../../routes.js'
import ToolDialog from '../ToolDialog.jsx'
import { failureText } from '../toolFailure.js'
import {
  confirmLines, confirmProgress, confirmationText, fileError, hasRecognition, issueText, statusLabel,
} from './fileText.js'

const LINE = (page, line) => `${page}:${line}`

export default function FilesPage({ onNavigate }) {
  const [sessionId, setSessionId] = useState('')
  const [file, setFile] = useState(null)
  const [progress, setProgress] = useState(0)
  const [attachment, setAttachment] = useState(null)
  const [result, setResult] = useState(null)
  const [confirmed, setConfirmed] = useState({})
  const [confirmResult, setConfirmResult] = useState(null)
  const [editor, setEditor] = useState(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [hint, setHint] = useState('')
  const sequence = useRef(0)
  const alive = useRef(true)

  // 轮询可能长达七八秒：离开页面后不要再发请求，也不要往已卸载的组件写状态。
  useEffect(() => () => { alive.current = false }, [])

  function openEditor(next) {
    setError('')
    setHint('')
    setEditor(next)
  }

  async function poll(attachmentId) {
    const mine = ++sequence.current
    const settled = (data) => !alive.current || mine !== sequence.current || data.status !== 'processing'
    for (let attempt = 0; attempt < 12; attempt += 1) {
      const data = await fetchAttachment(attachmentId)
      if (settled(data)) {
        if (alive.current && mine === sequence.current) setResult(data)
        return data
      }
      setResult(data)
      await new Promise((resolve) => setTimeout(resolve, 600))
    }
    const last = await fetchAttachment(attachmentId)
    if (!alive.current || mine !== sequence.current) return last
    setResult(last)
    setHint('识别仍在后台处理：可以稍后点「重新识别」，或刷新页面查看结果。')
    return last
  }

  async function upload(event) {
    event?.preventDefault()
    const problem = fileError(file)
    if (problem) {
      setError(problem)
      return
    }
    if (!sessionId.trim()) {
      setError('请先新建或填写一个问询会话。')
      return
    }
    sequence.current += 1
    setBusy('upload')
    setError('')
    setHint('')
    setAttachment(null)
    setResult(null)
    setConfirmResult(null)
    setConfirmed({})
    setProgress(0)
    try {
      const uploaded = await uploadAttachment(sessionId.trim(), file, setProgress)
      setAttachment(uploaded)
      setEditor(null)
      setHint('文件已接收，正在抽取文字…')
      await poll(uploaded.attachment_id)
    } catch (failure) {
      setError(failureText(failure))
    } finally {
      setBusy('')
    }
  }

  async function newSession() {
    setBusy('session')
    setError('')
    try {
      const data = await createSession('上传资料的问询')
      const id = data.session?.session_id || ''
      setSessionId(id)
      setHint('已新建问询会话，可在同一会话里继续上传。')
    } catch (failure) {
      setError(failureText(failure))
    } finally {
      setBusy('')
    }
  }

  async function retry() {
    if (!attachment) return
    setBusy('retry')
    setError('')
    setHint('')
    setConfirmResult(null)
    setConfirmed({})
    try {
      const data = await retryAttachment(attachment.attachment_id, 'ocr')
      setHint(`已按原文件重新识别（第 ${data.attempt} 次），原文保留。`)
      await poll(attachment.attachment_id)
    } catch (failure) {
      setError(failureText(failure))
    } finally {
      setBusy('')
    }
  }

  async function saveConfirmation() {
    if (!attachment || !result) return
    const rows = []
    ;(result.pages || []).forEach((page) => {
      splitLines(page.original_text).forEach((entry) => {
        const text = confirmed[LINE(page.page, entry.line)]
        if (text && text.trim()) {
          rows.push({ page: page.page, line: entry.line, confirmed_text: text.trim() })
        }
      })
    })
    const state = confirmProgress(result.pages, rows)
    if (!state.complete) {
      setError(`还有 ${state.pending} 行未确认（${unconfirmedText(result.pages, confirmed)}）。未确认的文字不会进入问询。`)
      return
    }
    setBusy('confirm')
    setError('')
    setHint('')
    try {
      const data = await confirmAttachment(attachment.attachment_id, rows)
      setConfirmResult(data)
      setEditor(null)
      setHint('逐项确认已完成。以下文字由你自行决定如何使用。')
    } catch (failure) {
      setError(failureText(failure))
    } finally {
      setBusy('')
    }
  }

  async function remove() {
    if (!attachment || editor !== 'delete') return
    setBusy('delete')
    setError('')
    try {
      await deleteAttachment(attachment.attachment_id)
      sequence.current += 1
      // 原文、识别结果与确认记录一起从界面消失。
      setAttachment(null)
      setResult(null)
      setConfirmed({})
      setConfirmResult(null)
      setFile(null)
      setProgress(0)
      setEditor(null)
      setHint('附件及其原文、识别结果、确认记录已删除，不可恢复。')
    } catch (failure) {
      setError(failureText(failure))
    } finally {
      setBusy('')
    }
  }

  const progressState = result ? confirmProgress(result.pages,
    Object.entries(confirmed).filter(([, text]) => text && text.trim()).map(([key]) => key)) : null
  const closeEditor = () => setEditor(null)
  const errorMessage = error ? <p className="tool-error" role="alert">{error}</p> : null
  const statusMessage = hint ? <p className="tool-note" role="status">{hint}</p> : null

  return (
    <main className="tool-page files-page">
      <header className="tool-header">
        <h1>文件与附件</h1>
        <p>上传检查单或复查记录，逐页核对原文与机器识别文字，再决定带什么去问询。</p>
        <p className="tool-note">本页不做诊断，数值由你逐项核对。机器识别，需人工核对；未确认的文字不会进入问询评估。</p>
        <div className="ext-emergency">
          <span>可以在聊天中上传附件，请助手读取并整理。</span>
          <a className="button tool-secondary" href={HOME_PATH} onClick={onNavigate}>打开在线聊天</a>
        </div>
      </header>

      {editor ? null : errorMessage}
      {editor ? null : statusMessage}

      <div className="tool-actions">
        <button type="button" className="button" aria-haspopup="dialog" disabled={Boolean(busy)}
          onClick={() => openEditor('upload')}>上传附件</button>
      </div>

      {editor === 'upload' ? (
        <ToolDialog title="上传附件" busy={busy} onClose={closeEditor} compact
          help="系统会按文件实际内容校验类型。上传完成后，可以打开「核对识别文字」对照原文。">
          <form className="tool-form" onSubmit={upload}>
            <fieldset className="tool-form-fields" disabled={Boolean(busy)}>
              <label>问询会话 ID
                <div className="tool-actions">
                  <input value={sessionId} maxLength={80} required
                    onChange={(event) => setSessionId(event.target.value)} />
                  <button type="button" className="button tool-secondary" onClick={newSession}>新建本机会话</button>
                </div>
              </label>
              <label>资料文件
                <input type="file" accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
                  onChange={(event) => {
                    setFile(event.target.files?.[0] || null)
                    setError('')
                  }} />
                <span className="tool-note">PDF、JPEG、PNG，最大 10 MiB，PDF 最多 30 页。</span>
              </label>
              {file ? <p className="tool-note">已选择：{file.name}（{(file.size / 1024 / 1024).toFixed(2)} MiB）</p> : null}
              {busy === 'upload' ? (
                <p className="tool-note" role="status">正在上传：{progress}%</p>
              ) : null}
              <button className="button" type="submit">
                {busy === 'upload' ? '正在上传…' : '上传并抽取文字'}
              </button>
            </fieldset>
          </form>
          {errorMessage}
          {statusMessage}
        </ToolDialog>
      ) : null}

      {attachment ? (
        <section className="ext-block" aria-labelledby="files-result-title">
          <div className="tool-heading-row">
            <h2 id="files-result-title">识别结果</h2>
            <span className="ext-state">{result ? statusLabel(result.status) : '正在抽取'}</span>
          </div>
          <p className="tool-note">
            附件 {attachment.attachment_id} · {attachment.file_name} · {attachment.page_count} 页 ·
            自动清理日期 {attachment.retention_until}
          </p>
          <p className="tool-note">{attachment.notice}</p>

          {!result ? <p className="tool-note">正在读取处理结果…</p> : null}

          {result && result.status === 'failed' ? (
            <div className="ext-notice">
              <p>{issueText('extraction_failed')}原文已保留，可重试。</p>
              <button type="button" className="button tool-secondary" disabled={Boolean(busy)} onClick={retry}>重试识别</button>
            </div>
          ) : null}

          {result && !hasRecognition(result.pages) ? (
            <div className="ext-notice">
              <p>{issueText('no_text')}。占位识别器尚未返回文字，请勿把下方空白当作已识别内容。</p>
              <button type="button" className="button tool-secondary" disabled={Boolean(busy)} onClick={retry}>重新识别</button>
            </div>
          ) : null}

          {result?.pages?.length ? (
            <div className="tool-actions">
              <button type="button" className="button" aria-haspopup="dialog" disabled={Boolean(busy)}
                onClick={() => openEditor('review')}>核对识别文字</button>
              <span className="tool-note">已确认 {progressState.done} / {progressState.total} 行</span>
            </div>
          ) : null}
          {editor === 'review' && result ? (
            <ToolDialog title="核对识别文字" busy={busy} onClose={closeEditor}
              help="逐行对照原文，填写你确认后的文字。系统不会自动填写检查数值。">
              <div className="ext-two-col">
                <section aria-labelledby="files-original-title">
                  <h3 id="files-original-title">原文（不改写）</h3>
                  {(result.pages || []).map((page) => (
                    <div key={page.page} className="ext-fact">
                      <p className="tool-note">第 {page.page} 页
                        {page.issue_code ? ` · ${issueText(page.issue_code)}` : ''}</p>
                      <pre className="tool-original">{page.original_text || '（本页暂无原文）'}</pre>
                    </div>
                  ))}
                </section>
                <section aria-labelledby="files-recognized-title">
                  <h3 id="files-recognized-title">机器识别（需人工核对）</h3>
                  {(result.pages || []).map((page) => (
                    <div key={page.page} className="ext-fact">
                      <p className="tool-note">第 {page.page} 页</p>
                      <pre className="tool-original">
                        {page.recognized_text && page.recognized_text.trim()
                          ? page.recognized_text : '（尚未识别到文字，请等待或重试）'}
                      </pre>
                    </div>
                  ))}
                </section>
              </div>

              <section className="ext-block" aria-labelledby="files-confirm-title">
                <h3 id="files-confirm-title">逐项确认</h3>
                <p className="tool-note">
                  未确认的文字不会进入问询。原文里的空行没有可核对的文字，不需要确认。
                </p>
                <p className="tool-note" role="status">
                  已确认 {progressState.done} / {progressState.total} 行
                  {progressState.pending ? ` · 未确认：${unconfirmedText(result.pages, confirmed)}` : ' · 全部已确认'}
                </p>
                <fieldset className="tool-form-fields" disabled={Boolean(busy)}>
                  {(result.pages || []).map((page) => {
                    const lines = splitLines(page.original_text)
                      .filter((entry) => entry.text.trim())
                    return (
                      <fieldset className="ext-item" key={page.page}>
                        <legend>第 {page.page} 页</legend>
                        {lines.length ? lines.map((entry) => {
                          const key = LINE(page.page, entry.line)
                          return (
                            <label className="ext-confirm-line" key={key}>
                              <span>第 {entry.line} 行原文：{entry.text}</span>
                              <input value={confirmed[key] || ''} maxLength={500}
                                placeholder="逐行核对后填写你确认的文字"
                                onChange={(event) => setConfirmed((previous) => ({
                                  ...previous, [key]: event.target.value,
                                }))} />
                            </label>
                          )
                        }) : <p className="tool-note">本页没有可核对的原文。</p>}
                      </fieldset>
                    )
                  })}
                  <button type="button" className="button" disabled={!progressState.total}
                    onClick={saveConfirmation}>
                    {busy === 'confirm' ? '正在保存确认…' : '逐项确认并生成可带走文字'}
                  </button>
                </fieldset>
              </section>
              {errorMessage}
            </ToolDialog>
          ) : null}

          {confirmResult ? (
            <section className="ext-block" aria-labelledby="files-confirmed-title">
              <h3 id="files-confirmed-title">已核对文字</h3>
              <p className="tool-note">{confirmResult.usage_note} {confirmResult.notice}</p>
              <label>可复制内容（只含你确认过的行）
                <textarea readOnly rows={5} value={confirmationText(confirmResult.confirmed_lines)} />
              </label>
            </section>
          ) : null}

          <section className="ext-block ext-delete" aria-labelledby="files-delete-title">
            <h3 id="files-delete-title">删除附件</h3>
            <button type="button" className="button tool-secondary" aria-haspopup="dialog" disabled={Boolean(busy)}
              onClick={() => openEditor('delete')}>删除这份附件</button>
            {editor === 'delete' ? (
              <ToolDialog title="确认删除附件" busy={busy} onClose={closeEditor} compact>
                <p>确认删除？删除后原文、识别结果与确认记录一起消失，立即生效且不可恢复。</p>
                <div className="tool-actions">
                  <button type="button" className="button" disabled={Boolean(busy)} onClick={remove}>
                    {busy === 'delete' ? '正在删除…' : '确认删除'}</button>
                </div>
                {errorMessage}
              </ToolDialog>
            ) : null}
          </section>
        </section>
      ) : null}
    </main>
  )
}

function unconfirmedText(pages, confirmed) {
  return confirmLines(pages)
    .filter((entry) => !(confirmed[LINE(entry.page, entry.line)] || '').trim())
    .map((entry) => `第 ${entry.page} 页第 ${entry.line} 行`)
    .join('、') || '无'
}
