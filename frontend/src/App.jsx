import { t } from './i18n.js'
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'

import PersonalView from './components/PersonalView.jsx'
import ProjectShell from './components/ProjectShell.jsx'
import ConfirmDialog from './components/ConfirmDialog.jsx'
import SessionActionDialog from './components/SessionActionDialog.jsx'
import SettingsView from './components/SettingsView.jsx'
import Sidebar from './components/Sidebar.jsx'
import ToolsWorkspace from './components/ToolsWorkspace.jsx'
import ConversationView from './components/patient/ConversationView.jsx'
import { ARCHIVE_PATH, HOME_PATH } from './routes.js'
import {
  archiveSession,
  AuthError,
  createSession,
  deleteAttachment,
  deleteSession,
  fetchSession,
  getToken,
  listSessions,
  newMessageId,
  logout as apiLogout,
  pinSession,
  renameSession,
  saveReminder,
  saveSummary,
  sendMessage,
  setToken,
  uploadChatFiles
} from './api.js'
import { chatFilesError } from './uploads.js'
import { getLanguage, getSidebarWidth, setSidebarWidth, subscribeToPreferences } from './preferences.js'

// App 只做三件事：管视图、管当前记录、把结果合并进状态。
// 分级与行动内容全部来自后端，前端不参与判断，也不缓存患者原文。

// 文案只在 api.js 里翻译一次；这里只兜底拿不到 message 的意外错误。
function describeError(error) {
  return error?.message || String(error)
}

/** 把"会话详情"整理成与"问询结果"一致的结构，便于同一个组件渲染。 */
function fromDetail(detail) {
  return {
    session: detail.session,
    attachments: detail.attachments || [],
    reminders: detail.reminders || [],
    transcript: detail.transcript || [],
    messages: detail.messages || [],
    pending: detail.pending || []
  }
}

function mergeResult(previous, data) {
  const same = previous?.session?.session_id === data.session.session_id
  const state = same ? previous : null
  return {
    ...state,
    session: data.session,
    attachments: data.attachments || state?.attachments || [],
    reminders: data.reminders || state?.reminders || [],
    messages: data.messages || state?.messages || [],
    pending: data.pending || (state?.pending || []).filter(
      (item) => item.client_message_id !== data.user_message?.client_message_id
    )
  }
}

export default function App() {
  const language = useSyncExternalStore(subscribeToPreferences, getLanguage)
  return <ProjectShell DoctorWorkspace={DoctorWorkspace} language={language} />
}

const narrowDoctorWorkspace = window.matchMedia('(max-width: 46rem)')
const isNarrowDoctorWorkspace = () => narrowDoctorWorkspace.matches
function subscribeToWorkspaceWidth(listener) {
  narrowDoctorWorkspace.addEventListener('change', listener)
  return () => narrowDoctorWorkspace.removeEventListener('change', listener)
}

// 设置和工具各有分类导航。切换版面时保留对话组件，回到聊天可继续当前记录和草稿。
function DoctorWorkspace({ page, authenticatedUser, onLogin, onNavigate, onLeaveTool, children }) {
  const [user, setUser] = useState(authenticatedUser)
  const narrow = useSyncExternalStore(subscribeToWorkspaceWidth, isNarrowDoctorWorkspace)
  const sidebarWidth = useSyncExternalStore(subscribeToPreferences, getSidebarWidth)
  const [desktopSidebarOpen, setDesktopSidebarOpen] = useState(true)
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false)
  const sidebarOpen = narrow ? mobileSidebarOpen : desktopSidebarOpen
  const toggleSidebar = useCallback(() => {
    const setOpen = narrow ? setMobileSidebarOpen : setDesktopSidebarOpen
    setOpen((open) => !open)
  }, [narrow])

  const [selectedView, setView] = useState('home')
  const [{ current, chatKey }, setConversation] = useState({ current: null, chatKey: 0 })
  const [sessions, setSessions] = useState([])
  const [inputMaxChars, setInputMaxChars] = useState(16000)
  const [archivedSessions, setArchivedSessions] = useState([])
  const [personalSection, setPersonalSection] = useState('reminders')
  const [busyScopes, setBusyScopes] = useState(() => new Set())
  const [error, setError] = useState('')
  const [sessionAction, setSessionAction] = useState(null)
  const [confirmDialog, setConfirmDialog] = useState(null)
  const mainPanel = useRef(null)
  const toolHost = useRef(null)
  const workspaceContent = useRef(null)
  const loggingOut = useRef(false)
  const selectionEpoch = useRef(0)
  const pendingScopes = useRef(new Set())
  const historyRequest = useRef(0)
  const archiveRequest = useRef(0)
  const messageRetry = useRef(new Map())
  const intakeRetry = useRef(null)
  const view = selectedView === 'session' && !current ? 'home' : selectedView
  const isChat = view === 'home' || view === 'session'
  const isSettings = view === 'settings'
  const visible = page === HOME_PATH
  const settingsOpen = visible && isSettings
  const toolsOpen = !visible
  const sectionOpen = settingsOpen || toolsOpen
  const currentScope = view === 'session' ? current?.session?.session_id : view === 'home' ? `draft:${chatKey}` : view
  const busy = busyScopes.has(currentScope) || busyScopes.has(`change:${currentScope}`)
  // 归档只是从日常列表移走：计数、清空历史与导出都要把它算进来。
  const accountSessions = isSettings && user
    ? [...sessions, ...archivedSessions].filter((item) => item.user_id === user.id)
    : []

  const updateCurrent = (update) => setConversation((previous) => {
    const next = update(previous.current)
    return next === previous.current ? previous : { ...previous, current: next }
  })

  const resetSession = () => {
    selectionEpoch.current += 1
    intakeRetry.current = null
    setConversation((previous) => ({ current: null, chatKey: previous.chatKey + 1 }))
    setError('')
  }

  // 两个列表各用自己的请求序号：同时刷新时互不作废，但仍保留 token/key 竞态守卫。
  const refreshSessions = useCallback(async ({ archived = false } = {}) => {
    const token = getToken()
    const request = archived ? ++archiveRequest.current : ++historyRequest.current
    const isCurrent = () => request === (archived ? archiveRequest.current : historyRequest.current)
      && token === getToken()
    try {
      const data = await listSessions({ archived })
      if (!isCurrent()) return
      if (archived) {
        setArchivedSessions(data.items || [])
        return
      }
      setSessions(data.items || [])
      if (Number.isInteger(data.input_max_chars) && data.input_max_chars > 0) {
        setInputMaxChars(data.input_max_chars)
      }
    } catch (err) {
      if (isCurrent() && !getToken() && err instanceof AuthError) {
        setUser(null)
        setSessions([])
        setArchivedSessions([])
      }
    }
  }, [])

  const reloadHistory = useCallback(() => {
    refreshSessions()
    refreshSessions({ archived: true })
  }, [refreshSessions])

  useEffect(() => { reloadHistory() }, [reloadHistory])

  useEffect(() => {
    if (workspaceContent.current) workspaceContent.current.inert = narrow && sidebarOpen
  }, [narrow, sidebarOpen])

  useEffect(() => {
    if (!visible) return
    mainPanel.current?.scrollTo({ top: 0 })
  }, [view, visible])

  // 工具页在内容区里独立滚动，换页回到顶部（整页滚动已经不存在了）。
  useEffect(() => {
    toolHost.current?.scrollTo({ top: 0 })
  }, [page])

  const applyResult = (data) => {
    updateCurrent((previous) => mergeResult(previous, data))
    setView('session')
    reloadHistory()
  }

  const runPending = async (scope, action) => {
    if (pendingScopes.current.has(scope)) return null
    pendingScopes.current.add(scope)
    setBusyScopes(new Set(pendingScopes.current))
    try {
      return await action()
    } finally {
      pendingScopes.current.delete(scope)
      setBusyScopes(new Set(pendingScopes.current))
    }
  }

  const withBusy = (action, scope = currentScope) => runPending(scope, async () => {
    const epoch = selectionEpoch.current
    setError('')
    try {
      const result = await action()
      return selectionEpoch.current === epoch ? result : null
    } catch (err) {
      if (selectionEpoch.current !== epoch) return null
      // 用户主动停止不是错误：界面自己显示“已停止，可继续”。
      if (err?.cancelled) return null
      if (err instanceof AuthError) {
        setUser(null)
        resetSession()
        setView('home')
        return null
      }
      setError(describeError(err))
      return null
    }
  })

  const handleIntake = async (payload, onProgress) => {
    if (pendingScopes.current.has(currentScope)) return false
    const epoch = ++selectionEpoch.current
    const token = getToken()
    const data = await withBusy(async () => {
      const signature = JSON.stringify({ ...payload, client_message_id: undefined })
      let pending = intakeRetry.current
      if (!pending) {
        const title = payload.text || '新的眼部问询'
        const created = await createSession(Array.from(title).slice(0, 60).join(''))
        pending = { signature, sessionId: created.session.session_id, id: newMessageId() }
      } else if (!payload.resume && pending.signature !== signature) {
        pending = { ...pending, signature, id: newMessageId() }
      }
      if (selectionEpoch.current === epoch) intakeRetry.current = pending
      if (getToken() !== token) return null
      try {
        return await sendMessage(pending.sessionId, { ...payload, client_message_id: pending.id }, onProgress)
      } catch (err) {
        if (err?.cancelled && getToken() === token && selectionEpoch.current === epoch) {
          const detail = await fetchSession(pending.sessionId).catch(() => null)
          if (getToken() === token && selectionEpoch.current === epoch && detail) {
            intakeRetry.current = null
            applyResult(fromDetail(detail))
          } else if (getToken() === token) {
            refreshSessions()
          }
        }
        throw err
      } finally {
        if (getToken() === token && selectionEpoch.current !== epoch) refreshSessions()
      }
    })
    if (data) intakeRetry.current = null
    if (data) applyResult(data)
    return Boolean(data)
  }

  const handleMessage = async (payload, onProgress) => {
    const sessionId = current?.session?.session_id
    if (!sessionId || pendingScopes.current.has(sessionId) || pendingScopes.current.has(`change:${sessionId}`)) return false
    const epoch = selectionEpoch.current
    const token = getToken()
    const signature = JSON.stringify({ ...payload, client_message_id: undefined })
    const retryKey = `${sessionId}:${signature}`
    const requestId = payload.resume
      ? payload.client_message_id
      : (messageRetry.current.get(retryKey) || payload.client_message_id)
    messageRetry.current.set(retryKey, requestId)
    const data = await withBusy(async () => {
      const result = await sendMessage(sessionId, { ...payload, client_message_id: requestId }, onProgress)
      messageRetry.current.delete(retryKey)
      if (epoch !== selectionEpoch.current && token === getToken()) {
        updateCurrent((previous) => previous?.session?.session_id === sessionId ? mergeResult(previous, result) : previous)
        refreshSessions()
      }
      return result
    }, sessionId)
    if (!data) return false
    applyResult(data)
    return true
  }

  const handleUpload = async (files) => {
    const epoch = selectionEpoch.current
    const token = getToken()
    const result = await withBusy(async () => {
      const problem = chatFilesError(files)
      if (problem) throw new Error(problem)
      let session = current?.session
      if (!session) {
        const created = intakeRetry.current
          ? await fetchSession(intakeRetry.current.sessionId)
          : await createSession('问询附件')
        if (epoch !== selectionEpoch.current || token !== getToken()) return null
        session = created.session
        intakeRetry.current ??= { sessionId: session.session_id }
      }
      const uploaded = await uploadChatFiles(session.session_id, files)
      return { session, ...uploaded }
    })
    if (result) {
      intakeRetry.current = null
      applyResult(result)
      const uploaded = new Set(result.uploaded_attachment_ids)
      return (result.attachments || []).filter((item) => uploaded.has(item.attachment_id))
    }
    return null
  }

  const handleRemoveAttachment = async (attachmentId) => {
    const sessionId = current?.session?.session_id
    if (!sessionId || !attachmentId) return false
    return Boolean(await withBusy(async () => {
      await deleteAttachment(attachmentId)
      updateCurrent((previous) => previous ? {
        ...previous,
        attachments: (previous.attachments || []).filter((item) => item.attachment_id !== attachmentId),
      } : previous)
      return true
    }, sessionId))
  }

  const handleReminder = async (payload) => {
    if (!current?.session?.session_id) return
    const data = await withBusy(() => saveReminder(current.session.session_id, payload))
    if (data?.reminder) {
      updateCurrent((previous) =>
        previous ? { ...previous, reminders: [...(previous.reminders || []), data.reminder] } : previous
      )
    }
    return Boolean(data?.reminder)
  }

  const handleSummary = async (adviceMessageId) => {
    if (!current?.session?.session_id) return false
    const data = await withBusy(() => saveSummary(current.session.session_id, adviceMessageId))
    return Boolean(data?.summary_id)
  }

  const canChangeSession = (sessionId) => !pendingScopes.current.has(sessionId)
    && !pendingScopes.current.has(`open:${sessionId}`) && !pendingScopes.current.has(`change:${sessionId}`)
    && !pendingScopes.current.has('settings')

  const requestSessionAction = (action, session) => {
    if (!session?.session_id || !canChangeSession(session.session_id)) return
    setError('')
    setSessionAction({ action, session })
  }

  const changeSession = (sessionId, request, apply) => {
    if (!canChangeSession(sessionId)) return null
    const token = getToken()
    const sameIdentity = () => getToken() === token
    return runPending(`change:${sessionId}`, async () => {
      try {
        const result = await request()
        if (!sameIdentity()) return null
        apply(result)
        return result
      } catch (err) {
        if (!sameIdentity()) return null
        throw err
      }
    })
  }

  const handleRename = async (sessionId, title) => Boolean(await changeSession(
    sessionId,
    () => renameSession(sessionId, title),
    (result) => {
      const renamed = (item) => item.session_id === sessionId ? { ...item, title: result.title } : item
      setSessions((previous) => previous.map(renamed))
      updateCurrent((previous) => previous?.session?.session_id === sessionId
        ? { ...previous, session: renamed(previous.session) } : previous)
      refreshSessions()
    },
  ))

  const handlePin = async (session, pinned) => {
    const sessionId = session?.session_id
    if (!sessionId || !canChangeSession(sessionId)) return
    setError('')
    try {
      await changeSession(sessionId, () => pinSession(sessionId, pinned), (result) => {
        const patch = (item) => item.session_id === sessionId
          ? { ...item, pinned_at: result.pinned_at } : item
        setSessions((previous) => previous.map(patch))
        setArchivedSessions((previous) => previous.map(patch))
        updateCurrent((previous) => previous?.session?.session_id === sessionId
          ? { ...previous, session: patch(previous.session) } : previous)
        // 置顶改变服务端排序，读回列表拿到正确顺序。
        refreshSessions()
      })
    } catch (err) {
      setError(describeError(err))
    }
  }

  const handleArchive = async (session, archived) => {
    const sessionId = session.session_id
    const isCurrent = sessionId === current?.session?.session_id
    const result = await changeSession(sessionId, () => archiveSession(sessionId, archived), (updated) => {
      const moved = { ...session, archived_at: updated.archived_at, pinned_at: updated.pinned_at }
      if (archived) {
        setSessions((previous) => previous.filter((item) => item.session_id !== sessionId))
        setArchivedSessions((previous) => [moved, ...previous.filter((item) => item.session_id !== sessionId)])
        if (isCurrent) {
          resetSession()
        }
      } else {
        setArchivedSessions((previous) => previous.filter((item) => item.session_id !== sessionId))
        setSessions((previous) => [moved, ...previous.filter((item) => item.session_id !== sessionId)])
        if (isCurrent) {
          updateCurrent((previous) => previous?.session?.session_id === sessionId
            ? { ...previous, session: moved } : previous)
        }
      }
      reloadHistory()
    })
    return Boolean(result)
  }

  const handleRestore = async (session) => {
    setError('')
    try {
      await handleArchive(session, false)
    } catch (err) {
      setError(describeError(err))
    }
  }

  const forgetSessions = (deleted) => {
    setSessions((previous) => previous.filter((item) => !deleted.has(item.session_id)))
    setArchivedSessions((previous) => previous.filter((item) => !deleted.has(item.session_id)))
    setConversation((previous) => deleted.has(previous.current?.session?.session_id)
      ? { current: null, chatKey: previous.chatKey + 1 } : previous)
  }

  const handleDelete = async (session) => {
    const sessionId = session.session_id
    try {
      const result = await changeSession(sessionId, () => deleteSession(sessionId), () => {
        forgetSessions(new Set([sessionId]))
        reloadHistory()
      })
      return Boolean(result)
    } catch (err) {
      if (err.status === 404) reloadHistory()
      throw err
    }
  }

  /** 打开「清空问询记录」确认框；真正的删除在 confirmDeleteAll 里做。 */
  const requestDeleteAll = () => {
    const token = getToken()
    if (!token || !accountSessions.length || pendingScopes.current.has('settings')) return
    if (accountSessions.some((item) => pendingScopes.current.has(`change:${item.session_id}`))) {
      setError(t('有问询记录正在更新，请稍后重试。'))
      return
    }
    setError('')
    setConfirmDialog({ kind: 'deleteAll', count: accountSessions.length })
  }

  // 用 runPending 而不是 withBusy：出错时让异常冒到确认框里显示原因，页面不重复报错。
  const confirmDeleteAll = () => runPending('settings', async () => {
    const token = getToken()
    const deleted = new Set()
    try {
      for (const item of accountSessions) {
        if (getToken() !== token) return false
        await deleteSession(item.session_id)
        deleted.add(item.session_id)
      }
      resetSession()
      setView('home')
      return true
    } finally {
      if (deleted.size) forgetSessions(deleted)
      reloadHistory()
    }
  })

  const handleOpenSession = async (sessionId) => {
    if (pendingScopes.current.has(`open:${sessionId}`) || pendingScopes.current.has(`change:${sessionId}`)
      || pendingScopes.current.has('settings')) return
    selectionEpoch.current += 1
    const detail = await withBusy(() => fetchSession(sessionId), `open:${sessionId}`)
    if (detail) {
      setConversation((previous) => {
        const sameSession = previous.current?.session?.session_id === sessionId
        return {
          current: fromDetail(detail),
          chatKey: sameSession ? previous.chatKey : previous.chatKey + 1,
        }
      })
      setView('session')
    }
  }

  const handlePersonal = (section = 'reminders') => {
    selectionEpoch.current += 1
    setPersonalSection(section)
    setError('')
    setView('personal')
  }

  const returnToChat = () => {
    if (!onLeaveTool()) return
    setError('')
    setView(current ? 'session' : 'home')
  }

  const requestLogout = () => {
    if (!getToken() || loggingOut.current) return
    setConfirmDialog({ kind: 'logout' })
  }

  const confirmLogout = async () => {
    const token = getToken()
    if (!token || loggingOut.current) return true
    loggingOut.current = true
    try {
      await apiLogout()
    } catch {
      /* token 可能已过期，本地照样清掉 */
    } finally {
      loggingOut.current = false
    }
    if (getToken() === token) setToken('')
    return true
  }

  const shellStyle = !narrow && sidebarWidth
    ? { '--workspace-rail-width': `min(${sidebarWidth}px, 45vw)` }
    : undefined

  return (
    <div className="app-shell" style={shellStyle} data-sidebar-open={sidebarOpen} data-section-open={sectionOpen || undefined}>
      {sectionOpen ? null : <Sidebar
        user={user}
        sessions={sessions}
        activeId={view === 'session' ? current?.session?.session_id : null}
        view={view}
        page={page}
        busyScopes={busyScopes}
        expanded={sidebarOpen}
        narrow={narrow}
        sidebarWidth={sidebarWidth}
        onResizeSidebar={setSidebarWidth}
        onResetSidebarWidth={() => setSidebarWidth(null)}
        onToggle={toggleSidebar}
        onNavigate={onNavigate}
        onNew={() => {
          // 从工具页点「新建对话」先回到 `/`；准备单的草稿确认被取消时什么也不做。
          if (!onLeaveTool()) return
          resetSession()
          setView('home')
        }}
        onPersonal={() => { if (onLeaveTool()) handlePersonal() }}
        onSelect={(sessionId) => { if (onLeaveTool()) handleOpenSession(sessionId) }}
        onRename={handleRename}
        onPin={handlePin}
        onArchive={(session) => requestSessionAction('archive', session)}
        onDelete={(session) => requestSessionAction('delete', session)}
        onOpenTools={() => onNavigate(ARCHIVE_PATH)}
        onOpenSettings={() => {
          if (!onLeaveTool()) return
          selectionEpoch.current += 1
          setError('')
          setView('settings')
        }}
        onLogin={onLogin}
        onLogout={requestLogout}
      />}
      {!sectionOpen && narrow && sidebarOpen ? <button type="button" tabIndex={-1} className="sidebar-backdrop"
        aria-label={t('关闭侧边栏')} onClick={toggleSidebar} /> : null}

      <div className="doctor-workspace-content" ref={workspaceContent} hidden={sectionOpen}>
        <main ref={mainPanel} className={isChat ? 'app-main app-main-chat' : 'app-main'}
          tabIndex={isChat ? undefined : 0} hidden={!visible || settingsOpen}>
          <ConversationView
            key={chatKey}
            current={current}
            hidden={!isChat || !visible}
            busy={busy}
            inputMaxChars={inputMaxChars}
            error={error}
            onMessage={current ? handleMessage : handleIntake}
            onUpload={handleUpload}
            onRemoveAttachment={handleRemoveAttachment}
            onReminder={handleReminder}
            onSummary={handleSummary}
            onDelete={() => requestSessionAction('delete', current?.session)}
            onPersonal={(section) => handlePersonal(section)}
          />

          {view === 'personal' ? (
            <PersonalView key={personalSection} initialSection={personalSection}
              onBack={() => setView(current ? 'session' : 'home')} />
          ) : null}

          {error && !isChat && !isSettings ? (
            <p className="error" role="alert">{error}</p>
          ) : null}
        </main>

      </div>
      {settingsOpen ? (
        <SettingsView
          key={user?.id}
          user={user}
          sessionCount={accountSessions.length}
          archivedSessions={archivedSessions}
          busyScopes={busyScopes}
          deleting={busy}
          deleteError={error}
          onLogin={onLogin}
          onLogout={requestLogout}
          onProfileChange={setUser}
          onRestore={handleRestore}
          onOpen={(item) => handleOpenSession(item.session_id)}
          onDelete={(session) => requestSessionAction('delete', session)}
          onDeleteAll={requestDeleteAll}
          onBack={returnToChat}
        />
      ) : null}
      {toolsOpen ? (
        <ToolsWorkspace page={page} panelRef={toolHost} onNavigate={onNavigate} onBack={returnToChat}>
          {children}
        </ToolsWorkspace>
      ) : null}
      {sessionAction ? (
        <SessionActionDialog action={sessionAction.action} sessionTitle={sessionAction.session.title}
          busy={busyScopes.has(`change:${sessionAction.session.session_id}`)}
          onConfirm={() => sessionAction.action === 'archive'
            ? handleArchive(sessionAction.session, true) : handleDelete(sessionAction.session)}
          onClose={() => setSessionAction((current) => current === sessionAction ? null : current)} />
      ) : null}
      {confirmDialog?.kind === 'deleteAll' ? (
        <ConfirmDialog
          title={t('清空问询记录')}
          detail={t('当前账号的 {v1} 条 AI 医生问询记录会一起删除，相关资料、提醒和摘要无法恢复。', { v1: confirmDialog.count })}
          confirmLabel={t('确认清空')}
          progressLabel={t('正在清空…')}
          busy={busyScopes.has('settings')}
          onConfirm={confirmDeleteAll}
          onClose={() => setConfirmDialog(null)} />
      ) : null}
      {confirmDialog?.kind === 'logout' ? (
        <ConfirmDialog
          title={t('退出登录')}
          detail={t('登录记录仍保存在服务端，重新登录后可以继续查看。这一台设备会立即退出。')}
          confirmLabel={t('退出登录')}
          progressLabel={t('正在退出…')}
          danger={false}
          onConfirm={confirmLogout}
          onClose={() => setConfirmDialog(null)} />
      ) : null}
    </div>
  )
}
