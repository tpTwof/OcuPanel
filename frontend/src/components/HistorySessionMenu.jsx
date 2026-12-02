import { t } from '../i18n.js'
import { useCallback, useId, useLayoutEffect, useRef } from 'react'

const ICONS = {
  rename: 'M13.5 6.5l4 4 M4 20l1-4 11-11a2.8 2.8 0 0 1 4 4L9 20H4Z',
  pin: 'M15 4l5 5-3 1.5-2.5 4.5v2l-2 2L5 11.5l2-2h2L13.5 7 15 4Z M9 15l-5 5',
  archive: 'M4 9h16v10H4z M3 5h18v4H3z M10 13h4',
  delete: 'M4 7h16 M9 7V4h6v3 M6 7l1 13h10l1-13 M10 11v5 M14 11v5',
}

function positionMenu(menu, trigger) {
  const edge = 8
  const { clientWidth, clientHeight } = document.documentElement
  const { top, right, bottom } = trigger.getBoundingClientRect()
  const { width, height } = menu.getBoundingClientRect()
  const beside = right - 6
  const x = beside + width <= clientWidth - edge ? beside : right - width
  const y = bottom + height + 4 <= clientHeight - edge ? bottom + 4 : top - height - 4
  menu.style.left = `${Math.max(edge, Math.min(x, clientWidth - width - edge))}px`
  menu.style.top = `${Math.max(edge, Math.min(y, clientHeight - height - edge))}px`
}

export default function HistorySessionMenu({ session, title, busy, open, setOpenSessionId, onAction }) {
  const sessionId = session.session_id
  const menuId = useId()
  const trigger = useRef(null)
  const popup = useRef(null)
  const close = useCallback(() => {
    setOpenSessionId((current) => current === sessionId ? null : current)
  }, [sessionId, setOpenSessionId])
  // 关闭时把焦点还给触发按钮：菜单项此刻持有焦点，卸载后焦点会掉到 body。
  const dismiss = useCallback(() => {
    trigger.current?.focus({ preventScroll: true })
    close()
  }, [close])

  useLayoutEffect(() => {
    if (!open) return
    const menu = popup.current
    const anchor = trigger.current
    const history = anchor.closest('.doctor-history')
    const syncClosed = () => { if (!menu.matches(':popover-open')) close() }

    menu.showPopover({ source: anchor })
    positionMenu(menu, anchor)
    menu.querySelector('button:enabled')?.focus({ preventScroll: true })
    menu.addEventListener('toggle', syncClosed)
    history?.addEventListener('scroll', dismiss)
    window.addEventListener('resize', dismiss)
    return () => {
      menu.removeEventListener('toggle', syncClosed)
      history?.removeEventListener('scroll', dismiss)
      window.removeEventListener('resize', dismiss)
      if (menu.matches(':popover-open')) menu.hidePopover()
    }
  }, [open, close, dismiss])

  const items = [
    ['rename', '重命名'],
    ['pin', session.pinned_at ? '取消置顶' : '置顶'],
    ['archive', '归档'],
    ['delete', '删除'],
  ]

  return (
    <>
      <button ref={trigger} type="button" className="nav-button history-actions-toggle"
        aria-label={t('管理对话：{v1}', { v1: title })} aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpenSessionId((current) => current === sessionId ? null : sessionId)}>
        <span aria-hidden="true">⋯</span>
      </button>
      {open ? <div ref={popup} id={menuId} className="history-actions" popover="auto"
        role="group" aria-label={t('对话操作')} onKeyDown={(event) => {
          if (event.key !== 'Escape') return
          event.preventDefault()
          dismiss()
        }}>
        {items.map(([action, label]) => (
          <button key={action} type="button" className={action === 'delete' ? 'nav-button danger' : 'nav-button'}
            aria-haspopup={action === 'pin' ? undefined : 'dialog'} disabled={busy} onClick={() => {
              dismiss()
              onAction(action)
            }}>
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
              strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d={ICONS[action]} />
            </svg>
            {t(label)}
          </button>
        ))}
      </div> : null}
    </>
  )
}
