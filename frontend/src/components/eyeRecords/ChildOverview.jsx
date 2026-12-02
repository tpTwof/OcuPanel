import { formatCalendarDate } from '../../patient/formatTime.js'
import { t } from '../../i18n.js'
// 多孩子总览：一行一个孩子，只呈现计数与最近一次检查，不出现任何判断性文字。

import { PROJECTS, SOURCES, consentLine } from './examDetails.js'

export default function ChildOverview({ rows, canWrite, locked, notice, onOpen, onAdd }) {
  return (
    <section className="tool-overview" aria-labelledby="growth-overview-title">
      <h2 id="growth-overview-title">{t('我的成长册')}</h2>
      {notice ? <p className="tool-note" role="status">{notice}</p> : null}
      {rows.length ? (
        <ul className="tool-overview-list">
          {rows.map((row) => {
            const latest = row.latest_exam
            return (
              <li key={row.id} className="tool-overview-row">
                <div className="tool-overview-main">
                  <h3>{row.nickname}</h3>
                  <p className="tool-note">{t('共') + ' '}{row.record_count}{' ' + t('条检查记录 / 待核对') + ' '}{row.pending_count}{' ' + t('条')}</p>
                  <p className="tool-note">
                    {latest
                      ? t('最近一次：{v1} · {v2} · {v3}', { v1: formatCalendarDate(latest.exam_date), v2: t(PROJECTS[latest.project]?.label) || latest.project, v3: t(SOURCES[latest.source]) || latest.source })
                      : t('还没有检查记录')}
                  </p>
                  {row.consent_version || row.consent_at ? (
                    <p className="tool-note">{consentLine(row)}</p>
                  ) : null}
                </div>
                <div className="tool-actions">
                  <button type="button" className="button" disabled={locked} onClick={() => onOpen(row.id)}>{t('查看时间线')}</button>
                  {row.record_count === 0 && canWrite ? (
                    <button type="button" className="button tool-secondary" aria-haspopup="dialog" disabled={locked}
                      onClick={() => onAdd(row.id)}>{t('添加检查')}</button>
                  ) : null}
                </div>
              </li>
            )
          })}
        </ul>
      ) : (
        <p className="tool-note">{t('账号下还没有成长册。')}{canWrite ? '' : t('建册暂未开放。')}</p>
      )}
    </section>
  )
}
