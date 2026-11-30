import { useId } from 'react'

const LEVEL_CLASS = {
  emergency: 'level-emergency',
  urgent: 'level-urgent',
  routine: 'level-routine',
  self_care: 'level-self-care',
  undetermined: 'level-undetermined',
}

function CardActions({ busy, onSummary, onReminder }) {
  return (
    <div className="card-actions">
      {onSummary ? <button type="button" className="link-button" onClick={onSummary} disabled={busy}>生成并保存摘要</button> : null}
      <button type="button" className="link-button" onClick={onReminder} disabled={busy}>记录提醒</button>
    </div>
  )
}

export default function ActionCardView({ card, rulesVersion, busy, onSummary, onReminder, readOnly = false }) {
  const headingId = useId()
  if (!card) return null

  const levelClass = LEVEL_CLASS[card.level] || 'level-undetermined'
  const version = card.rules?.[0]?.version || rulesVersion
  const prefix = `${card.level_label}：`
  const headline = card.headline?.startsWith(prefix) ? card.headline.slice(prefix.length) : card.headline || card.level_label
  const actions = <CardActions busy={busy} onSummary={onSummary} onReminder={onReminder} />

  return (
    <section className={`chat-advice ${levelClass}`} aria-labelledby={`${headingId}-advice`}>
      <h2 id={`${headingId}-advice`}>建议</h2>
      <div className="advice-level">
        <strong>{card.level_label}</strong>
        {headline !== card.level_label ? <p>{headline}</p> : null}
      </div>

      {card.timeframe ? <section aria-labelledby={`${headingId}-now`}>
        <h3 id={`${headingId}-now`}>现在怎么做</h3>
        <p className="card-timeframe">{card.timeframe}</p>
        {card.destination ? <p className="card-destination">{card.destination}</p> : null}
      </section> : null}

      {card.self_actions ? <section aria-labelledby={`${headingId}-self`}>
        <h3 id={`${headingId}-self`}>我现在能做什么</h3>
        {card.self_actions.length ? <ul className="action-list">
          {card.self_actions.map((item) => <li key={item}>{item}</li>)}
        </ul> : <p className="muted">请先按上面的建议行动。</p>}
      </section> : null}

      {card.escalation?.length ? <section aria-labelledby={`${headingId}-escalate`}>
        <h3 id={`${headingId}-escalate`}>哪些变化需要更快就医</h3>
        <ul className="escalation-list">
          {card.escalation.map((item) => <li key={item}>{item}</li>)}
        </ul>
      </section> : null}

      {card.narrative ? <section aria-labelledby={`${headingId}-basis`}>
        <h3 id={`${headingId}-basis`}>依据与待补充信息</h3>
        <p>{card.narrative}</p>
        {card.missing?.length ? <ul className="basis-list">
          {card.missing.map((item) => <li key={item.key}>{item.question}</li>)}
        </ul> : null}
        <details className="card-evidence">
          <summary>查看规则与来源</summary>
          <div className="card-evidence-body">
            {card.timeframe_source ? <p className="muted small">时限来源 · {card.timeframe_source}</p> : null}
            <ul className="basis-list">
              {(card.basis || []).map((item) => <li key={item}>{item}</li>)}
            </ul>
            {card.sources?.length ? <ul className="card-sources">
              {card.sources.map((source) => <li key={source.url}>
                <a href={source.url} target="_blank" rel="noreferrer noopener">{source.label}</a>
              </li>)}
            </ul> : null}
            {version ? <p className="muted small">规则版本 {version}{card.degraded ? ' · 解释使用固定说明' : ''}</p> : null}
          </div>
        </details>
      </section> : null}

      {readOnly ? null : (
        card.level === 'emergency' ? <details className="card-evidence card-later-actions">
          <summary>稍后保存或记录</summary>
          {actions}
        </details> : actions
      )}

      {card.narrative ? <p className="card-disclosure">AI 生成 · 供健康信息与就医准备。</p> : null}
    </section>
  )
}
