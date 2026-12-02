import { t } from '../../i18n.js'
import { EDIT_PATH, fallbackTitle, formatAppointment, scopeLabels, sheetPath } from '../../visitPrep/content.js'

import { formatDateTime } from '../../patient/formatTime.js'

export default function VisitSheetList({
  headingRef, scope, token, page, error, busy, onScope, onLogin, onLogout, onRefresh, onLoadMore, onNavigate,
}) {
  return (
    <section className="visit-list tool-no-print">
      <header className="tool-header">
        <h1 tabIndex={-1} ref={headingRef}>{t('我的准备单')}</h1>
        <div className="tool-actions">
          <a className="button" href={EDIT_PATH} onClick={onNavigate}>{t('填写准备单')}</a>
          {token ? <button type="button" className="button tool-secondary" disabled={busy}
            onClick={onLogout}>{t('退出登录')}</button> : null}
        </div>
      </header>
      <nav className="tool-actions" aria-label={t('准备单保存位置')}>
        {Object.entries(scopeLabels).map(([key, label]) => (
          <button key={key} type="button" className={`button${scope === key ? '' : ' tool-secondary'}`}
            aria-pressed={scope === key} onClick={() => onScope(key)}>{t(label)}</button>
        ))}
      </nav>
      {scope === 'local' ? <p className="tool-note">{t('本机记录保存在当前浏览器和完整网址（含协议、主机和端口）。共用浏览器的其他使用者也可能看到，清除站点数据会移除这些记录。')}</p> : null}
      {scope === 'account' && !token ? (
        <div>
          <p>{t('登录后可查看账号准备单。')}</p>
          <button type="button" className="button" onClick={onLogin}>{t('登录')}</button>
        </div>
      ) : null}
      {error ? (
        <div>
          <p className="tool-error" role="alert">{error}</p>
          <button type="button" className="button tool-secondary" onClick={onRefresh}>{t('重试')}</button>
        </div>
      ) : null}
      {page?.items.length ? (
        <ul className="exam-list">
          {page.items.map((sheet) => (
            <li key={sheet.id}>
              <a className="visit-list-title" href={sheetPath(scope, sheet.id)} onClick={onNavigate}>{sheet.title || t(fallbackTitle)}</a>
              {sheet.subject_label ? <span>{sheet.subject_label}</span> : null}
              {sheet.location ? <span>{sheet.location}</span> : null}
              {sheet.appointment ? <time dateTime={sheet.appointment.date}>{formatAppointment(sheet.appointment)}</time> : null}
              <time className="tool-note" dateTime={sheet.updated_at}>{t('保存于') + ' '}{formatDateTime(sheet.updated_at)}</time>
            </li>
          ))}
        </ul>
      ) : page ? <p>{t(scopeLabels[scope])}{t('暂无准备单。')}</p> : null}
      {!page && !error && (scope === 'local' || token) ? <p role="status">{t('正在读取准备单…')}</p> : null}
      {page?.next_cursor ? <button type="button" className="button tool-secondary" disabled={busy}
        onClick={onLoadMore}>{t('加载更多')}</button> : null}
    </section>
  )
}
