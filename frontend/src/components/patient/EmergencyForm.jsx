import { useId } from 'react'

export default function EmergencyForm({ guide, onSubmit, busy, onCancel }) {
  const titleId = useId()

  return (
    <section className="chat-emergency-options" aria-labelledby={titleId}>
      <h3 id={titleId}>现在有以下哪种情况？</h3>
      <p className="notice notice-strong">{guide?.escalation_note}</p>
      <ul className="flag-list">
        {(guide?.guide || []).map((item) => (
          <li key={item.flag}>
            <button type="button" className="flag" disabled={busy}
              onClick={() => onSubmit({ flags: [item.flag] })}>
              <span className="flag-title">{item.title}</span>
              <span className="flag-action">{item.action}</span>
            </button>
          </li>
        ))}
      </ul>
      <button type="button" className="link-button" onClick={onCancel}>收起急症选项</button>
    </section>
  )
}
