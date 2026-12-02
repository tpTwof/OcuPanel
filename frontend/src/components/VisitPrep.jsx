import { t } from '../i18n.js'
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'

import {
  createVisitSheet, deleteVisitSheet, fetchMe, fetchVisitSheet, getToken, listVisitSheets, logout,
  newMessageId, setToken, subscribeToToken, updateVisitSheet,
} from '../api.js'
import {
  detailRoute, EDIT_PATH, fallbackTitle, hasPrintableContent, LIST_PATH, newDraft,
  scopeLabels, sheetPath, toContent, toDraft, validateDraft,
} from '../visitPrep/content.js'
import {
  createLocalSheet, deleteLocalSheet, getLocalSheet, LEGACY_KEY, listLocalSheets,
  migrateLegacy, updateLocalSheet,
} from '../visitPrep/localSheets.js'
import LoginPage from './LoginPage.jsx'
import ToolDialog from './ToolDialog.jsx'
import { AccountAuthorization, VisitSheetContent, VisitSheetFields } from './visitPrep/VisitSheetContent.jsx'
import VisitSheetList from './visitPrep/VisitSheetList.jsx'

const NOTICE_VERSION = 'visit-prep-storage-v1'
const RETRY_WINDOW_MS = 24 * 60 * 60 * 1000
const accountScope = (token) => token ? 'account' : 'local'
const readSheet = (scope, id) => scope === 'account' ? fetchVisitSheet(id) : getLocalSheet(id)
const readList = (scope, cursor) => scope === 'account' ? listVisitSheets(cursor) : listLocalSheets()
const unsure = (error) => !error.status || (error.status >= 500 && error.status !== 503)
const sameContent = (left, right) => JSON.stringify(left) === JSON.stringify(right)

function freshEditor(token) {
  const draft = newDraft()
  return { draft, baseline: JSON.stringify(draft), scope: accountScope(token), source: null, ownerToken: '' }
}

function savedEditor(sheet, scope, token) {
  const draft = toDraft(sheet.content)
  return {
    draft, baseline: JSON.stringify(draft), scope,
    source: { ...sheet, scope }, ownerToken: scope === 'account' ? token : '',
  }
}

export default function VisitPrep({ path, open, navigate, draftGuard }) {
  const token = useSyncExternalStore(subscribeToToken, getToken)
  const [editor, setEditor] = useState(() => freshEditor(token))
  const [listScope, setListScope] = useState(() => accountScope(token))
  const [editorOpen, setEditorOpen] = useState(false)
  const [preview, setPreview] = useState(false)
  const [loginOpen, setLoginOpen] = useState(false)
  const [authorize, setAuthorize] = useState(false)
  const [attempt, setAttempt] = useState(null)
  const [issue, setIssue] = useState(null)
  const [busy, setBusy] = useState(false)
  const [reload, setReload] = useState(0)
  const [localRefresh, setLocalRefresh] = useState(0)
  const [legacy, setLegacy] = useState(null)
  const [resource, setResource] = useState(null)
  const epoch = useRef(0)
  const operation = useRef(false)
  const active = useRef(false)
  const heading = useRef(null)
  const printSheet = useRef(null)
  const keepPath = useRef(null)
  const previousToken = useRef(token)
  const authorizeAfterLogin = useRef(false)
  const detail = detailRoute(path)
  const listView = path === LIST_PATH
  const editorView = path === EDIT_PATH
  const scope = detail?.scope ?? listScope
  const id = detail?.id
  const isAccountView = !editorView && scope === 'account'
  const resourceKey = JSON.stringify([path, scope, isAccountView ? token : '', reload, scope === 'local' ? localRefresh : 0])
  const displayed = resource?.key === resourceKey ? resource : null
  const sheet = detail ? displayed?.value : null
  const dirty = JSON.stringify(editor.draft) !== editor.baseline
  const sourcePath = editor.source ? sheetPath(editor.source.scope, editor.source.id) : null
  const content = toContent(editor.draft)

  useLayoutEffect(() => {
    active.current = true
    const unsubscribe = subscribeToToken(() => { epoch.current += 1 })
    return () => {
      active.current = false
      epoch.current += 1
      unsubscribe()
    }
  }, [])

  useLayoutEffect(() => {
    if (previousToken.current === token) return
    previousToken.current = token
    setResource(null)
    setAuthorize(authorizeAfterLogin.current)
    authorizeAfterLogin.current = false
    setIssue(null)
    if (editor.ownerToken) {
      resetEditor(freshEditor(token))
    } else if (!editor.source && !dirty && !attempt) {
      setEditor((current) => ({ ...current, scope: accountScope(token) }))
    }
  }, [token])

  function resetEditor(next) {
    setEditor(next)
    setAttempt(null)
    setIssue(null)
    setPreview(false)
    setEditorOpen(false)
    setAuthorize(false)
    setLoginOpen(false)
    keepPath.current = null
  }

  useLayoutEffect(() => {
    draftGuard.current = (from, to) => {
      if (operation.current) return false
      if (from === EDIT_PATH && to === keepPath.current) return true
      if (from === keepPath.current && to === EDIT_PATH) return true
      if ((dirty || attempt) && !window.confirm(t('有未保存的更改。选择取消可继续编辑。确定放弃这次更改？'))) return false
      resetEditor(freshEditor(getToken()))
      if (to === LIST_PATH) setListScope(detailRoute(from)?.scope ?? accountScope(getToken()))
      return true
    }
    return () => { draftGuard.current = null }
  }, [draftGuard, dirty, Boolean(attempt)])

  useEffect(() => {
    if (!dirty && !attempt) return
    const confirmLeave = (event) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', confirmLeave)
    return () => window.removeEventListener('beforeunload', confirmLeave)
  }, [dirty, Boolean(attempt)])

  useEffect(() => {
    let current = true
    const check = () => {
      migrateLegacy().then((result) => {
        if (!current) return
        setLegacy(result?.pending ? result : null)
        if (result?.imported || result?.recognized) setLocalRefresh((value) => value + 1)
      }).catch(() => {
        if (current) setLegacy({ error: t('无法检查旧版浏览器准备单，请重试。') })
      })
    }
    const onStorage = (event) => {
      if (event.key === LEGACY_KEY || event.key === null) {
        check()
        if (event.newValue === null) setLocalRefresh((value) => value + 1)
      }
    }
    check()
    window.addEventListener('storage', onStorage)
    return () => {
      current = false
      window.removeEventListener('storage', onStorage)
    }
  }, [path, localRefresh])

  useEffect(() => {
    if (editorView || (isAccountView && !token)) return
    let current = true
    const requestEpoch = epoch.current
    const stillCurrent = () => current && (!isAccountView || (token === getToken() && requestEpoch === epoch.current))
    const loading = id ? readSheet(scope, id) : readList(scope)
    loading.then((value) => {
      if (stillCurrent()) setResource({ key: resourceKey, value })
    }).catch((error) => {
      if (stillCurrent()) setResource({ key: resourceKey, error: readError(scope, error) })
    })
    return () => { current = false }
  }, [resourceKey])

  useEffect(() => {
    if (!loginOpen) heading.current?.focus()
  }, [path, Boolean(sheet), preview, loginOpen])

  function readError(location, error) {
    if (location === 'account' || error.status) return error.message
    return t('浏览器暂时无法读取本机准备单。请检查站点存储设置后重试。')
  }

  function refresh() {
    setIssue(null)
    setReload((value) => value + 1)
  }

  function run(location, work) {
    if (operation.current) return
    operation.current = true
    setBusy(true)
    setIssue(null)
    const startEpoch = epoch.current
    const valid = () => active.current && (location !== 'account' ||
      (token === getToken() && startEpoch === epoch.current))
    Promise.resolve().then(() => { if (valid()) return work(valid) }).catch((error) => {
      if (valid()) setIssue({
        status: error.status,
        message: location === 'local' && !error.status
          ? t('浏览器无法写入本机准备单。你可以继续编辑或打印。')
          : error.message,
      })
    }).finally(() => {
      operation.current = false
      if (active.current) setBusy(false)
    })
  }

  function changeDraft(fields) {
    setIssue(null)
    setEditor((current) => ({ ...current, draft: { ...current.draft, ...fields } }))
  }

  function saveExisting(valid, payload) {
    const { id: sheetId, revision, scope: location } = editor.source
    if (location === 'local') return updateLocalSheet(sheetId, revision, payload)
    return updateVisitSheet(sheetId, revision, payload).catch(async (error) => {
      if (!valid() || (!unsure(error) && error.status !== 409)) throw error
      const current = await fetchVisitSheet(sheetId).catch(() => null)
      if (current && sameContent(current.content, payload)) return current
      if (current && current.revision !== revision) throw Object.assign(
        new Error(t('这份准备单已更新。请打开最新版本，或将当前更改另存为新单。')), { status: 409 },
      )
      throw error
    })
  }

  function acceptSaved(saved, location, submittedDraft) {
    const next = savedEditor(saved, location, token)
    resetEditor(next)
    if (submittedDraft && !sameContent(submittedDraft, toContent(editor.draft))) {
      setEditor({ ...next, draft: editor.draft })
    }
    if (preview) setPreview(true)
  }

  function save() {
    const message = validateDraft(editor.draft, editor.scope)
    if (message) {
      setIssue({ message })
      return
    }
    if (editor.scope === 'account' && !token) {
      setLoginOpen('save')
      return
    }
    if (editor.scope === 'account' && !editor.source) {
      setAuthorize(true)
      setPreview(false)
      return
    }
    run(editor.scope, async (valid) => {
      const saved = editor.source
        ? await saveExisting(valid, content)
        : await createLocalSheet(content)
      if (valid()) acceptSaved(saved, editor.scope)
    })
  }

  function createAccount(role) {
    const request = attempt ?? {
      key: newMessageId(),
      body: { authorization: { role, notice_version: NOTICE_VERSION, confirmed: true }, content },
      started: Date.now(),
    }
    if (request.checkList || Date.now() - request.started >= RETRY_WINDOW_MS) {
      setAttempt({ ...request, checkList: true })
      setIssue({ message: t('请先在账号列表核对上一次保存结果，再决定是否新建。') })
      return
    }
    if (!token) {
      setLoginOpen(true)
      return
    }
    run('account', async (valid) => {
      const { user } = await fetchMe()
      if (!valid()) return
      if (request.owner && request.owner !== user.id) {
        setIssue({ message: t('上一次保存属于另一个账号。请切回原账号核对，或将当前稿保存到本机。') })
        return
      }
      const submitted = { ...request, owner: user.id }
      setAttempt(submitted)
      setAuthorize(false)
      try {
        const saved = await createVisitSheet(submitted.key, submitted.body)
        if (valid()) acceptSaved(saved, 'account', submitted.body.content)
      } catch (error) {
        if (valid()) {
          if (error.status === 409) setAttempt({ ...submitted, checkList: true })
          else if (error.status && !unsure(error) && error.status !== 401) setAttempt(null)
        }
        throw error
      }
    })
  }

  function showSavedVersion() {
    setAuthorize(false)
    setEditorOpen(false)
    setPreview(false)
    setIssue(null)
    setReload((value) => value + 1)
    keepPath.current = sourcePath
    open(sourcePath)
  }

  function startFromSheet(copyMode) {
    if (dirty && !window.confirm(t('确定放弃正在编辑的更改？'))) return
    const next = savedEditor(sheet, scope, token)
    if (copyMode) {
      const toAccount = copyMode === 'account'
      if (!toAccount) next.draft = { ...next.draft, date: '', time: '' }
      next.source = null
      next.baseline = null
      next.scope = toAccount ? 'account' : accountScope(token)
    }
    resetEditor(next)
    resumeEditor()
  }

  function resumeEditor() {
    setEditorOpen(true)
    open(EDIT_PATH)
  }

  function copyChanges() {
    setEditor({ ...editor, source: null, baseline: null, scope: accountScope(token) })
    setIssue(null)
  }

  function goToList(location, preserve = false) {
    setListScope(location)
    setIssue(null)
    if (preserve) keepPath.current = LIST_PATH
    open(LIST_PATH)
  }

  function handlePrint() {
    run(scope, async (valid) => {
      let current
      try {
        current = await readSheet(scope, sheet.id)
      } catch (error) {
        if (valid() && error.status === 404) setResource({ key: resourceKey, error: t('当前无法打开这份准备单。') })
        throw error
      }
      if (!valid()) return
      if (current.revision !== sheet.revision) {
        setIssue({ status: 409, message: t('保存版本已变化。请刷新预览后再打印。') })
        return
      }
      const article = printSheet.current
      article.dataset.printAllowed = 'true'
      try { window.print() } finally { delete article.dataset.printAllowed }
    })
  }

  function handleDelete() {
    if (!window.confirm(t('删除「{v1}」？保存位置为{v2}。', { v1: sheet.content.title || t(fallbackTitle), v2: t(scopeLabels[scope]) }))) return
    run(scope, async (valid) => {
      if (scope === 'local') await deleteLocalSheet(sheet.id, sheet.revision)
      else {
        try {
          await deleteVisitSheet(sheet.id, sheet.revision)
        } catch (error) {
          if (!valid() || (!unsure(error) && error.status !== 404)) throw error
          const missing = await fetchVisitSheet(sheet.id).then(() => false, (failure) => failure.status === 404)
          if (!missing || !valid()) throw error
          await fetchMe()
        }
      }
      if (!valid()) return
      if (sourcePath === path) {
        if (dirty) setEditor((current) => ({ ...current, source: null, baseline: null }))
        else resetEditor(freshEditor(token))
      }
      goToList(scope, dirty)
    })
  }

  function loadMore() {
    run(scope, async (valid) => {
      const next = await readList(scope, displayed.value.next_cursor)
      if (!valid()) return
      setResource((current) => {
        if (current?.key !== resourceKey) return current
        const known = new Set(current.value.items.map((item) => item.id))
        return {
          key: resourceKey,
          value: { ...next, items: [...current.value.items, ...next.items.filter((item) => !known.has(item.id))] },
        }
      })
    })
  }

  function importLegacy() {
    run('local', async (valid) => {
      const result = await migrateLegacy(legacy?.pending)
      if (valid()) {
        setLegacy(result?.pending ? result : null)
        setLocalRefresh((value) => value + 1)
      }
    })
  }

  function switchScope(next) {
    setListScope(next)
    setIssue(null)
    setReload((value) => value + 1)
  }

  function signOut() {
    void logout().catch(() => {})
    setToken('')
    switchScope('local')
  }

  const alert = issue ? <p className="tool-error tool-no-print" role="alert">{issue.message}</p> : null
  const backToList = <a href={LIST_PATH} onClick={navigate}>{t('我的准备单')}</a>
  const hasSuspendedDraft = keepPath.current === path && (dirty || attempt)

  return (
    <main className="tool-page visit-prep">
      {loginOpen ? (
        <div className="tool-no-print">
          <LoginPage onAuthed={() => {
            authorizeAfterLogin.current = loginOpen === 'save'
            setLoginOpen(false)
          }} onClose={() => setLoginOpen(false)}
            description={t('登录后可保存账号准备单，并在不同设备查看。')}
            closeLabel={t('先不登录，返回准备单')} />
        </div>
      ) : (
        <>
          {legacy?.pending || legacy?.error ? (
            <section className="tool-no-print visit-status">
              <p role="status">{legacy.error || t('检测到旧版标签页保存了一份不同的准备单。确认后可另存到本机。')}</p>
              <button type="button" className="button tool-secondary" disabled={busy} onClick={importLegacy}>
                {legacy.pending ? t('另存旧版准备单') : t('重试旧版迁移')}
              </button>
            </section>
          ) : null}
          {editorView && !preview ? (
            <>
              <header className="tool-header tool-no-print">
                {backToList}
                <h1 tabIndex={-1} ref={heading}>{editor.source ? t('编辑准备单') : t(fallbackTitle)}</h1>
                <p>{t('整理出门前要带的资料和想问医生的问题。')}</p>
                <div className="tool-actions">
                  <button type="button" className="button" aria-haspopup="dialog" disabled={busy}
                    onClick={() => setEditorOpen(true)}>
                    {dirty ? t('继续填写') : editor.source ? t('编辑准备单') : t('填写准备单')}
                  </button>
                  {sourcePath ? <a href={sourcePath} onClick={(event) => {
                    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return
                    event.preventDefault()
                    if (!busy) showSavedVersion()
                  }}>{t('查看已保存版本')}</a> : null}
                </div>
                <p className="tool-note" role="status">
                  {dirty ? t('有未保存的更改。') : editor.source ? t('已保存到{v1}。', { v1: t(scopeLabels[editor.scope]) }) : t('尚未保存。')}
                </p>
                {editor.source?.reviewLegacyItem ? <p role="status">{t('旧版未添加的物品已作为未勾选项保留，请核对。')}</p> : null}
                {editor.source?.scope === 'account' ? <p className="tool-note">{t('如果要为另一位就诊对象填写，请复制为新单并重新确认授权。')}</p> : null}
              </header>
              {!editorOpen && !authorize ? alert : null}
              {editorOpen && !authorize ? (
                <ToolDialog title={editor.source ? t('编辑准备单') : t('填写准备单')} busy={busy}
                  onClose={() => setEditorOpen(false)}
                  help={editor.scope === 'local'
                    ? t('本机准备单可在同一浏览器的「我的准备单」或通过完整网址找回。关闭浮层会保留当前页面的草稿。')
                    : t('关闭浮层会保留当前页面的草稿。保存成功后可在「我的准备单」查看。')}>
                  <fieldset className="tool-form-fields tool-no-print" disabled={busy}>
                    <VisitSheetFields draft={editor.draft} onChange={changeDraft} />
                    <section className="tool-form" aria-label={t('保存和预览')}>
                      {editor.source ? <p>{t('保存位置：')}{t(scopeLabels[editor.scope])}</p> : (
                        <div className="tool-inline-label">
                          <label htmlFor="visit-save-scope">{t('保存位置')}</label>
                          <select id="visit-save-scope" value={editor.scope} onChange={(event) => {
                            setIssue(null)
                            setEditor((current) => ({ ...current, scope: event.target.value }))
                          }}>
                            <option value="local">{t('本机')}</option>
                            <option value="account">{token ? t('账号') : t('登录后保存到账号')}</option>
                          </select>
                        </div>
                      )}
                      <p className="tool-note" role="status">
                        {dirty ? t('有未保存的更改。') : editor.source ? t('已保存到{v1}。', { v1: t(scopeLabels[editor.scope]) }) : t('尚未保存。')}
                      </p>
                      {editor.scope === 'local' ? <p className="tool-note">{t('共用浏览器的人可能看到本机记录。')}</p> : null}
                      <div className="tool-actions">
                        <button type="button" className="button" disabled={editor.scope === 'account' && Boolean(attempt)}
                          onClick={save}>{t('保存到')}{t(scopeLabels[editor.scope])}</button>
                        <button type="button" className="button tool-secondary" disabled={!hasPrintableContent(content)}
                          onClick={() => { setIssue(null); setPreview(true) }}>{t('预览大字清单')}</button>
                      </div>
                    </section>
                  </fieldset>
                  {alert}
                  {issue?.status === 503 && editor.source?.scope === 'account' ? (
                    <button type="button" className="button tool-secondary" onClick={copyChanges}>{t('另存当前更改到本机或账号')}</button>
                  ) : null}
                  {editor.source && (issue?.status === 409 || issue?.status === 404) ? (
                    <div className="tool-actions tool-no-print">
                      <button type="button" className="button tool-secondary" onClick={showSavedVersion}>{t('打开最新版本')}</button>
                      <button type="button" className="button tool-secondary" onClick={copyChanges}>{t('将当前更改另存为新单')}</button>
                    </div>
                  ) : null}
                  {attempt && editor.scope === 'account' ? (
                    <div className="tool-actions tool-no-print">
                      {attempt.checkList ? (
                        <button type="button" className="button tool-secondary" onClick={() => goToList('account', true)}>{t('前往账号列表核对')}</button>
                      ) : (
                        <button type="button" className="button tool-secondary" disabled={busy} onClick={() => createAccount()}>{t('重试上次保存')}</button>
                      )}
                    </div>
                  ) : null}
                </ToolDialog>
              ) : null}
              {authorize ? (
                <ToolDialog title={t('确认账号保存授权')} busy={busy} onClose={() => setAuthorize(false)} compact>
                  {alert}
                  <AccountAuthorization busy={busy} onCancel={() => setAuthorize(false)} onConfirm={createAccount} />
                </ToolDialog>
              ) : null}
            </>
          ) : null}
          {editorView && preview ? (
            <article className="tool-preview visit-print">
              <div className="tool-actions tool-no-print">
                <button type="button" className="button tool-secondary" onClick={() => {
                  setPreview(false)
                  setEditorOpen(true)
                }}>{t('返回编辑')}</button>
                <button type="button" className="button" onClick={() => window.print()}>{t('打印或另存 PDF')}</button>
              </div>
              <VisitSheetContent content={content} headingRef={heading} />
            </article>
          ) : null}
          {listView ? (
            <>
              <VisitSheetList headingRef={heading} scope={scope} token={token} page={displayed?.value}
                error={displayed?.error} busy={busy} onScope={switchScope} onLogin={() => setLoginOpen(true)}
                onLogout={signOut} onRefresh={refresh} onLoadMore={loadMore} onNavigate={navigate} />
              {alert}
              {hasSuspendedDraft ? (
                <div className="tool-actions tool-no-print">
                  <button type="button" className="button tool-secondary" onClick={resumeEditor}>{t('返回本次编辑')}</button>
                  {attempt?.checkList && scope === 'account' && displayed?.value ? (
                    <button type="button" className="button tool-secondary" onClick={() => {
                      if (!window.confirm(t('已核对上次保存结果，确定准备一项新的保存请求？'))) return
                      setAttempt(null)
                      resumeEditor()
                    }}>{t('核对完成，准备新建')}</button>
                  ) : null}
                </div>
              ) : null}
            </>
          ) : null}
          {detail && !sheet ? (
            <section className="tool-header tool-no-print">
              {backToList}
              <h1 tabIndex={-1} ref={heading}>{t(fallbackTitle)}</h1>
              {scope === 'account' && !token ? <p>{t('登录后可打开账号准备单。')}</p> :
                displayed?.error ? <p className="tool-error" role="alert">{displayed.error}</p> :
                  <p role="status">{t('正在读取准备单…')}</p>}
              <div className="tool-actions">
                {displayed?.error ? <button type="button" className="button tool-secondary" onClick={refresh}>{t('重试')}</button> : null}
                {scope === 'account' && (!token || displayed?.error) ? (
                  <button type="button" className="button tool-secondary" onClick={() => setLoginOpen(true)}>
                    {token ? t('重新登录') : t('登录')}
                  </button>
                ) : null}
                {hasSuspendedDraft ? <button type="button" className="button" onClick={resumeEditor}>{t('返回本次编辑')}</button> : null}
              </div>
            </section>
          ) : null}
          {sheet ? (
            <article ref={printSheet} className="tool-preview visit-print visit-saved-print">
              <div className="visit-status tool-no-print">
                {backToList}
                <p className="tool-note">{t(scopeLabels[scope])}{t('保存的版本')}</p>
                <div className="tool-actions">
                  {hasSuspendedDraft ? (
                    <button type="button" className="button tool-secondary" disabled={busy}
                      onClick={resumeEditor}>{t('返回本次编辑')}</button>
                  ) : null}
                  <button type="button" className="button tool-secondary" disabled={busy}
                    onClick={() => startFromSheet()}>{hasSuspendedDraft ? t('用此版本开始编辑') : t('继续编辑')}</button>
                  <button type="button" className="button tool-secondary" disabled={busy}
                    onClick={() => startFromSheet('new')}>{t('复制为新单')}</button>
                  {scope === 'local' ? <button type="button" className="button tool-secondary" disabled={busy}
                    onClick={() => startFromSheet('account')}>{t('复制到账号')}</button> : null}
                  <button type="button" className="button" disabled={busy || !hasPrintableContent(sheet.content) || issue?.status === 409}
                    onClick={handlePrint}>{t('打印或另存 PDF')}</button>
                  <button type="button" className="button tool-secondary visit-delete" disabled={busy || issue?.status === 409}
                    onClick={handleDelete}>{t('删除')}</button>
                </div>
                {alert}
                {issue?.status === 409 ? <button type="button" className="button tool-secondary"
                  disabled={busy} onClick={refresh}>{t('刷新预览')}</button> : null}
              </div>
              <VisitSheetContent content={sheet.content} headingRef={heading} />
            </article>
          ) : null}
        </>
      )}
    </main>
  )
}
