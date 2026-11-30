// 多孩子总览：一行一个孩子，只呈现计数与最近一次检查，不出现任何判断性文字。

import { PROJECTS, SOURCES, consentLine } from './examDetails.js'

export default function ChildOverview({ rows, canWrite, locked, notice, onOpen, onAdd }) {
  return (
    <section className="tool-overview" aria-labelledby="growth-overview-title">
      <h2 id="growth-overview-title">我的成长册</h2>
      {notice ? <p className="tool-note" role="status">{notice}</p> : null}
      {rows.length ? (
        <ul className="tool-overview-list">
          {rows.map((row) => {
            const latest = row.latest_exam
            return (
              <li key={row.id} className="tool-overview-row">
                <div className="tool-overview-main">
                  <h3>{row.nickname}</h3>
                  <p className="tool-note">
                    共 {row.record_count} 条检查记录 / 待核对 {row.pending_count} 条
                  </p>
                  <p className="tool-note">
                    {latest
                      ? `最近一次：${latest.exam_date} · ${PROJECTS[latest.project]?.label || latest.project} · ${SOURCES[latest.source] || latest.source}`
                      : '还没有检查记录'}
                  </p>
                  {row.consent_version || row.consent_at ? (
                    <p className="tool-note">{consentLine(row)}</p>
                  ) : null}
                </div>
                <div className="tool-actions">
                  <button type="button" className="button" disabled={locked} onClick={() => onOpen(row.id)}>
                    查看时间线
                  </button>
                  {row.record_count === 0 && canWrite ? (
                    <button type="button" className="button tool-secondary" aria-haspopup="dialog" disabled={locked}
                      onClick={() => onAdd(row.id)}>
                      添加检查
                    </button>
                  ) : null}
                </div>
              </li>
            )
          })}
        </ul>
      ) : (
        <p className="tool-note">账号下还没有成长册。{canWrite ? '' : '建册暂未开放。'}</p>
      )}
    </section>
  )
}
