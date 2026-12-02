import { t } from '../../i18n.js'
import { fallbackTitle, formatAppointment, hasPrintableContent, limits, makeItem } from '../../visitPrep/content.js'

export function VisitSheetContent({ content, headingRef }) {
  const { title, subject_label, location, appointment, questions } = content
  const items = content.items.filter((item) => item.included)
  return (
    <>
      <h1 tabIndex={-1} ref={headingRef}>{title || t(fallbackTitle)}</h1>
      <p className="tool-note">{t('个人整理')}</p>
      {subject_label || location || appointment ? (
        <dl className="visit-details">
          {subject_label ? <div><dt>{t('就诊对象')}</dt><dd>{subject_label}</dd></div> : null}
          {location ? <div><dt>{t('医院、院区或地址')}</dt><dd>{location}</dd></div> : null}
          {appointment ? <div><dt>{t('预约时间')}</dt><dd>{formatAppointment(appointment)}</dd></div> : null}
        </dl>
      ) : null}
      {items.length ? (
        <section>
          <h2>{t('要带的资料和物品')}</h2>
          <ul className="visit-print-items">
            {items.map(({ id, text }) => <li key={id}><span aria-hidden="true">□</span> {text}</li>)}
          </ul>
        </section>
      ) : null}
      {questions.length ? (
        <section>
          <h2>{t('想问医生')}</h2>
          <ol>{questions.map((question, index) => <li key={index}>{question}</li>)}</ol>
        </section>
      ) : null}
      {!hasPrintableContent(content) ? <p>{t('填写就诊安排、添加问题或勾选物品后，即可打印清单。')}</p> : null}
    </>
  )
}

export function VisitSheetFields({ draft, onChange }) {
  const setText = (field) => (event) => onChange({ [field]: event.target.value })
  const addItem = (event) => {
    event.preventDefault()
    const text = draft.newItem.trim()
    if (text && draft.items.length < limits.items) {
      onChange({ items: [...draft.items, makeItem(text, true)], newItem: '' })
    }
  }

  return (
    <div className="tool-form-fields">
      <section className="tool-form" aria-labelledby="visit-details">
        <h2 id="visit-details">{t('就诊安排')}</h2>
        <div className="tool-fields">
          <label>{t('标题')}<input value={draft.title} onChange={setText('title')} maxLength={limits.title} autoComplete="off" /></label>
          <label>{t('就诊对象称呼')}<input value={draft.subject_label} onChange={setText('subject_label')} maxLength={limits.subject_label} autoComplete="off" /></label>
          <div className="visit-location">
            <label htmlFor="visit-location">{t('医院、院区或地址')}</label>
            <textarea id="visit-location" rows="2" value={draft.location}
              onChange={setText('location')} maxLength={limits.location} autoComplete="off" />
          </div>
          <label>{t('预约日期')}<input type="date" value={draft.date} onChange={setText('date')} max="9999-12-31" /></label>
          <label>{t('预约时间')}<input type="time" value={draft.time} onChange={setText('time')} /></label>
        </div>
      </section>
      <section className="tool-form" aria-labelledby="visit-items">
        <h2 id="visit-items">{t('要带的资料和物品')}</h2>
        <ul className="visit-items">
          {draft.items.map((item) => (
            <li key={item.id}>
              <label className="tool-check">
                <input type="checkbox" checked={item.included} onChange={(event) => {
                  const included = event.target.checked
                  onChange({ items: draft.items.map((entry) => entry.id === item.id ? { ...entry, included } : entry) })
                }} />
                {item.text}
              </label>
              <button type="button" className="button tool-secondary" aria-label={t('移除 {v1}', { v1: item.text })}
                onClick={() => onChange({ items: draft.items.filter(({ id }) => id !== item.id) })}>{t('移除')}</button>
            </li>
          ))}
        </ul>
        <form className="tool-actions visit-add" onSubmit={addItem}>
          <label>{t('自定义物品')}<input value={draft.newItem} onChange={setText('newItem')}
            maxLength={limits.item} autoComplete="off" /></label>
          <button type="submit" className="button tool-secondary"
            disabled={!draft.newItem.trim() || draft.items.length >= limits.items}>{t('添加物品')}</button>
        </form>
        {draft.items.length >= limits.items ? <p className="tool-note">{t('要添加物品，请先将清单减至 50 项以内。')}</p> : null}
      </section>
      <section className="tool-form" aria-labelledby="visit-questions">
        <h2 id="visit-questions">{t('想问医生')}</h2>
        {draft.questions.map((question, index) => (
          <div key={index}>
            <label htmlFor={`visit-question-${index}`}>{t('问题') + ' '}{index + 1}{t('（选填）')}</label>
            <textarea id={`visit-question-${index}`} rows="2" value={question} maxLength={limits.question} onChange={(event) => {
              const text = event.target.value
              onChange({ questions: draft.questions.map((entry, position) => position === index ? text : entry) })
            }} />
          </div>
        ))}
      </section>
    </div>
  )
}

export function AccountAuthorization({ onConfirm, onCancel, busy }) {
  return (
    <form className="tool-form" onSubmit={(event) => {
      event.preventDefault()
      const data = new FormData(event.currentTarget)
      if (data.get('confirmed')) onConfirm(data.get('role'))
    }}>
      <p>{t('准备单内容将保存在 OcuPanel 服务端，登录同一账号可在其他设备查看。可在「我的准备单」删除。')}</p>
      <p>{t('请核对就诊对象与准备单内容。监护人代填的准备单可保存到本机。')}</p>
      <div>
        <label htmlFor="visit-authorization-role">{t('你与就诊对象的关系')}</label>
        <select id="visit-authorization-role" name="role" defaultValue="self" disabled={busy}>
          <option value="self">{t('本人')}</option>
          <option value="authorized_adult">{t('受托代成年家属填写')}</option>
        </select>
      </div>
      <label className="tool-check">
        <input type="checkbox" name="confirmed" required disabled={busy} />{t('我已阅读账号保存说明，并确认是本人或已获得该成年就诊对象授权。')}</label>
      <div className="tool-actions">
        <button type="submit" className="button" disabled={busy}>{t('确认并保存到账号')}</button>
        <button type="button" className="button tool-secondary" disabled={busy} onClick={onCancel}>{t('取消')}</button>
      </div>
    </form>
  )
}
