// 固定急症清单：内容来自服务端 /api/patient/safety 的规则表（EMERGENCY_GUIDE），
// 不经过模型，也不在前端补充判断或改写文案。

export default function SafetyGuide({ guide, compact = false }) {
  const items = guide?.guide || []
  if (!items.length) return null

  return (
    <section className={`safety${compact ? ' safety-compact' : ''}`} aria-labelledby="safety-title">
      <h2 id="safety-title" className="section-title">固定急症清单</h2>
      <ul className="safety-list">
        {items.map((item) => (
          <li key={item.rule_id} className="safety-item">
            <p className="safety-title">{item.title}</p>
           {compact ? null : <p className="safety-signs muted">{item.signs}</p>}
            <p className="safety-action">{item.action}</p>
          </li>
        ))}
      </ul>
      {guide?.escalation_note ? <p className="notice notice-strong">{guide.escalation_note}</p> : null}
      <p className="muted small">
        规则版本 {guide?.rules_version || '—'}。清单来自已发布的规则表，不依赖模型回复。
      </p>
    </section>
  )
}
