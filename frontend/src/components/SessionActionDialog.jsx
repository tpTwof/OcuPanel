import { useState } from 'react'

import ToolDialog from './ToolDialog.jsx'

const ACTIONS = {
  archive: {
    title: '归档对话',
    explanation: '归档后可在「设置与隐私 → 已归档对话」中找到并恢复。',
    confirm: '确认归档',
    progress: '正在归档…',
  },
  delete: {
    title: '删除对话',
    explanation: '这次对话及其资料、提醒和摘要会一起删除，无法恢复。',
    confirm: '确认删除',
    progress: '正在删除…',
  },
}

export default function SessionActionDialog({ action, sessionTitle, busy, onConfirm, onClose }) {
  const [error, setError] = useState('')
  const content = ACTIONS[action]

  const submit = async (event) => {
    event.preventDefault()
    if (busy) return
    setError('')
    try {
      if (await onConfirm()) onClose()
    } catch (failure) {
      setError(failure?.message || '暂时无法完成操作，请重试。')
    }
  }

  return (
    <ToolDialog title={content.title} busy={busy} onClose={onClose} compact>
      <form onSubmit={submit} aria-busy={busy}>
        <p className="session-action-title">「{sessionTitle || '未命名问询'}」</p>
        <p className="muted">{content.explanation}</p>
        {error ? <p className="error" role="alert">{error}</p> : null}
        <div className="button-row">
          <button type="submit" className={action === 'delete' ? 'button danger' : 'button primary'} disabled={busy}>
            {busy ? content.progress : content.confirm}
          </button>
          <button type="button" className="button" disabled={busy} onClick={onClose}>取消</button>
        </div>
      </form>
    </ToolDialog>
  )
}
