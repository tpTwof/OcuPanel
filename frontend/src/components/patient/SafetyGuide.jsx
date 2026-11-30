// 首屏急症清单：随时可看，不需要登录，也不依赖模型。
// 内容来自服务端 /api/patient/safety（缓存到本地），首次加载失败时用内置副本。

export default function SafetyGuide({ guide, compact = false }) {
  const items = guide?.guide || []
  if (!items.length) return null

  return (
    <section className={`safety ${compact ? 'safety-compact' : ''}`} aria-labelledby="safety-title">
      <h2 id="safety-title" className="section-title">
        这些情况不要等：直接去急诊
      </h2>
      <ul className="safety-list">
        {items.map((item) => (
          <li key={item.rule_id} className="safety-item">
            <p className="safety-title">{item.title}</p>
            <p className="safety-signs muted">{item.signs}</p>
            <p className="safety-action">{item.action}</p>
          </li>
        ))}
      </ul>
      {guide?.escalation_note ? (
        <p className="notice notice-strong">{guide.escalation_note}</p>
      ) : null}
      <p className="muted small">
        规则版本 {guide?.rules_version || '—'}。这份清单是固定内容，不依赖网络请求结果。
      </p>
    </section>
  )
}
