import { t } from '../i18n.js'
import { useId, useLayoutEffect, useRef, useState } from 'react'

export default function ToolDialog({ title, busy, onClose, children, help, footerAction, compact }) {
  const dialog = useRef(null)
  const helpArea = useRef(null)
  const titleId = useId()
  const helpId = useId()
  const [hovered, setHovered] = useState(false)
  const [keyboardFocused, setKeyboardFocused] = useState(false)
  const [pinned, setPinned] = useState(false)
  const helpOpen = Boolean(help) && (hovered || keyboardFocused || pinned)

  const closeHelp = () => {
    setHovered(false)
    setKeyboardFocused(false)
    setPinned(false)
  }

  useLayoutEffect(() => {
    const element = dialog.current
    element.showModal()
    return () => element.close()
  }, [])

  return (
    <dialog ref={dialog} className={`tool-dialog tool-no-print${compact ? ' tool-dialog-compact' : ''}`}
      aria-labelledby={titleId} onClick={(event) => {
        if (helpOpen && !helpArea.current?.contains(event.target)) closeHelp()
      }}
      onCancel={(event) => {
        event.preventDefault()
        if (helpOpen) closeHelp()
        else if (!busy) onClose()
      }}>
      <header className="tool-dialog-header">
        <h2 id={titleId}>{title}</h2>
        <button className="tool-dialog-icon" type="button" aria-label={t('关闭')} title={t('关闭')}
          disabled={Boolean(busy)} onClick={onClose}>
          <span aria-hidden="true">×</span>
        </button>
      </header>
      <div className="tool-dialog-body">{children}</div>
      {help || footerAction ? (
        <footer className="tool-dialog-footer">
          {footerAction ? <div className="tool-dialog-shortcut">{footerAction}</div> : null}
          {help ? (
            <div ref={helpArea} className="tool-dialog-help"
              onPointerEnter={(event) => { if (event.pointerType === 'mouse') setHovered(true) }}
              onPointerLeave={() => setHovered(false)}>
              <button className="tool-dialog-icon tool-dialog-help-button" type="button"
                aria-label={t('查看操作说明')} aria-expanded={helpOpen} aria-controls={helpId}
                onFocus={(event) => setKeyboardFocused(event.currentTarget.matches(':focus-visible'))}
                onBlur={() => setKeyboardFocused(false)}
                onClick={() => { if (pinned) closeHelp(); else setPinned(true) }}>
                <span aria-hidden="true">⋯</span>
              </button>
              <div className="tool-dialog-help-panel" id={helpId} role="note" aria-label={t('操作说明')} hidden={!helpOpen}>
                {help}
              </div>
            </div>
          ) : null}
        </footer>
      ) : null}
    </dialog>
  )
}
