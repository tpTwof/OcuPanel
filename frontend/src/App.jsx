import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'

import PersonalView from './components/PersonalView.jsx'
import ProjectShell from './components/ProjectShell.jsx'
import SessionActionDialog from './components/SessionActionDialog.jsx'
import SettingsView from './components/SettingsView.jsx'
import Sidebar from './components/Sidebar.jsx'
import ToolsWorkspace from './components/ToolsWorkspace.jsx'
import ConversationView from './components/patient/ConversationView.jsx'
import { ARCHIVE_PATH, HOME_PATH, LOGIN_PATH } from './routes.js'
import { SAFETY_FALLBACK, cacheGuide, readCachedGuide } from './patient/safetyFallback.js'
import {
  archiveSession,
  AuthError,
  createSession,
  deleteSession,
  ensureGuestKey,
  fetchMe,
  fetchSafetyGuide,
  fetchSession,
  getGuestKey,
  getGuestSession,
  getToken,
  listSessions,
  newMessageId,
  logout as apiLogout,
  pinSession,
  renameSession,
  saveGuestKey,
  saveGuestSession,
  saveReminder,
  saveSummary,
  sendMessage,
  setToken,
  subscribeToToken,
  uploadChatFiles
} from './api.js'

// App 只做三件事：管视图、管当前记录、把结果合并进状态。
// 分级与行动内容全部来自后端，前端不参与判断，也不缓存患者原文。

function describeError(error) {
  if (error instanceof TypeError) {
    return '无法连接服务。请确认后端已启动，然后重试。'
  }
  return error?.message || String(error)
}

/** 把"会话详情"整理成与"问询结果"一致的结构，便于同一个组件渲染。 */
function fromDetail(detail) {
  return {
    session: detail.session,
    card: detail.latest_card,
    cards: detail.cards || [],
    facts: detail.facts || [],
    attachments: detail.attachments || [],
    materials: detail.materials || [],
    reminders: detail.reminders || [],
    transcript: detail.transcript || [],
    messages: detail.messages || []
  }
}

function mergeResult(previous, data) {
  const same = previous?.session?.session_id === data.session.session_id
  const state = same ? previous : null
  if (state?.card?.version > data.card?.version) return state
  const cards = state?.cards || []
  return {
    ...state,
    session: data.session,
    card: data.card ?? state?.card,
    cards: data.card && !cards.some((card) => card.card_id === data.card.card_id) ? [...cards, data.card] : cards,
    attachments: data.attachments || state?.attachments || [],
    facts: data.facts || state?.facts || [],
    materials: data.materials || (data.material ? [...(state?.materials || []), data.material] : state?.materials || []),
    reminders: data.reminders || state?.reminders || [],
    messages: data.messages || state?.messages || []
  }
}

export default function App() {
  return <ProjectShell DoctorWorkspace={DoctorWorkspace} />
}

const narrowDoctorWorkspace = window.matchMedia('(max-width: 46rem)')
const isNarrowDoctorWorkspace = () => narrowDoctorWorkspace.matches
function subscribeToWorkspaceWidth(listener) {
  narrowDoctorWorkspace.addEventListener('change', listener)
  return () => narrowDoctorWorkspace.removeEventListener('change', listener)
}

// 设置和工具各有分类导航。切换版面时保留对话组件，回到聊天可继续当前记录和草稿。
function DoctorWorkspace({ page, onLogin, onNavigate, onLeaveTool, children }) {
  const [booting, setBooting] = useState(true)
  const [user, setUser] = useState(null)
  const [guide, setGuide] = useState(() => readCachedGuide() || SAFETY_FALLBACK)
  const narrow = useSyncExternalStore(subscribeToWorkspaceWidth, isNarrowDoctorWorkspace)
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
  const [archivedSessions, setArchivedSessions] = useState([])
  const [personalSection, setPersonalSection] = useState('reminders')
  const [personalAsGuest, setPersonalAsGuest] = useState(false)
  const [busyScopes, setBusyScopes] = useState(() => new Set())
  const [error, setError] = useState('')
  const [sessionAction, setSessionAction] = useState(null)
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
  const toolsOpen = !visible && page !== LOGIN_PATH
  const sectionOpen = settingsOpen || toolsOpen
  const currentScope = view === 'session' ? current?.session?.session_id : view === 'home' ? `draft:${chatKey}` : view
  const busy = busyScopes.has(currentScope) || busyScopes.has(`change:${currentScope}`)
  const currentIsGuest = current?.session?.user_id === null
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
    const key = getGuestKey()
    const request = archived ? ++archiveRequest.current : ++historyRequest.current
    const isCurrent = () => request === (archived ? archiveRequest.current : historyRequest.current)
      && token === getToken() && key === getGuestKey()
    try {
      const data = await listSessions({ archived })
      if (!isCurrent()) return
      if (archived) {
        setArchivedSessions(data.items || [])
        return
      }
      setSessions(data.items || [])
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

  // 切换账号时清理账号记录，保留正在查看的访客对话与未发送的草稿。
  useEffect(() => {
    let alive = true
    let previousToken = getToken()
    const unsubscribe = subscribeToToken(() => {
      const token = getToken()
      if (token === previousToken) return
      previousToken = token
      selectionEpoch.current += 1
      intakeRetry.current = null
      messageRetry.current.clear()
      setConversation((previous) => previous.current?.session?.user_id
        ? { current: null, chatKey: previous.chatKey + 1 } : previous)
      setView((previous) => previous === 'personal' ? 'home' : previous)
      setError('')
      setSessionAction(null)
      setUser(null)
      setSessions([])
      setArchivedSessions([])
      if (token) {
        fetchMe()
          .then((data) => {
            if (alive && getToken() === token) setUser(data.user)
          })
          .catch(() => {
            /* 历史与身份按当前凭据重新加载 */
          })
      }
      reloadHistory()
    })
    return () => {
      alive = false
      unsubscribe()
    }
  }, [reloadHistory])

  // 首屏：急症清单先落地（服务端失败也有本地副本），再恢复登录态与匿名记录
  useEffect(() => {
    let alive = true
    fetchSafetyGuide()
      .then((data) => {
        if (!alive) return
        setGuide(data)
        cacheGuide(data)
      })
      .catch(() => {
        /* 保留本地副本，首屏仍然可用 */
      })

    const token = getToken()
    if (token) {
      fetchMe()
        .then((data) => {
          if (!alive || getToken() !== token) return
          setUser(data.user)
        })
        .catch(() => { if (alive && getToken() === token) setToken('') })
        .finally(() => alive && reloadHistory())
    }

    const guestSession = getGuestSession()
    if (guestSession && !token) {
      const epoch = selectionEpoch.current
      fetchSession(guestSession)
        .then((detail) => {
          if (!alive || epoch !== selectionEpoch.current || getToken() || getGuestSession() !== guestSession) return
          updateCurrent(() => fromDetail(detail))
          setView('session')
        })
        .catch((err) => {
          if (err.status === 404 && getGuestSession() === guestSession) saveGuestSession('')
        })
    }

    if (!token) {
      ensureGuestKey()
      reloadHistory()
    }
    setBooting(false)

    return () => {
      alive = false
    }
  }, [reloadHistory])

  useEffect(() => {
    if (workspaceContent.current) workspaceContent.current.inert = narrow && sidebarOpen
  }, [narrow, sidebarOpen, booting])

  useEffect(() => {
    if (!visible) return
    mainPanel.current?.scrollTo({ top: 0 })
  }, [view, visible])

  // 工具页在内容区里独立滚动，换页回到顶部（整页滚动已经不存在了）。
  useEffect(() => {
    toolHost.current?.scrollTo({ top: 0 })
  }, [page])

  const applyResult = (data) => {
    if (data?.guest_key) saveGuestKey(data.guest_key)
    if (data?.session?.session_id && !data.session.user_id) saveGuestSession(data.session.session_id)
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
      if (err instanceof AuthError) {
        setUser(null)
        // 401 只表示「这次动作需要登录」，不是「整个应用需要登录」：
        // 账号会话被清掉后回到首页，匿名会话不清（它本来就不属于账号），
        // 也不会把用户踢去 /login —— 登录是可选的。
        const wasAccountSession = Boolean(current?.session?.user_id)
        if (wasAccountSession) resetSession()
        setView((currentView) => {
          if (wasAccountSession) return 'home'
          if (currentView === 'home' || currentView === 'session') return current ? 'session' : 'home'
          return currentView
        })
        setError('登录已过期，请重新登录。已登录记录需要重新登录后才能查看。')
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
        const title = payload.text || (payload.material_text ? '检查单文字咨询' : '新的眼部问询')
        const created = await createSession(title.slice(0, 60))
        pending = { signature, sessionId: created.session.session_id, id: newMessageId() }
      } else if (pending.signature !== signature) {
        pending = { ...pending, signature, id: newMessageId() }
      }
      if (selectionEpoch.current === epoch) intakeRetry.current = pending
      if (getToken() !== token) return null
      try {
        return await sendMessage(pending.sessionId, { ...payload, client_message_id: pending.id }, onProgress)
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
    const requestId = messageRetry.current.get(retryKey) || payload.client_message_id
    messageRetry.current.set(retryKey, requestId)
    const data = await withBusy(async () => {
      const result = await sendMessage(sessionId, { ...payload, client_message_id: requestId }, onProgress, {
        asGuest: currentIsGuest,
      })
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
      if (files.length > 10 || files.some((file) => file.size > 10 * 1024 ** 2)
          || files.reduce((total, file) => total + file.size, 0) > 25 * 1024 ** 2) {
        throw new Error('每次最多 10 个文件，单个最多 10 MiB，合计最多 25 MiB')
      }
      let session = current?.session
      if (!session) {
        const created = intakeRetry.current
          ? await fetchSession(intakeRetry.current.sessionId)
          : await createSession('问询附件')
        if (epoch !== selectionEpoch.current || token !== getToken()) return null
        session = created.session
        intakeRetry.current ??= { sessionId: session.session_id }
      }
      const uploaded = await uploadChatFiles(session.session_id, files, session.user_id === null)
      return { session, ...uploaded }
    })
    if (result) {
      intakeRetry.current = null
      applyResult(result)
    }
  }

  const handleReminder = async (payload) => {
    if (!current?.session?.session_id) return
    const data = await withBusy(() => saveReminder(current.session.session_id, payload, { asGuest: currentIsGuest }))
    if (data?.reminder) {
      updateCurrent((previous) =>
        previous ? { ...previous, reminders: [...(previous.reminders || []), data.reminder] } : previous
      )
    }
    return Boolean(data?.reminder)
  }

  const handleSummary = async (adviceMessageId, onProgress) => {
    if (!current?.session?.session_id) return false
    const data = await withBusy(() =>
      saveSummary(current.session.session_id, adviceMessageId, onProgress, { asGuest: currentIsGuest }),
    )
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
    const guestKey = getGuestKey()
    const sameIdentity = () => getToken() === token && (Boolean(token) || getGuestKey() === guestKey)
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
          if (getGuestSession() === sessionId) saveGuestSession('')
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
    if (deleted.has(getGuestSession())) saveGuestSession('')
    setSessions((previous) => previous.filter((item) => !deleted.has(item.session_id)))
    setArchivedSessions((previous) => previous.filter((item) => !deleted.has(item.session_id)))
    setConversation((previous) => deleted.has(previous.current?.session?.session_id)
      ? { current: null, chatKey: previous.chatKey + 1 } : previous)
  }

  const handleDelete = async (session) => {
    const sessionId = session.session_id
    try {
      const result = await changeSession(sessionId, () => deleteSession(sessionId, { asGuest: session.user_id === null }), () => {
        forgetSessions(new Set([sessionId]))
        reloadHistory()
      })
      return Boolean(result)
    } catch (err) {
      if (err.status === 404) reloadHistory()
      throw err
    }
  }

  const handleDeleteAll = async () => {
    const token = getToken()
    if (!token || !accountSessions.length || pendingScopes.current.has('settings')) return
    if (accountSessions.some((item) => pendingScopes.current.has(`change:${item.session_id}`))) {
      setError('有问询记录正在更新，请稍后重试。')
      return
    }
    if (!window.confirm(`清空当前账号的 ${accountSessions.length} 条 AI 医生问询记录？相关资料、提醒和摘要会一起删除，无法恢复。`)) return
    const deleted = new Set()
    const ok = await withBusy(async () => {
      for (const item of accountSessions) {
        if (getToken() !== token) return false
        await deleteSession(item.session_id)
        deleted.add(item.session_id)
      }
      return true
    }, 'settings')
    if (getToken() !== token) return
    if (ok) {
      resetSession()
      setView('home')
    } else if (deleted.size) forgetSessions(deleted)
    reloadHistory()
  }

  const handleOpenSession = async (sessionId) => {
    if (pendingScopes.current.has(`open:${sessionId}`) || pendingScopes.current.has(`change:${sessionId}`)
      || pendingScopes.current.has('settings')) return
    selectionEpoch.current += 1
    const detail = await withBusy(() => fetchSession(sessionId), `open:${sessionId}`)
    if (detail) {
      setConversation((previous) => {
        const sameSession = previous.current?.session?.session_id === sessionId
        if (sameSession && previous.current.card?.version > detail.latest_card?.version) return previous
        return {
          current: fromDetail(detail),
          chatKey: sameSession ? previous.chatKey : previous.chatKey + 1,
        }
      })
      if (!detail.session.user_id) saveGuestSession(sessionId)
      setView('session')
    }
  }

  const handlePersonal = (section = 'reminders', asGuest = !getToken()) => {
    selectionEpoch.current += 1
    if (asGuest) ensureGuestKey()
    setPersonalAsGuest(asGuest)
    setPersonalSection(section)
    setError('')
    setView('personal')
  }

  const returnToChat = () => {
    if (!onLeaveTool()) return
    setError('')
    setView(current ? 'session' : 'home')
  }

  const handleLogout = async () => {
    const token = getToken()
    if (!token || loggingOut.current) return
    if (!window.confirm('退出登录？登录记录仍保存在服务端，重新登录后可以继续查看。')) return
    loggingOut.current = true
    try {
      await apiLogout()
    } catch {
      /* token 可能已过期，本地照样清掉 */
    } finally {
      loggingOut.current = false
    }
    if (getToken() === token) {
      ensureGuestKey()
      setToken('')
    }
  }

  if (booting) {
    return (
      <div className="boot" role="status">
        <span className="spinner" aria-hidden="true" />
        正在加载…
      </div>
    )
  }

  return (
    <div className="app-shell" data-sidebar-open={sidebarOpen} data-section-open={sectionOpen || undefined}>
      {sectionOpen ? null : <Sidebar
        user={user}
        sessions={sessions}
        activeId={view === 'session' ? current?.session?.session_id : null}
        view={view}
        page={page}
        busyScopes={busyScopes}
        expanded={sidebarOpen}
        narrow={narrow}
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
        onLogout={handleLogout}
      />}
      {!sectionOpen && narrow && sidebarOpen ? <button type="button" tabIndex={-1} className="sidebar-backdrop"
        aria-label="关闭侧边栏" onClick={toggleSidebar} /> : null}

      <div className="doctor-workspace-content" ref={workspaceContent} hidden={sectionOpen}>
        <main ref={mainPanel} className={isChat ? 'app-main app-main-chat' : 'app-main'}
          tabIndex={isChat ? undefined : 0} hidden={!visible || settingsOpen}>
          <ConversationView
            key={chatKey}
            current={current}
            hidden={!isChat || !visible}
            guide={guide}
            busy={busy}
            error={error}
            showGuestScope={Boolean(user) && currentIsGuest}
            onMessage={current ? handleMessage : handleIntake}
            onUpload={handleUpload}
            onReminder={handleReminder}
            onSummary={handleSummary}
            onDelete={() => requestSessionAction('delete', current?.session)}
            onPersonal={(section) => handlePersonal(section, currentIsGuest || !getToken())}
          />

          {view === 'personal' ? (
            <PersonalView key={`${personalSection}:${personalAsGuest}`} initialSection={personalSection} isGuest={personalAsGuest}
              onBack={() => setView(current ? 'session' : 'home')} />
          ) : null}

          {error && !isChat && !isSettings ? (
            <p className="error" role="alert">{error}</p>
          ) : null}
        </main>

        {page === LOGIN_PATH ? <div className="app-main login-host">{children}</div> : null}
      </div>
      {settingsOpen ? (
        <SettingsView
          key={user?.id || 'guest'}
          user={user}
          sessionCount={accountSessions.length}
          archivedSessions={archivedSessions}
          busyScopes={busyScopes}
          deleting={busy}
          deleteError={error}
          onLogin={onLogin}
          onLogout={handleLogout}
          onProfileChange={setUser}
          onRestore={handleRestore}
          onDelete={(session) => requestSessionAction('delete', session)}
          onDeleteAll={handleDeleteAll}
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
    </div>
  )
}
