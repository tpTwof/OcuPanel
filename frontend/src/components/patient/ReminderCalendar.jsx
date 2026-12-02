import { t } from '../../i18n.js'
import { useId, useState } from 'react'

import { calendarStart, createCalendarEvent, formatCalendarCopy, prefillCalendarDate } from '../../patient/calendar.js'
import { downloadBlob } from '../../patient/download.js'
import ToolDialog from '../ToolDialog.jsx'

export default function ReminderCalendar({ reminderId, dueText }) {
  const formId = useId()
  const dateHintId = `${formId}-date-hint`
  const timeHintId = `${formId}-time-hint`
  const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState(() => ({ title: t('复查安排'), ...prefillCalendarDate(dueText) }))
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [manualCopy, setManualCopy] = useState('')
  const [busy, setBusy] = useState(false)

  function clearFeedback() {
    setStatus('')
    setError('')
    setManualCopy('')
  }

  function changeField(event) {
    const { name, value, checked, type } = event.currentTarget
    setDraft((current) => ({ ...current, [name]: type === 'checkbox' ? checked : value }))
    clearFeedback()
  }

  async function submit(event) {
    event.preventDefault()
    if (busy) return
    clearFeedback()
    const title = draft.title.trim()
    if (!title) {
      setError(t('请填写日程标题。'))
      return
    }
    const start = calendarStart(draft)
    if (!start) {
      setError(t('请选择设备时区内有效的日期和时间。'))
      return
    }

    if (event.nativeEvent.submitter?.value === 'copy') {
      const text = formatCalendarCopy({ ...draft, title }, timeZone)
      setBusy(true)
      try {
        await navigator.clipboard.writeText(text)
        setStatus(t('已复制安排。你可以在手机日历中手动新建日程。'))
      } catch {
        setManualCopy(text)
        setStatus(t('请选中下方的安排并手动复制。'))
      } finally {
        setBusy(false)
      }
      return
    }

    const content = createCalendarEvent({ reminderId, title, start })
    const file = new File([content], 'ocupanel-event.ics', { type: 'text/calendar' })
    const shareData = { files: [file] }
    if (navigator.share && navigator.canShare?.(shareData)) {
      setBusy(true)
      try {
        await navigator.share(shareData)
        setStatus(t('请在日历中确认保存并设置通知。如果没有日历选项，可以复制安排后手动新建。'))
        return
      } catch (shareError) {
        if (shareError.name === 'AbortError') {
          setStatus(t('你可以重试打开日历文件，或复制安排后手动新建。'))
          return
        }
      } finally {
        setBusy(false)
      }
    }
    downloadBlob(file.name, file)
    setStatus(t('请打开下载的日历文件，在日历中确认保存并设置通知。如果无法打开，可以复制安排后手动新建。'))
  }

  return (
    <div className="reminder-calendar">
      <button type="button" className="button" aria-haspopup="dialog"
        disabled={busy} onClick={() => {
          clearFeedback()
          setOpen(true)
        }}>{t('加入手机日历')}</button>
      {open ? <ToolDialog title={t('核对日历安排')} busy={busy} onClose={() => setOpen(false)} compact>
        <form className="tool-form reminder-calendar-form" aria-busy={busy} onSubmit={submit}>
          <fieldset disabled={busy}>
            <label className="field">
              <span className="field-label">{t('日程标题')}</span>
              <input className="input" name="title" value={draft.title} maxLength={80}
                onChange={changeField} required />
            </label>
            <p className="reminder-calendar-help">{t('想保留更多隐私时，可以改为「个人安排」。')}</p>
            <label className="field">
              <span className="field-label">{t('日期')}</span>
              <input className="input" type="date" name="date" value={draft.date}
                min="0001-01-01" max="9999-12-31" aria-describedby={dateHintId}
                onChange={changeField} required />
            </label>
            <p className="reminder-calendar-help" id={dateHintId}>
              {draft.date ? t('请核对日期。这里的修改只用于本次日历事件。') : t('请选择你希望日历提醒你的日期。')}
            </p>
            <label className="reminder-calendar-all-day">
              <input type="checkbox" name="allDay" checked={draft.allDay} onChange={changeField} />{t('全天')}</label>
            {!draft.allDay ? <>
              <label className="field">
                <span className="field-label">{t('时间')}</span>
                <input className="input" type="time" name="time" value={draft.time}
                  aria-describedby={timeHintId} onChange={changeField} required />
              </label>
              <p className="reminder-calendar-help" id={timeHintId}>{t('设备时区为') + ' '}{timeZone}{t('，请核对时间。')}</p>
            </> : null}
            <div className="button-row">
              <button type="submit" className="button primary">{t('打开日历文件')}</button>
              <button type="submit" className="button" value="copy">{t('复制安排')}</button>
              <button type="button" className="button" onClick={() => setOpen(false)}>{t('取消')}</button>
            </div>
          </fieldset>
          <p className="reminder-calendar-help">{t('保存后，可在手机日历里修改时间、设置通知或删除日程。')}</p>
          {error ? <p className="reminder-calendar-feedback" role="alert">{error}</p> : null}
          <div role="status">
            {status ? <p className="reminder-calendar-feedback">{status}</p> : null}
          </div>
          {manualCopy ? <label className="field">
            <span className="field-label">{t('手动复制安排')}</span>
            <textarea className="input" value={manualCopy} onFocus={(event) => event.currentTarget.select()}
              rows={2} readOnly />
          </label> : null}
        </form>
      </ToolDialog> : null}
    </div>
  )
}
