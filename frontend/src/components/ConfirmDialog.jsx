import { t } from '../i18n.js'
// 通用的破坏性操作确认框：替代 window.confirm，
// 保留对话框、焦点与键盘操作，请求期间禁用按钮，失败时把原因留在框里。

import { useEffect, useRef, useState } from 'react'

import ToolDialog from './ToolDialog.jsx'

/**
 * @param {object} props
 * @param {string} props.title 对话框标题
 * @param {React.ReactNode} props.detail 说明这次操作会发生什么
 * @param {React.ReactNode} [props.subject] 操作对象（如会话标题），显示在说明之前
 * @param {string} props.confirmLabel 确认按钮文字
 * @param {string} [props.progressLabel] 请求进行中的文字
 * @param {boolean} [props.danger] 使用危险样式
 * @param {boolean} [props.busy] 外部锁（例如父组件正在忙）
 * @param {() => Promise<boolean|void>} props.onConfirm 返回 false 表示保持对话框打开
 * @param {() => void} props.onClose 关闭
 */
export default function ConfirmDialog({
  title, detail, subject, confirmLabel, progressLabel, danger = true, busy = false, onConfirm, onClose,
}) {
  const [error, setError] = useState('')
  const [working, setWorking] = useState(false)
  const cancel = useRef(null)
  const pending = busy || working

  // 原生 <dialog> 会先把焦点放到右上角的关闭按钮上；破坏性操作默认落在「取消」更安全。
  // 用 useEffect（在 ToolDialog 的 showModal 之后）确保不被覆盖。
  useEffect(() => { cancel.current?.focus() }, [])

  const submit = async (event) => {
    event.preventDefault()
    if (pending) return
    setError('')
    setWorking(true)
    try {
      const outcome = await onConfirm()
      if (outcome !== false) onClose()
    } catch (failure) {
      setError(failure?.message || t('暂时无法完成操作，请重试。'))
    } finally {
      setWorking(false)
    }
  }

  return (
    <ToolDialog title={title} busy={pending} onClose={onClose} compact>
      <form onSubmit={submit} aria-busy={pending}>
        {subject ? <p className="session-action-title">{subject}</p> : null}
        <p className="muted">{detail}</p>
        {error ? <p className="error" role="alert">{error}</p> : null}
        <div className="button-row">
          <button type="submit" className={danger ? 'button danger' : 'button primary'} disabled={pending}>
            {pending ? (progressLabel || t('正在处理…')) : confirmLabel}
          </button>
          {/* 破坏性操作默认把焦点放在取消上，避免一个回车就删掉。 */}
          <button ref={cancel} type="button" className="button" disabled={pending} onClick={onClose}>{t('取消')}</button>
        </div>
      </form>
    </ToolDialog>
  )
}
