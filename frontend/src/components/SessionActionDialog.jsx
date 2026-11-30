import ConfirmDialog from './ConfirmDialog.jsx'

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
  const content = ACTIONS[action]
  return (
    <ConfirmDialog
      title={content.title}
      subject={`「${sessionTitle || '未命名问询'}」`}
      detail={content.explanation}
      confirmLabel={content.confirm}
      progressLabel={content.progress}
      danger={action === 'delete'}
      busy={busy}
      onConfirm={onConfirm}
      onClose={onClose}
    />
  )
}
