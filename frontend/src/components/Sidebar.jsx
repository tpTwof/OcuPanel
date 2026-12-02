import { t } from '../i18n.js'
import { formatHistoryMonth } from '../patient/formatTime.js'
import { useEffect, useMemo, useRef, useState } from 'react'

import { groupSessionHistory } from '../patient/sessionHistory.js'
import { HOME_PATH } from '../routes.js'
import { useScrollIndicator } from '../useScrollIndicator.js'
import AccountAvatar from './account/AccountAvatar.jsx'
import HistorySessionItem from './HistorySessionItem.jsx'

export default function Sidebar({
  user,
  sessions,
  activeId,
  view,
  page,
  busyScopes,
  expanded,
  narrow,
  onToggle,
  onNavigate,
  onNew,
  onPersonal,
  onSelect,
  onRename,
  onPin,
  onArchive,
  onDelete,
  onOpenTools,
  onOpenSettings,
  onLogin,
  onLogout
}) {
  const [actionSessionId, setActionSessionId] = useState(null)
  const [moreOpen, setMoreOpen] = useState(false)
  const [historyDate, setHistoryDate] = useState(() => new Date())
  const historyGroups = useMemo(() => groupSessionHistory(sessions, historyDate), [sessions, historyDate])
  const footer = useRef(null)
  const moreButton = useRef(null)
  const sidebarToggle = useRef(null)
  const sidebar = useRef(null)
  // 会话列表：滚动时显示圆角位置指示条，停下 650ms 后自动隐藏。
  const { area: history, thumb: historyThumb } = useScrollIndicator(650)

  useEffect(() => {
    if (!expanded) return undefined

    let resetAtMidnight
    const refreshHistoryDate = () => {
      window.clearTimeout(resetAtMidnight)
      const now = new Date()
      setHistoryDate(now)
      const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1)
      resetAtMidnight = window.setTimeout(refreshHistoryDate, midnight - now)
    }

    refreshHistoryDate()
    window.addEventListener('focus', refreshHistoryDate)
    return () => {
      window.clearTimeout(resetAtMidnight)
      window.removeEventListener('focus', refreshHistoryDate)
    }
  }, [expanded])

  useEffect(() => {
    if (!expanded || (!moreOpen && !narrow)) return undefined
    const onPointer = (event) => {
      if (!footer.current?.contains(event.target)) setMoreOpen(false)
    }
    const onKey = (event) => {
      if (event.key !== 'Escape' || event.defaultPrevented || actionSessionId
        || document.querySelector('dialog[open]')) return
      // 桌面：只有焦点在侧栏里才收侧栏，别把对话输入框里的 Esc 也吃掉。
      if (!narrow && !sidebar.current?.contains(event.target)) return
      if (moreOpen) {
        setMoreOpen(false)
        moreButton.current?.focus()
      } else {
        onToggle()
        sidebarToggle.current?.focus()
      }
    }
    document.addEventListener('pointerdown', onPointer)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onPointer)
      document.removeEventListener('keydown', onKey)
    }
  }, [expanded, narrow, moreOpen, actionSessionId, onToggle])

  const navigate = (action) => {
    setMoreOpen(false)
    setActionSessionId(null)
    if (narrow && expanded) {
      onToggle()
      sidebarToggle.current?.focus()
    }
    action()
  }

  return (
    <nav ref={sidebar} className={`workspace-rail doctor-sidebar${expanded ? '' : ' doctor-sidebar-compact'}`}
      aria-label={t('AI 医生导航')}>
      <div className="doctor-sidebar-heading">
        <a href={HOME_PATH} className="brand" aria-label={t('OcuPanel · AI 医生')}
          onClick={(event) => navigate(() => onNavigate(event))}>
          {expanded ? <span className="brand-name">OcuPanel</span> : null}
        </a>
        <div className="doctor-sidebar-controls">
          <button ref={sidebarToggle} type="button" className="nav-button sidebar-icon-button"
            aria-label={expanded ? t('收起侧边栏') : t('展开侧边栏')}
            title={expanded ? t('收起侧边栏') : t('展开侧边栏')} aria-expanded={expanded}
            aria-controls="doctor-history" onClick={() => {
              setActionSessionId(null)
              setMoreOpen(false)
              onToggle()
            }}>
            <svg className="sidebar-toggle-icon" viewBox="0 0 18 18" width="18" height="18"
              fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round"
              strokeLinejoin="round" aria-hidden="true">
              <rect x="1.5" y="2.5" width="15" height="13" rx="4.5" />
              <path d="M6.5 2.5v13" />
            </svg>
          </button>
          <button type="button" className={expanded ? 'nav-button doctor-new' : 'nav-button sidebar-icon-button'}
            aria-label={t('新建对话')} title={expanded ? undefined : t('新建对话')} onClick={() => navigate(onNew)}>
            {expanded ? t('新建对话') : <span aria-hidden="true">+</span>}
          </button>
        </div>
      </div>

      <div className="doctor-history-frame" hidden={!expanded}>
        <div className="doctor-history" id="doctor-history" ref={history}>
          <h2 className="sidebar-title">{t('对话记录')}</h2>
          {historyGroups.length ? historyGroups.map((group) => (
            <div className="history-group" key={group.label}>
              <h3 className="history-group-title">{t(formatHistoryMonth(group.label))}</h3>
              <ul className="history-list">
                {group.sessions.map((item) => {
                  const id = item.session_id
                  const openingDisabled = busyScopes.has(`change:${id}`) || busyScopes.has('settings')
                  return (
                    <HistorySessionItem key={id} session={item} active={id === activeId && page === HOME_PATH}
                      actionsOpen={id === actionSessionId} openingDisabled={openingDisabled}
                      busy={openingDisabled || busyScopes.has(id) || busyScopes.has(`open:${id}`)}
                      setOpenSessionId={setActionSessionId}
                      onSelect={() => navigate(() => onSelect(id))} onRename={onRename}
                      onPin={onPin} onArchive={onArchive} onDelete={onDelete} />
                  )
                })}
              </ul>
            </div>
          )) : <p className="muted small">{t('开始问询后，记录会出现在这里。')}</p>}
        </div>
        <span className="doctor-history-thumb" ref={historyThumb} aria-hidden="true" />
      </div>

      <div className="sidebar-footer" ref={footer} hidden={!expanded}>
        <button type="button" className="nav-button sidebar-account-toggle" ref={moreButton}
          aria-label={t('更多工作区操作')} title={t('更多工作区操作')} aria-expanded={moreOpen}
          aria-controls="doctor-sidebar-more" onClick={() => setMoreOpen((open) => !open)}>
          <AccountAvatar user={user} />
          <span aria-hidden="true">⋯</span>
        </button>
        <div className="doctor-sidebar-links" id="doctor-sidebar-more" hidden={!moreOpen}>
          <button type="button" className="nav-button" onClick={() => navigate(onOpenTools)}>{t('就医工具')}</button>
          <button type="button" className="nav-button"
            aria-current={view === 'personal' && page === HOME_PATH ? 'page' : undefined}
            onClick={() => navigate(onPersonal)}>{t('摘要与日历')}</button>
          <button type="button" className="nav-button" onClick={() => navigate(onOpenSettings)}>{t('设置与隐私')}</button>
          <button type="button" className="nav-button" onClick={() => navigate(user ? onLogout : onLogin)}>
            {user ? t('退出登录') : t('登录或注册')}
          </button>
        </div>
      </div>
    </nav>
  )
}
