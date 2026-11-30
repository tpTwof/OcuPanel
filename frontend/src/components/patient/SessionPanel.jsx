import { useId, useState } from 'react'

// 当前对话的管理入口和提醒表单。

function formatTime(value) {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}

export default function SessionPanel({
  current, busy, mode, onClose, onReminder,
  onDelete, onOpenReminder
}) {
  const [reminder, setReminder] = useState({ due_text: '', note: '', source_kind: 'original_order', source_text: '' })
  const fieldId = useId()
  const materials = current?.materials || []
  const orders = (current?.messages || []).flatMap(({ meta }) =>
    (meta?.material_analysis?.quotes || [])
      .filter((quote) => quote.kind === 'original_order')
      .map((quote) => ({ ...quote, materialId: meta.material_id })))

  const submitReminder = async (event) => {
    event.preventDefault()
    if (await onReminder(reminder)) {
      setReminder({ due_text: '', note: '', source_kind: 'original_order', source_text: '' })
    }
  }

  return (
    <section className="chat-session-tools" aria-label="本次对话记录">
      <div className="chat-tools-head">
        <h2 className="section-title">{mode === 'reminder' ? '复查与提醒' : '本次对话记录'}</h2>
        <button type="button" className="link-button" onClick={onClose}>关闭记录面板</button>
      </div>
      {mode === 'records' ? <div className="button-row">
        <button type="button" className="button" onClick={onOpenReminder} disabled={busy}>设一个提醒</button>
        <button type="button" className="button danger" aria-haspopup="dialog"
          onClick={onDelete} disabled={busy}>删除这次记录</button>
      </div> : null}

      {mode === 'reminder' ? (
        <form className="panel" onSubmit={submitReminder}>
          <p className="muted">
            只记录原医嘱写明的时间，或你自己明确的计划。平台记录不代表已接诊、已预约或已到诊。
            涉及停药、换药、加量或剂量不明的安排，请先向开方医生或药师确认。
          </p>
          <label className="field">
            <span className="field-label">时间或日期</span>
            <input
              className="input"
              value={reminder.due_text}
              onChange={(event) => setReminder({ ...reminder, due_text: event.target.value })}
              placeholder="例如：12 月 3 日上午，按复查单"
              disabled={busy}
            />
          </label>
          <label className="field">
            <span className="field-label" id={`${fieldId}-source`}>来源</span>
            <select
              className="input"
              aria-labelledby={`${fieldId}-source`}
              value={reminder.source_kind}
              onChange={(event) => setReminder({
                ...reminder, source_kind: event.target.value, material_id: null, material_line: null, source_text: ''
              })}
              disabled={busy}
            >
              <option value="original_order">原医嘱或复查单上写的</option>
              <option value="patient_plan">我自己定的计划</option>
            </select>
          </label>
          {reminder.source_kind === 'original_order' && orders.length ? <label className="field">
            <span className="field-label" id={`${fieldId}-order`}>引用已保存的原文（可选）</span>
            <select className="input" aria-labelledby={`${fieldId}-order`} disabled={busy}
              value={reminder.material_id ? `${reminder.material_id}:${reminder.material_line}` : ''}
              onChange={(event) => {
                const order = orders.find((item) => `${item.materialId}:${item.line}` === event.target.value)
                setReminder({
                  ...reminder, material_id: order?.materialId || null,
                  material_line: order?.line || null, source_text: ''
                })
              }}>
              <option value="">手动填写原文</option>
              {orders.map((order) => <option key={`${order.materialId}:${order.line}`}
                value={`${order.materialId}:${order.line}`}>
                资料 {order.materialId.slice(0, 8)} 第 {order.line} 行 · {order.text}
              </option>)}
            </select>
          </label> : null}
          {reminder.material_id ? null : (
          <label className="field">
            <span className="field-label">
              {reminder.source_kind === 'original_order' ? '原医嘱原文（必填）' : '备注（可选）'}
            </span>
            <textarea
              className="input"
              rows={2}
              value={reminder.source_text}
              onChange={(event) => setReminder({ ...reminder, source_text: event.target.value })}
              placeholder="例如：三个月后复查眼压"
              disabled={busy}
            />
          </label>
          )}
          <div className="button-row">
            <button className="button primary" type="submit" disabled={busy || !reminder.due_text.trim()}>
              记录提醒
            </button>
            <button className="button" type="button" onClick={onClose} disabled={busy}>
              取消
            </button>
          </div>
        </form>
      ) : null}

      {mode === 'records' && materials.length ? (
        <section className="panel">
          <h2 className="section-title">已保存的资料（只读原文）</h2>
          <ul className="material-list">
            {materials.map((item) => (
              <li key={item.material_id}>
                <p className="muted small">{formatTime(item.created_at)}</p>
                <pre className="material-text">{item.text}</pre>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

    </section>
  )
}
