import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'

import { archiveTransport, enableSelfArchive, fetchArchiveAvailability, fetchArchiveMembers, getToken } from '../../api.js'
import { GROWTH_PATH } from '../../routes.js'
import ToolDialog from '../ToolDialog.jsx'
import ArchiveForm from './ArchiveForm.jsx'
import { ArchiveComparisonView, ArchivePrintPreview, ArchiveRecordView } from './ArchiveViews.jsx'
import { makeSampleTransport, REVIEWS, SAMPLE_MEMBER, SOURCES, localTime, selectedProject } from './archiveData.js'

import './archive.css'

const DATE_STATUSES = ['dated', 'pending']

function ConsentForm({ member, version, title, onEnabled, onRefresh, onClose }) {
  const [nickname, setNickname] = useState(member.nickname)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const busy = useRef(false)
  async function save(event) {
    event.preventDefault()
    if (busy.current) return
    busy.current = true
    setSaving(true)
    setError('')
    try {
      const result = await enableSelfArchive({ nickname, consent: true, consent_version: version })
      onEnabled(result.member)
    } catch (failure) {
      setError(failure.message)
      if (failure.status === 409) onRefresh()
    } finally {
      busy.current = false
      setSaving(false)
    }
  }
  return (
    <ToolDialog title={title} busy={saving} onClose={onClose} compact
      help={`同意说明版本 ${version}。`}>
      <form className="tool-form archive-form" onSubmit={save}>
        <p>为便于跨设备查看、对照和打印，档案在当前账号下保存你提交的称呼、检查原文和整理后的读数。可在时间线逐条删除检查记录。已打印或另存的副本由你自行保管。</p>
        <fieldset className="tool-form-fields" disabled={saving}>
          <label>档案称呼
            <input value={nickname} onChange={(event) => setNickname(event.target.value)} maxLength={24} required />
          </label>
          <label className="tool-check">
            <input type="checkbox" required key={version} />我已阅读并同意为上述目的保存本人检查资料
          </label>
          {error ? <p className="tool-error" role="alert">{error}</p> : null}
          <button className="button" type="submit" disabled={saving}>{saving ? '正在保存…' : '确认并启用'}</button>
        </fieldset>
      </form>
    </ToolDialog>
  )
}

function TimelineSection({ status, page, busy, selected, onSelect, onDetail, onMore }) {
  const heading = useId()
  const dated = status === 'dated'
  return (
    <section className="archive-timeline" aria-labelledby={heading}>
      <h2 id={heading}>{dated ? '检查时间线' : '日期待核对'}</h2>
      {!page ? <p className="tool-note">正在读取…</p> : null}
      {page?.items.length === 0 ? <p className="tool-note">{dated ? '还没有已注明检查日期的记录。' : '没有日期待核对的记录。'}</p> : null}
      {page?.items.length ? (
        <ul className="archive-timeline-list">
          {page.items.map((item) => {
            const title = selectedProject(item)
            const selectedItem = selected.includes(item.id)
            return (
              <li key={item.id}>
                <div>
                  <button type="button" className="archive-record-link" onClick={() => onDetail(item.id)} disabled={busy}>
                    <strong>{title}</strong> <span>{item.exam_date ?? '日期待核对'}</span>
                  </button>
                  <p className="archive-timeline-meta">{item.source_name || SOURCES[item.source_type]} · {REVIEWS[item.review]}</p>
                  <p className="tool-note">录入 {localTime(item.created_at)}</p>
                </div>
                <label className="tool-check">
                  <input type="checkbox" aria-label={`选择${title} ${item.exam_date ?? '日期待核对'} ${item.source_name || SOURCES[item.source_type]}`}
                    checked={selectedItem} onChange={() => onSelect(item.id)} disabled={busy || (!selectedItem && selected.length >= 100)} />
                  选择
                </label>
              </li>
            )
          })}
        </ul>
      ) : null}
      {page?.next_cursor ? (
        <button type="button" className="button tool-secondary" onClick={() => onMore(status, page.next_cursor)} disabled={busy}>载入更多</button>
      ) : null}
    </section>
  )
}

function DetailPanel({ detail, canWrite, busy, onEdit, onDelete, onClose }) {
  const { record, history } = detail
  const [confirming, setConfirming] = useState(false)
  const panelClass = record.data.project === 'eye_pressure' ? 'archive-panel archive-panel--eye-pressure' : 'archive-panel'
  return (
    <section className={panelClass}>
      <div className="tool-heading-row">
        <h2>{selectedProject(record.data)}记录</h2>
        <button type="button" className="button tool-secondary" onClick={onClose} disabled={busy}>关闭详情</button>
      </div>
      <ArchiveRecordView record={record} />
      {history.length ? (
        <details className="archive-history">
          <summary>查看更正前的内容（{history.length} 个版本）</summary>
          {history.map((version) => (
            <section key={version.revision} className="archive-version">
              <h3>版本 {version.revision}</h3>
              <ArchiveRecordView record={version} />
            </section>
          ))}
        </details>
      ) : null}
      {confirming ? (
        <div className="archive-version">
          <p>删除后，检查及其历史版本将从档案和打印候选中移除。</p>
          <div className="tool-actions">
            <button type="button" className="button" onClick={() => onDelete(record.id)} disabled={busy}>确认删除</button>
            <button type="button" className="button tool-secondary" onClick={() => setConfirming(false)} disabled={busy}>取消删除</button>
          </div>
        </div>
      ) : (
        <div className="tool-actions">
          {canWrite ? <button type="button" className="button" aria-haspopup="dialog"
            onClick={() => onEdit(record)} disabled={busy}>更正</button> : null}
          <button type="button" className="button tool-secondary" onClick={() => setConfirming(true)} disabled={busy}>删除这条记录</button>
        </div>
      )}
    </section>
  )
}

function ArchiveWorkspace({ member, transport, sample, token, canWrite, onRefreshMembers }) {
  const [pages, setPages] = useState({})
  const [reload, setReload] = useState(0)
  const [selected, setSelected] = useState([])
  const [view, setView] = useState(null)
  const [editor, setEditor] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const operation = useRef(false)
  const mounted = useRef(false)
  const viewArea = useRef(null)
  const current = useCallback(() => mounted.current && (sample || getToken() === token), [sample, token])

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  const handleMissing = useCallback(() => {
    setView(null)
    setEditor(null)
    setSelected([])
    setPages({})
    if (!sample) onRefreshMembers()
  }, [sample, onRefreshMembers])

  useEffect(() => {
    let active = true
    Promise.all(DATE_STATUSES.map((status) => transport.timeline(status))).then(([dated, pending]) => {
      if (active && current()) setPages({ dated, pending })
    }).catch((failure) => {
      if (!active || !current()) return
      if (failure.status === 404) handleMissing()
      setError(failure.message)
      setPages(Object.fromEntries(DATE_STATUSES.map((status) => [status, { items: [], next_cursor: null }])))
    })
    return () => { active = false }
  }, [current, handleMissing, reload, transport])

  useEffect(() => {
    if (view) viewArea.current?.focus({ preventScroll: true })
  }, [view?.kind])

  function refresh() {
    setPages({})
    setReload((value) => value + 1)
  }

  async function run(task, { form = false } = {}) {
    if (operation.current || !current()) return
    operation.current = true
    setBusy(true)
    setError('')
    setNotice('')
    try {
      await task()
    } catch (failure) {
      if (!current()) return
      if (failure.status === 404) {
        handleMissing()
        refresh()
      }
      if (form && failure.status !== 404) throw failure
      setError(failure.message)
    } finally {
      operation.current = false
      if (current()) setBusy(false)
    }
  }

  const nextPage = (status, cursor) => run(async () => {
    const result = await transport.timeline(status, cursor)
    if (current()) setPages((previous) => ({
      ...previous,
      [status]: { ...result, items: [...(previous[status]?.items ?? []).filter((item) => !result.items.some(({ id }) => id === item.id)), ...result.items] },
    }))
  })

  const showDetail = (id) => run(async () => {
    const detail = await transport.detail(id)
    if (current()) setView({ kind: 'detail', detail })
  })

  const save = (id, form) => run(async () => {
    const { record } = await transport.save(id, form)
    if (!current()) return
    setEditor(null)
    if (view?.kind === 'detail' && view.detail.record.id === id) setView(null)
    setNotice(`已${id ? '更正' : '保存'}${selectedProject(record.data)}记录。`)
    refresh()
  }, { form: true })

  const remove = (id) => run(async () => {
    await transport.remove(id)
    if (!current()) return
    setSelected((items) => items.filter((item) => item !== id))
    setView(null)
    setNotice('已删除这条记录。')
    refresh()
  })

  const showComparison = () => run(async () => {
    const comparison = await transport.compare(selected)
    if (current()) setView({ kind: 'compare', comparison })
  })

  const showPreview = () => run(async () => {
    const preview = await transport.print(selected)
    if (current()) setView({ kind: 'preview', preview })
  })

  const print = () => run(async () => {
    const latest = await transport.print(view.preview.records.map(({ id }) => id))
    if (!current()) return
    if (JSON.stringify(latest) !== JSON.stringify(view.preview)) {
      setView({ kind: 'preview', preview: latest })
      setNotice('所选记录已更新。请先核对新版打印预览。')
      return
    }
    window.print()
  })

  const closeEditor = () => setEditor(null)

  return (
    <>
      {notice ? <p role="status" className="tool-no-print archive-status">{notice}</p> : null}
      {error ? (
        <div className="tool-no-print tool-actions">
          <p role="alert" className="tool-error">{error}</p>
          <button type="button" className="button tool-secondary" disabled={busy} onClick={() => { setError(''); refresh() }}>重新读取时间线</button>
        </div>
      ) : null}
      {view?.kind === 'preview' ? (
        <ArchivePrintPreview preview={view.preview} sample={sample} busy={busy} onPrint={print} onClose={() => setView(null)} />
      ) : null}
      {editor && canWrite ? (
        <ToolDialog title={editor.record ? '更正检查记录' : '添加检查记录'} busy={busy} onClose={closeEditor}
          help="无法核实检查日期时可先保存原文，之后再核对日期。">
          <ArchiveForm key={editor.record?.id ?? 'new'} record={editor.record} busy={busy} onSave={save}
            onReadLatest={async (id) => {
              try {
                const latest = await transport.detail(id)
                return current() ? latest : null
              } catch (failure) {
                if (current() && failure.status === 404) { handleMissing(); refresh() }
                throw failure
              }
            }} onCancel={closeEditor} />
        </ToolDialog>
      ) : null}
      {view?.kind === 'detail' || view?.kind === 'compare' ? (
        <div className="tool-no-print" ref={viewArea} tabIndex={-1}>
          {view.kind === 'detail' ? (
            <DetailPanel key={view.detail.record.id} detail={view.detail} canWrite={canWrite} busy={busy}
              onEdit={(record) => setEditor({ record })} onDelete={remove} onClose={() => setView(null)} />
          ) : <ArchiveComparisonView comparison={view.comparison} onClose={() => setView(null)} />}
        </div>
      ) : null}
      {!view || view.kind === 'detail' || view.kind === 'compare' ? (
        <div className="tool-no-print archive-records">
          <div className="archive-selection">
            <div className="tool-actions" aria-label={`${member.nickname}的检查操作`}>
              {canWrite ? <button type="button" className="button" aria-haspopup="dialog" disabled={busy}
                onClick={() => setEditor({ record: null })}>添加检查记录</button> : null}
              <button type="button" className="button tool-secondary" disabled={busy || selected.length !== 2} onClick={showComparison}>对照两条</button>
              <button type="button" className="button tool-secondary" disabled={busy || !selected.length} onClick={showPreview}>预览打印</button>
            </div>
            <p className="tool-note" aria-live="polite">{selected.length ? `已选择 ${selected.length} 条检查记录。` : '可选两条记录对照，或勾选要带去就诊的记录。'}</p>
          </div>
          {DATE_STATUSES.map((status) => (
            <TimelineSection key={status} status={status} page={pages[status]} busy={busy} selected={selected}
              onDetail={showDetail} onMore={nextPage} onSelect={(id) => setSelected((items) => items.includes(id) ? items.filter((item) => item !== id) : [...items, id])} />
          ))}
        </div>
      ) : null}
    </>
  )
}

export default function EyeHealthArchive({ token, onLogin, onNavigate }) {
  const [sample, setSample] = useState(!token)
  const [flags, setFlags] = useState(null)
  const [members, setMembers] = useState(null)
  const [memberId, setMemberId] = useState('self')
  const [consentOpen, setConsentOpen] = useState(false)
  const [error, setError] = useState('')
  const loadSequence = useRef(0)
  const demoTransport = useMemo(makeSampleTransport, [sample])
  const liveTransport = useMemo(() => archiveTransport(memberId), [memberId])

  const load = useCallback(async () => {
    if (!token) return
    const sequence = ++loadSequence.current
    setError('')
    try {
      const [availability, result] = await Promise.all([fetchArchiveAvailability(), fetchArchiveMembers()])
      if (loadSequence.current !== sequence || getToken() !== token) return
      setFlags(availability)
      setMembers(result.items)
      setMemberId((previous) => result.items.some(({ id }) => id === previous) ? previous : 'self')
    } catch (failure) {
      if (loadSequence.current === sequence && getToken() === token) setError(failure.message)
    }
  }, [token])

  useEffect(() => {
    if (!sample) load()
    return () => { loadSequence.current += 1 }
  }, [load, sample])

  const member = members?.find(({ id }) => id === memberId)
  const canWrite = member?.kind === 'self' ? flags?.collection_enabled : flags?.child_collection_enabled
  const needsConsent = member?.kind === 'self' && member.consent_version !== flags?.consent_version
  const consentTitle = member?.consent_at ? '重新确认资料收集说明' : '启用本人档案'
  const workspace = sample ? SAMPLE_MEMBER : member?.consent_at ? member : null

  return (
    <main className="tool-page archive-page">
      <header className="tool-header tool-no-print">
        <h1>眼健康档案</h1>
        <p>整理历次检查，核对数值的出处，选出复诊时要带的资料。</p>
        {sample ? <p className="archive-sample-note" role="status">虚构样例。请仅使用虚构资料，演练内容在当前页面临时保存。</p> : null}
        <div className="tool-actions">
          {!token ? <button type="button" className="button tool-secondary" onClick={onLogin}>登录查看我的档案</button> : (
              <button type="button" className="button tool-secondary" onClick={() => {
                setConsentOpen(false)
                setSample(!sample)
              }}>
              {sample ? '返回我的档案' : '试用虚构样例'}
            </button>
          )}
        </div>
      </header>
      {!sample ? (
        <div className="tool-no-print archive-members">
          {error ? <div className="tool-actions"><p role="alert" className="tool-error">{error}</p><button className="button tool-secondary" type="button" onClick={load}>重试</button></div> : null}
          {!error && !members ? <p role="status">正在读取档案成员…</p> : null}
          {members ? (
            <div className="tool-actions">
              <label className="tool-inline-label">档案成员
                <select value={memberId} onChange={(event) => {
                  setConsentOpen(false)
                  setMemberId(event.target.value)
                }}>
                  {members.map((item) => <option key={item.id} value={item.id}>{item.nickname}</option>)}
                </select>
              </label>
              {members.length === 1 ? <a href={GROWTH_PATH} onClick={onNavigate}>前往成长册建立儿童档案</a> : null}
            </div>
          ) : null}
          {member && !canWrite ? <p className="tool-note">当前成员的资料收集暂未开放。已有资料仍可查看和导出。</p> : null}
          {needsConsent && canWrite ? (
            <div className="tool-actions">
              <button type="button" className="button" aria-haspopup="dialog"
                onClick={() => setConsentOpen(true)}>{consentTitle}</button>
              {consentOpen ? (
                <ConsentForm key={flags.consent_version} member={member} version={flags.consent_version}
                  title={consentTitle} onRefresh={load} onClose={() => setConsentOpen(false)}
                  onEnabled={(enabled) => {
                    if (getToken() !== token) return
                    setMembers((items) => items.map((item) => item.id === 'self' ? enabled : item))
                    setConsentOpen(false)
                  }} />
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
      {workspace ? <ArchiveWorkspace key={workspace.id} member={workspace} sample={sample} token={token}
        transport={sample ? demoTransport : liveTransport} canWrite={sample || (canWrite && !needsConsent)} onRefreshMembers={load} /> : null}
    </main>
  )
}
