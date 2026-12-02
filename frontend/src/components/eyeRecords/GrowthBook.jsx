import { formatCalendarDate } from '../../patient/formatTime.js'
import { t } from '../../i18n.js'
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import {
  createEyeChild, createEyeExam, createEyeSummary, deleteEyeChild, deleteEyeExam, fetchEyeChild,
  fetchEyeChildren, fetchEyeOverview, fetchEyeRecordsAvailability, getToken, newMessageId,
  subscribeToToken, updateEyeExam,
} from '../../api.js'
import ConfirmDialog from '../ConfirmDialog.jsx'
import ToolDialog from '../ToolDialog.jsx'
import ExamForm from './ExamForm.jsx'
import ExamDetails, { ExamSource } from './ExamDetails.jsx'
import ChildOverview from './ChildOverview.jsx'
import SummaryPage from './SummaryPage.jsx'
import TrendChart from './TrendChart.jsx'
import {
  DEMO_CHILDREN, DEMO_RECORDS, PROJECTS, buildDemoOverview, consentLine, sortExams,
} from './examDetails.js'
import { demoSummary } from './trend.js'

const SELECTION_LIMIT = 100
// 撤回删除后的固定回执：服务端不再保存，设备上的文件由家长保管。
const receipt = (nickname) =>
  t('已删除「{v1}」的成长册及其中全部检查记录，服务端不再保存这些资料；已下载或打印到的文件由你保管。', { v1: nickname })
const REVIEW_FALLBACK_HINT = '已修改数值，请对照检查单原文重新核对'
// 与后端一致：改这些字段而未提交 review 时，核对状态回落为「待核对」。
const STRUCTURE_FIELDS = ['eyes', 'exam_date', 'unit', 'method', 'correction', 'cycloplegia', 'source']

function useLoad(load) {
  const [result, setResult] = useState({ loading: true })
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    load().then(
      (data) => { if (active) setResult({ data }) },
      (error) => { if (active) setResult({ error: error.message }) },
    )
    return () => { active = false }
  }, [load, attempt])
  const retry = () => {
    setResult({ loading: true })
    setAttempt((value) => value + 1)
  }
  return [result, retry, setResult]
}

function LoadStatus({ result, retry, waiting }) {
  if (result.loading) return <p role="status">{waiting}</p>
  if (!result.error) return null
  return (
    <div className="tool-actions">
      <p role="alert" className="tool-error">{result.error}</p>
      <button type="button" className="button tool-secondary" onClick={retry}>{t('重试')}</button>
    </div>
  )
}

function CreateChildForm({ busy, onSave }) {
  const request = useRef(null)
  const submit = (event) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const nickname = data.get('nickname').trim()
    if (!nickname) {
      const input = event.currentTarget.elements.nickname
      input.setCustomValidity(t('请填写孩子昵称'))
      input.reportValidity()
      return
    }
    if (request.current?.nickname !== nickname) request.current = { nickname, id: newMessageId() }
    onSave({ nickname, guardian_consent: data.has('consent'), request_id: request.current.id })
  }
  return (
    <form className="tool-form" onSubmit={submit} autoComplete="off">
      <fieldset className="tool-form-fields" disabled={busy}>
        <label>{t('孩子昵称')}<input name="nickname" required maxLength={24} onInput={(event) => event.currentTarget.setCustomValidity('')} />
        </label>
        <p id="growth-consent">{t('成长册用昵称和检查摘录整理复诊资料。内容保存在当前监护人账号下，')}<strong>{t('保存至你删除该孩子成长册或注销账号为止')}</strong>{t('。请只填写必要信息。 可用「撤回同意并删除成长册」删除服务内资料，已经保存到设备的打印件由你保管。')}</p>
        <label className="tool-check">
          <input name="consent" type="checkbox" required aria-describedby="growth-consent" />{t('我是孩子的监护人，同意按以上说明保存这些资料。')}</label>
        <button type="submit" className="button">{busy ? t('正在建册…') : t('创建成长册')}</button>
      </fieldset>
    </form>
  )
}

function ChildTimeline({
  child, records, demo, canWrite, locked, onLock, startAdding, onBack,
  onCreate, onUpdate, onDelete, onSummary, onReload,
}) {
  const [project, setProject] = useState('')
  const [selected, setSelected] = useState([])
  const [question, setQuestion] = useState('')
  const [editingId, setEditingId] = useState(startAdding ? 'new' : null)
  const [summaryOpen, setSummaryOpen] = useState(false)
  const [summary, setSummary] = useState(null)
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const [hint, setHint] = useState('')
  const [pendingDelete, setPendingDelete] = useState(null)
  const active = useRef(false)
  useEffect(() => {
    active.current = true
    return () => { active.current = false }
  }, [])

  const run = async (action) => {
    if (locked) return
    onLock(true)
    setError('')
    setConflict(false)
    setHint('')
    try {
      await action()
    } catch (err) {
      if (active.current) {
        setError(err.message)
        setConflict(err.status === 409)
      }
    } finally {
      onLock(false)
    }
  }
  const toggle = (id, checked) => setSelected((ids) => checked ? [...ids, id] : ids.filter((value) => value !== id))
  const reread = () => {
    // 保留 409 的 detail 供家长对照，重新读取只换数据；下一次操作再清空。
    setEditingId(null)
    setConflict(false)
    if (onReload) onReload()
  }
  const openExam = (id) => {
    setError('')
    setConflict(false)
    setHint('')
    setEditingId(id)
  }
  const closeExam = () => {
    setEditingId(null)
    setError('')
    setConflict(false)
  }
  const save = (payload, examId) => run(async () => {
    if (examId === 'new') {
      if (!payload.source_text?.trim()) throw new Error(t('请输入检查单原文摘录。'))
      await onCreate(payload)
      if (active.current) {
        setEditingId(null)
        setProject('')
      }
      return
    }
    const before = records.find((record) => record.id === examId)
    const saved = await onUpdate(examId, payload)
    if (active.current) {
      setEditingId(null)
      if (saved.review === 'pending' && before?.review !== 'pending' && !('review' in payload)) {
        setHint(REVIEW_FALLBACK_HINT)
      }
    }
  })
  const remove = (id) => setPendingDelete(id)
  const showSummary = () => run(async () => {
    const payload = { record_ids: selected }
    if (question.trim()) payload.question = question
    const data = await onSummary(payload)
    if (active.current) {
      setSummaryOpen(false)
      setSummary(data)
    }
  })

  if (summary) {
    return (
      <SummaryPage summary={summary} busy={locked} error={error}
        onBack={() => { setSummary(null); setError('') }}
        onPrint={() => window.print()}
        onReread={conflict ? () => { setSummary(null); reread() } : null} />
    )
  }

  const visible = records.filter((record) => !project || record.project === project)
  const editingRecord = records.find((record) => record.id === editingId)
  const errorMessage = error ? (
    <div className="tool-actions">
      <p role="alert" className="tool-error">{error}</p>
      {conflict ? (
        <button type="button" className="button tool-secondary" disabled={locked} onClick={reread}>{t('重新读取')}</button>
      ) : null}
    </div>
  ) : null
  return (
    <section className="tool-form-fields" aria-labelledby="growth-timeline">
      <div className="tool-heading-row">
        <h2 id="growth-timeline">{child.nickname}{t('的检查时间线')}</h2>
        <div className="tool-actions">
          <button type="button" className="button tool-secondary" disabled={locked} onClick={onBack}>{t('返回总览')}</button>
          {canWrite ? (
            <button type="button" className="button" aria-haspopup="dialog" disabled={locked}
              onClick={() => openExam('new')}>{t('添加检查')}</button>
          ) : null}
        </div>
      </div>
      {child.consent_version ? <p className="tool-note">{consentLine(child)}</p> : null}
      {editingId || summaryOpen ? null : errorMessage}
      {hint ? <p role="status" className="tool-note">{hint}</p> : null}
      {canWrite && (editingId === 'new' || editingRecord) ? (
        <ToolDialog title={editingRecord ? t('修改{v1}的检查记录', { v1: child.nickname }) : t('为{v1}添加检查', { v1: child.nickname })}
          busy={locked} onClose={closeExam}
          help={editingRecord
            ? t('请只摘录本次记录所需的内容。要调整检查项目，可重新录入一条记录。')
            : t('请只摘录本次记录所需的内容。')}>
          <ExamForm mode={editingRecord ? 'patch' : 'create'} initial={editingRecord} busy={locked}
            onSave={(payload) => save(payload, editingId)} onCancel={closeExam} />
          {errorMessage}
        </ToolDialog>
      ) : null}
      <label className="tool-inline-label">{t('项目')}<select value={project} onChange={(event) => setProject(event.target.value)}>
          <option value="">{t('全部记录')}</option>
          {Object.entries(PROJECTS).map(([key, value]) => <option key={key} value={key}>{t(value.label)}</option>)}
        </select>
      </label>
      {visible.length ? (
        <ul className="exam-list">
          {visible.map((record) => (
            <li key={record.id}>
              <div className="tool-heading-row">
                <h3>{t(PROJECTS[record.project].label)}</h3>
                <label className="tool-check">
                  <input type="checkbox" checked={selected.includes(record.id)}
                    aria-label={t('选入摘要：{v1}，{v2}', { v1: formatCalendarDate(record.exam_date) || t('日期待核对'), v2: t(PROJECTS[record.project].label) })}
                    disabled={locked || (selected.length >= SELECTION_LIMIT && !selected.includes(record.id))}
                    onChange={(event) => toggle(record.id, event.target.checked)} />{t('选入摘要')}</label>
              </div>
              <ExamSource record={record} />
              <ExamDetails record={record} />
              <div className="tool-actions">
                {canWrite ? (
                  <button type="button" className="button tool-secondary" aria-haspopup="dialog" disabled={locked}
                    onClick={() => openExam(record.id)}>{t('修改')}</button>
                ) : null}
                <button type="button" className="button tool-secondary" disabled={locked}
                  onClick={() => remove(record.id)}>{t('删除记录')}</button>
              </div>
            </li>
          ))}
        </ul>
      ) : <p className="tool-note">{project ? t('这个项目还没有检查记录。') : t('还没有检查记录。添加一份学校筛查或门诊检查开始。')}</p>}
      <TrendChart records={records} project={project} />
      {records.length ? (
        <>
          <div className="tool-actions tool-no-print">
            <button type="button" className="button" aria-haspopup="dialog" disabled={locked || !selected.length}
              onClick={() => { setError(''); setConflict(false); setSummaryOpen(true) }}>{t('准备复诊摘要')}</button>
            <span className="tool-note" role="status">{t('已选') + ' '}{selected.length}{' ' + t('条')}</span>
          </div>
          {summaryOpen ? (
            <ToolDialog title={t('准备复诊摘要')} busy={locked} onClose={() => setSummaryOpen(false)} compact
              help={t('问题只用于本次摘要，离开页面后不再保存。')}>
              {errorMessage}
              <div className="tool-form-fields">
                <label>{t('这次想问医生的问题（选填）')}<textarea value={question} onChange={(event) => setQuestion(event.target.value)}
                    maxLength={300} rows="2" disabled={locked} />
                </label>
                <button type="button" className="button" disabled={locked || !selected.length} onClick={showSummary}>{t('生成复诊摘要')}</button>
              </div>
            </ToolDialog>
          ) : null}
        </>
      ) : null}
      {demo ? <p className="tool-note">{t('虚构资料演练，改动只在本机，刷新后清空。')}</p> : null}
      {pendingDelete ? (
        <ConfirmDialog
          title={t('删除这条检查记录')}
          detail={t('删除后将从成长册和后续打印中移除，无法恢复。')}
          confirmLabel={t('删除记录')}
          progressLabel={t('正在删除…')}
          busy={locked}
          onConfirm={() => run(async () => {
            await onDelete(pendingDelete)
            if (active.current) toggle(pendingDelete, false)
          })}
          onClose={() => setPendingDelete(null)} />
      ) : null}
    </section>
  )
}

function DemoBooks() {
  const [childId, setChildId] = useState(null)
  const [startAdding, setStartAdding] = useState(false)
  const [book, setBook] = useState(DEMO_RECORDS)
  const [locked, setLocked] = useState(false)
  const child = DEMO_CHILDREN.find((item) => item.id === childId)
  const rows = buildDemoOverview(DEMO_CHILDREN, book)
  const now = () => Date.now() / 1000

  const openChild = (id, { add = false } = {}) => {
    setStartAdding(add)
    setChildId(id)
  }
  if (!child) {
    return (
      <div className="tool-no-print">
        <p className="tool-note">{t('虚构资料演练。请用样例或虚构数据。离开页面后，演练改动会清空。')}</p>
        <ChildOverview rows={rows} canWrite locked={locked} notice=""
          onOpen={(id) => openChild(id)} onAdd={(id) => openChild(id, { add: true })} />
      </div>
    )
  }
  return (
    <ChildTimeline key={child.id} child={child} records={book[child.id] || []} demo canWrite
      locked={locked} onLock={setLocked} startAdding={startAdding} onBack={() => setChildId(null)}
      onCreate={async (exam) => {
        const stamp = now()
        const saved = { ...exam, id: exam.request_id, created_at: stamp, updated_at: stamp, revision: 1 }
        delete saved.request_id
        setBook((previous) => ({
          ...previous, [child.id]: sortExams([...(previous[child.id] || []), saved]),
        }))
        return saved
      }}
      onUpdate={async (examId, patch) => {
        const { expected_revision, ...fields } = patch
        void expected_revision
        const current = (book[child.id] || []).find((record) => record.id === examId)
        if (!current) throw new Error(t('这条记录不存在。'))
        const next = { ...current, ...fields }
        if (!('review' in fields) && STRUCTURE_FIELDS.some((key) => key in fields)) next.review = 'pending'
        const saved = { ...next, updated_at: now(), revision: (current.revision || 1) + 1 }
        setBook((previous) => ({
          ...previous,
          [child.id]: sortExams((previous[child.id] || []).map((record) => record.id === examId ? saved : record)),
        }))
        return saved
      }}
      onDelete={async (id) => setBook((previous) => ({
        ...previous, [child.id]: (previous[child.id] || []).filter((record) => record.id !== id),
      }))}
      onSummary={async (payload) => demoSummary(
        child, (book[child.id] || []).filter((record) => payload.record_ids.includes(record.id)),
        payload.question, now(),
      )}
      onReload={() => {}} />
  )
}

function AccountOverview({ children, canWrite, locked, notice, onOpen, onAdd }) {
  const load = useCallback(() => fetchEyeOverview(), [])
  const [result, retry] = useLoad(load)
  if (!result.data) return <LoadStatus result={result} retry={retry} waiting={t('正在读取成长册总览…')} />
  // 以孩子列表为准合并总览口径：刚建好的孩子还没出现在本次总览响应里时，按 0 条显示，
  // 避免「建册成功了但列表里看不到」。
  const rows = children.map((child) => {
    const row = result.data.find((item) => item.id === child.id)
    return {
      record_count: 0, pending_count: 0, latest_exam: null, last_updated_at: null,
      ...row,
      id: child.id,
      nickname: child.nickname,
      consent_version: child.consent_version,
      consent_at: child.consent_at,
    }
  })
  return (
    <ChildOverview rows={rows} canWrite={canWrite} locked={locked} notice={notice}
      onOpen={onOpen} onAdd={onAdd} />
  )
}

function AccountTimeline({ child, canWrite, locked, onLock, startAdding, onBack }) {
  const load = useCallback(async () => (await fetchEyeChild(child.id)).records, [child.id])
  const [result, retry, setResult] = useLoad(load)

  // 版本冲突后原地重取：保留组件与提示，只换记录数据（不整页重载、不丢提示）。
  // 重取失败时保留已加载的记录，只额外记下错误——否则草稿、勾选和冲突提示会一起消失。
  const refresh = async () => {
    try {
      const data = await fetchEyeChild(child.id)
      setResult({ data: data.records })
    } catch (err) {
      setResult((previous) => ({ ...previous, error: err.message }))
    }
  }

  if (!result.data) return <LoadStatus result={result} waiting={t('正在读取检查记录…')} retry={retry} />
  return (
    <>
      {result.error ? (
        <p className="tool-error" role="alert">{t('重新读取失败：')}{result.error}{t('。下面仍是上次读到的记录，可以再试一次。')}</p>
      ) : null}
      <ChildTimeline child={child} records={result.data} canWrite={canWrite} locked={locked} onLock={onLock}
        startAdding={startAdding} onBack={onBack} onReload={refresh}
        onCreate={async (exam) => {
          const saved = await createEyeExam(child.id, exam)
          setResult(({ data }) => ({ data: sortExams([...data.filter(({ id }) => id !== saved.id), saved]) }))
          return saved
        }}
        onUpdate={async (examId, patch) => {
          const saved = await updateEyeExam(child.id, examId, patch)
          setResult(({ data }) => ({
            data: sortExams(data.map((record) => record.id === saved.id ? saved : record)),
          }))
          return saved
        }}
        onDelete={async (id) => {
          await deleteEyeExam(child.id, id)
          setResult(({ data }) => ({ data: data.filter((record) => record.id !== id) }))
        }}
        onSummary={async (payload) => createEyeSummary(child.id, payload)} />
    </>
  )
}

function AccountBooks({ canWrite, onDemo }) {
  const [result, retry] = useLoad(fetchEyeChildren)
  if (!result.data) return <LoadStatus result={result} retry={retry} waiting={t('正在读取孩子的成长册…')} />
  return <AccountLibrary initialChildren={result.data} canWrite={canWrite} onDemo={onDemo} />
}

function AccountLibrary({ initialChildren, canWrite, onDemo }) {
  const [children, setChildren] = useState(initialChildren)
  const [view, setView] = useState({ kind: 'overview' })
  const [locked, setLocked] = useState(false)
  const [adding, setAdding] = useState(false)
  const [startAdding, setStartAdding] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [confirmDeleteChild, setConfirmDeleteChild] = useState(false)
  const child = view.kind === 'timeline' ? children.find((entry) => entry.id === view.childId) : null

  const run = async (action) => {
    if (locked) return
    setLocked(true)
    setError('')
    try {
      await action()
    } catch (err) {
      setError(err.message)
    } finally {
      setLocked(false)
    }
  }
  const openTimeline = (childId, { add = false } = {}) => {
    setError('')
    setNotice('')
    setStartAdding(add)
    setView({ kind: 'timeline', childId })
  }
  const backToOverview = () => {
    setError('')
    setStartAdding(false)
    setView({ kind: 'overview' })
  }
  const removeChild = () => setConfirmDeleteChild(true)
  return (
    <>
      <div className="tool-form-fields tool-no-print">
        {error && !adding ? <p role="alert" className="tool-error">{error}</p> : null}
        {!canWrite ? <p className="tool-note">{t('当前可整理、打印或删除已有记录。新增资料暂未开放。')}</p> : null}
        <div className="tool-actions">
          {view.kind === 'timeline' ? (
            <button className="button tool-secondary" type="button" disabled={locked} onClick={backToOverview}>{t('返回总览')}</button>
          ) : null}
          {canWrite ? (
            <button className={children.length ? 'button tool-secondary' : 'button'} type="button"
              aria-haspopup="dialog" disabled={locked} onClick={() => { setError(''); setAdding(true) }}>
              {children.length ? t('为另一名孩子建册') : t('为孩子建册')}
            </button>
          ) : null}
          <button className="button tool-secondary" type="button" disabled={locked} onClick={onDemo}>{t('查看虚构样例')}</button>
        </div>
        {canWrite && adding ? (
          <ToolDialog title={t('为孩子建册')} busy={locked} onClose={() => { setAdding(false); setError('') }} compact>
            {error ? <p role="alert" className="tool-error">{error}</p> : null}
            <CreateChildForm busy={locked} onSave={(form) => run(async () => {
              const saved = await createEyeChild(form)
              setChildren((previous) => previous.some(({ id }) => id === saved.id) ? previous : [...previous, saved])
              setAdding(false)
              setView({ kind: 'overview' })
              setNotice(t('已为「{v1}」建册。{v2}。', { v1: saved.nickname, v2: consentLine(saved) }))
            })} />
          </ToolDialog>
        ) : null}
      </div>
      {view.kind === 'overview' ? (
        children.length ? (
          <AccountOverview children={children} canWrite={canWrite} locked={locked} notice={notice}
            onOpen={openTimeline} onAdd={(id) => openTimeline(id, { add: true })} />
        ) : (
          <>
            {notice ? <p role="status" className="tool-note">{notice}</p> : null}
            <p className="tool-note">{t('账号下还没有成长册。')}</p>
          </>
        )
      ) : child ? (
        <>
          <AccountTimeline key={child.id} child={child} canWrite={canWrite} locked={locked}
            onLock={setLocked} startAdding={startAdding} onBack={backToOverview} />
          <div className="tool-no-print tool-delete">
            <button type="button" className="button tool-secondary" disabled={locked} onClick={removeChild}>{t('撤回同意并删除成长册')}</button>
          </div>
          {confirmDeleteChild ? (
            <ConfirmDialog
              title={t('撤回同意并删除成长册')}
              subject={`「${child.nickname}」`}
              detail={t('这个孩子的全部检查记录会从账号中删除，无法撤销；已经打印或另存的文件由你保管。')}
              confirmLabel={t('撤回并删除')}
              progressLabel={t('正在删除…')}
              busy={locked}
              onConfirm={() => run(async () => {
                await deleteEyeChild(child.id)
                setChildren(children.filter(({ id }) => id !== child.id))
                setStartAdding(false)
                setConfirmDeleteChild(false)
                setView({ kind: 'overview' })
                setNotice(receipt(child.nickname))
              })}
              onClose={() => setConfirmDeleteChild(false)} />
          ) : null}
        </>
      ) : null}
    </>
  )
}

export default function GrowthBook({ onLogin, onOpenDoctor, doctorPath }) {
  const token = useSyncExternalStore(subscribeToToken, getToken)
  const [availability, retry] = useLoad(fetchEyeRecordsAvailability)
  const [showDemo, setShowDemo] = useState(false)
  const canWrite = availability.data?.collection_enabled === true
  return (
    <main className="tool-page">
      <header className="tool-header tool-no-print">
        <h1>{t('儿童视力成长册')}</h1>
        <p>{t('按孩子整理学校筛查和眼科检查，选出要带去复诊的资料。')}</p>
        <a href={doctorPath} onClick={onOpenDoctor}>{t('有新的眼部症状？打开 AI 医生')}</a>
      </header>
      {token && !showDemo ? (
        <AccountBooks key={token} canWrite={canWrite} onDemo={() => setShowDemo(true)} />
      ) : (
        <>
          <div className="tool-no-print">
            {token ? <button className="button tool-secondary" onClick={() => setShowDemo(false)}>{t('返回我的成长册')}</button> : null}
            {!token && canWrite ? <button className="button" onClick={onLogin}>{t('登录后为孩子建册')}</button> : null}
          </div>
          <DemoBooks />
        </>
      )}
      <div className="tool-no-print">
        {availability.error ? <LoadStatus result={availability} retry={retry} /> : null}
      </div>
    </main>
  )
}
