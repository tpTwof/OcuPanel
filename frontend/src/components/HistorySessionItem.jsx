import { t } from '../i18n.js'
import { useLayoutEffect, useRef, useState } from 'react'

import HistorySessionMenu from './HistorySessionMenu.jsx'
import ToolDialog from './ToolDialog.jsx'

export default function HistorySessionItem({
  session, active, busy, openingDisabled, actionsOpen, setOpenSessionId, onSelect, onRename,
  onPin, onArchive, onDelete
}) {
  const renameInput = useRef(null)
  const [renaming, setRenaming] = useState(false)
  const [title, setTitle] = useState('')
  const [error, setError] = useState('')
  const displayTitle = session.title || t('未命名问询')

  useLayoutEffect(() => {
    if (renaming) renameInput.current?.focus()
  }, [renaming])

  const selectAction = (action) => {
    switch (action) {
      case 'rename':
        setTitle(session.title || '')
        setError('')
        setRenaming(true)
        break
      case 'pin':
        onPin(session, !session.pinned_at)
        break
      case 'archive':
        onArchive(session)
        break
      case 'delete':
        onDelete(session)
        break
    }
  }

  const submitRename = async (event) => {
    event.preventDefault()
    if (busy) return
    const nextTitle = title.trim()
    if (!nextTitle || Array.from(nextTitle).length > 60) {
      setError(t('标题须为 1 至 60 个字符。'))
      return
    }
    setError('')
    try {
      if (await onRename(session.session_id, nextTitle)) setRenaming(false)
    } catch (err) {
      setError(err?.message || t('暂时无法重命名，请重试。'))
    }
  }

  return (
    <li className={active ? 'history-entry is-active' : 'history-entry'}>
      <button type="button" className="history-item"
        aria-current={active ? 'true' : undefined} title={displayTitle} disabled={openingDisabled}
        onClick={() => onSelect(session.session_id)}>
        <span className="history-title">{displayTitle}</span>
      </button>
      <HistorySessionMenu session={session} title={displayTitle} busy={busy}
        open={actionsOpen} setOpenSessionId={setOpenSessionId} onAction={selectAction} />
      {renaming ? (
        <ToolDialog title={t('重命名对话')} busy={busy} onClose={() => setRenaming(false)} compact>
          <form onSubmit={submitRename}>
            <label className="field">
              <span className="field-label">{t('对话标题')}</span>
              <input className="input" ref={renameInput} value={title} disabled={busy}
                onChange={(event) => setTitle(event.target.value)} />
            </label>
            {error ? <p className="error" role="alert">{error}</p> : null}
            <div className="button-row">
              <button type="submit" className="button primary" disabled={busy}>{busy ? t('正在保存…') : t('保存')}</button>
              <button type="button" className="button" disabled={busy} onClick={() => setRenaming(false)}>{t('取消')}</button>
            </div>
          </form>
        </ToolDialog>
      ) : null}
    </li>
  )
}
