import { formatCalendarDate } from '../../patient/formatTime.js'
import { t } from '../../i18n.js'
// 门诊宣教与复查服务：机构端（Bearer，按 store_id 隔离）与患者扫码端（公开只读）。
// 草稿与发布版分离：PATCH 只改草稿，响应里的 items 始终是已发布版。
// 机构侧不展示任何患者字段；患者自抄复查医嘱只留本机，服务端不可见。

import { useEffect, useState, useSyncExternalStore } from 'react'

import {
  createClinicGuide, fetchClinicGuideVersions, fetchPublicClinicGuide, fetchStoreStats,
  getToken, patchClinicGuide, publishClinicGuide, subscribeToToken, withdrawClinicGuide,
} from '../../api.js'
import { DOCTOR_PATH, EDIT_PATH } from '../../routes.js'
import ToolDialog from '../ToolDialog.jsx'
import { failureText } from '../toolFailure.js'
import {
  draftReady, formatMoment, guideStatusLabel, itemReady, parseScope, resultLabel,
  scopeText, versionStateLabel,
} from './guideText.js'

const EMPTY_DRAFT = { store_name: '', campus_scope: '', contact_label: '', contact_phone: '' }
const EMPTY_PUBLISH = { campus_scope: '', confirmed_date: '', valid_until: '', contact_phone: '' }
const newItemId = () => `item-${Math.random().toString(36).slice(2, 10)}`
const emptyItem = () => ({ id: newItemId(), key: '', question: '', answer: '', source_label: '' })

function isAuth(failure) {
  return failure?.name === 'AuthError' || failure?.status === 401
}

export default function ClinicGuidePage({ onLogin, onNavigate }) {
  const token = useSyncExternalStore(subscribeToToken, getToken)
  const initialCode = typeof window === 'undefined'
    ? ''
    : new URLSearchParams(window.location.search).get('code') || ''
  const [mode, setMode] = useState(initialCode ? 'public' : 'institution')
  const [editor, setEditor] = useState(null)
  const [code, setCode] = useState(initialCode)
  const [publicGuide, setPublicGuide] = useState(null)
  const [storeId, setStoreId] = useState('')
  const [draftForm, setDraftForm] = useState(EMPTY_DRAFT)
  const [draftItems, setDraftItems] = useState([])
  const [itemsEdited, setItemsEdited] = useState(false)
  const [guide, setGuide] = useState(null)
  const [revision, setRevision] = useState(0)
  const [publishForm, setPublishForm] = useState(EMPTY_PUBLISH)
  const [withdrawForm, setWithdrawForm] = useState({ reason: '', restore_latest_valid: true })
  const [withdrawResult, setWithdrawResult] = useState(null)
  const [versions, setVersions] = useState(null)
  const [stats, setStats] = useState(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [hint, setHint] = useState('')
  const [printText, setPrintText] = useState('')

  useEffect(() => {
    if (token) return
    // 退出登录（含 401 被动登出）收起服务端内容，但草稿仍留在页面里。
    setGuide(null)
    setVersions(null)
    setStats(null)
    setEditor((current) => current === 'public' ? current : null)
  }, [token])

  function openEditor(next) {
    setError('')
    setEditor(next)
  }

  function fail(failure) {
    setError(failureText(failure))
    if (isAuth(failure)) setHint(t('机构端需要重新登录才能保存。你填写的草稿还留在本页。'))
  }

  async function run(key, work) {
    setBusy(key)
    setError('')
    setHint('')
    try {
      return await work()
    } catch (failure) {
      fail(failure)
      return null
    } finally {
      // 只释放自己占用的键：并发请求不能被先结束的那个提前解除禁用。
      setBusy((current) => current === key ? '' : current)
    }
  }

  async function readPublic(event) {
    event?.preventDefault()
    if (!code.trim()) return
    const data = await run('public', () => fetchPublicClinicGuide(code.trim()))
    if (data) {
      setEditor(null)
      setPublicGuide(data)
      const text = (data.print_items || []).map((item) => item.text).join('\n')
      setPrintText(text)
    }
  }

  async function createGuide(event) {
    event.preventDefault()
    if (!token || !storeId.trim() || !draftReady(draftForm)) return
    const data = await run('create', () => createClinicGuide(storeId.trim(), {
      store_name: draftForm.store_name.trim(),
      campus_scope: parseScope(draftForm.campus_scope),
      contact_label: draftForm.contact_label.trim(),
      contact_phone: draftForm.contact_phone.trim(),
    }))
    if (!data) return
    setEditor(null)
    setGuide(data)
    setRevision(data.revision)
    setDraftItems([])
    setItemsEdited(false)
    setPublishForm({
      campus_scope: scopeText(data.campus_scope),
      confirmed_date: '',
      valid_until: '',
      contact_phone: data.contact_phone,
    })
    setHint(t('草稿已创建。发布后患者扫码才会看到内容。'))
  }

  function patchItem(id, field, value) {
    setItemsEdited(true)
    setDraftItems((previous) => previous.map((item) =>
      item.id === id ? { ...item, [field]: value } : item))
  }

  /**
   * 保存草稿：只提交草稿字段。
   * `items` 必须缺省而不是空数组——后端的语义是「非 None 即整体替换」，
   * 没有编辑过条目却发 `[]` 会把服务端已存的草稿条目清空。
   */
  async function saveDraft() {
    if (!guide || !token) return
    const payload = {
      expected_revision: revision,
      store_name: draftForm.store_name.trim() || undefined,
      campus_scope: parseScope(draftForm.campus_scope).length
        ? parseScope(draftForm.campus_scope) : undefined,
      contact_label: draftForm.contact_label.trim() || undefined,
      contact_phone: draftForm.contact_phone.trim() || undefined,
      ...(itemsEdited ? {
        items: draftItems.map((item) => ({
          key: item.key.trim(), question: item.question.trim(),
          answer: item.answer.trim(), source_label: item.source_label.trim(),
        })),
      } : {}),
    }
    const data = await run('draft', () => patchClinicGuide(guide.guide_id, payload))
    if (!data) return
    setEditor(null)
    setGuide(data)
    setRevision(data.revision)
    setItemsEdited(false)
    setPublishForm((previous) => ({ ...previous, contact_phone: data.contact_phone }))
    setHint(t('草稿已保存到修订号 {v1}；患者看到的仍是当前发布版。', { v1: data.revision }))
  }

  async function publish(event) {
    event.preventDefault()
    if (!guide || !token) return
    // 后端对院区范围与两个日期都是硬校验，先在这里说清楚，别把 422 原文丢给机构。
    if (!parseScope(publishForm.campus_scope).length) {
      setError(t('请填写至少一个适用院区。'))
      return
    }
    if (!publishForm.confirmed_date || !publishForm.valid_until) {
      setError(t('请填写核准人确认日期与有效期截止日期。'))
      return
    }
    if (publishForm.valid_until <= publishForm.confirmed_date) {
      setError(t('有效期截止日期必须晚于确认日期。'))
      return
    }
    const data = await run('publish', () => publishClinicGuide(guide.guide_id, {
      expected_revision: revision,
      campus_scope: parseScope(publishForm.campus_scope),
      confirmed_date: publishForm.confirmed_date,
      valid_until: publishForm.valid_until,
      contact_phone: publishForm.contact_phone.trim(),
    }))
    if (!data) return
    setEditor(null)
    setGuide(data)
    setRevision(data.revision)
    setWithdrawResult(null)
    setHint(t('已发布第 {v1} 版。', { v1: data.version }))
  }

  async function withdraw(event) {
    event.preventDefault()
    if (!guide || !token) return
    const data = await run('withdraw', () => withdrawClinicGuide(guide.guide_id, {
      reason: withdrawForm.reason.trim(),
      restore_latest_valid: withdrawForm.restore_latest_valid,
    }))
    if (!data) return
    setEditor(null)
    setWithdrawResult(data)
    setHint(data.status === 'paused'
      ? t('已撤回且暂无可用版本，患者扫码端显示暂停说明。')
      : t('已撤回第 {v1} 版，恢复第 {v2} 版。', { v1: data.withdrawn_version, v2: data.active_version }))
    loadVersions(guide.guide_id)
    loadStats(storeId)
  }

  async function loadVersions(guideId) {
    const data = await run('versions', () => fetchClinicGuideVersions(guideId))
    if (data) setVersions(data)
  }

  async function loadStats(id) {
    const target = (id || storeId).trim()
    if (!target) return
    const data = await run('stats', () => fetchStoreStats(target))
    if (data) setStats(data)
  }

  async function handoffToPrep() {
    if (!printText) return
    try {
      await navigator.clipboard.writeText(printText)
      setHint(t('已复制已发布条目文字。到本机准备单里粘贴到「要带的资料」，再核对打印。'))
    } catch {
      setHint(t('无法自动复制，请手动选中下方文字复制后粘贴到准备单。'))
      return
    }
    onNavigate?.(EDIT_PATH)
  }

  const publishedItems = guide?.items || []
  const closeEditor = () => setEditor(null)
  const errorMessage = error ? <p className="tool-error" role="alert">{error}</p> : null

  return (
    <main className="tool-page clinic-guide">
      <header className="tool-header">
        <h1>{t('门诊宣教与复查服务')}</h1>
        <p>{t('机构维护公开指南，患者扫码只读查看。医院是否预约成功以其官方渠道为准。')}</p>
        <p className="tool-note">{t('患者自抄的复查医嘱只留在本机设备，机构不可见、不可统计。')}</p>
        <div className="ext-emergency">
          <span>{t('出现急症信号请直接使用急症入口，不受本页状态影响。')}</span>
          <a className="button tool-secondary" href={DOCTOR_PATH} onClick={onNavigate}>{t('打开急症入口')}</a>
        </div>
        <div className="tool-actions">
          <button type="button" className={mode === 'institution' ? 'button' : 'button tool-secondary'}
            onClick={() => setMode('institution')}>{t('机构端')}</button>
          <button type="button" className={mode === 'public' ? 'button' : 'button tool-secondary'}
            onClick={() => setMode('public')}>{t('患者扫码端')}</button>
        </div>
      </header>

      {editor ? null : errorMessage}
      {hint ? <p className="tool-note" role="status">{hint}</p> : null}

      {mode === 'institution' ? (
        <section className="ext-block" aria-labelledby="clinic-institution-title">
          <h2 id="clinic-institution-title">{t('机构端')}</h2>
          {!token ? (
            <div className="ext-notice">
              <p>{t('登录后可查看发布的指南。维护指南需要机构账号权限。')}</p>
              <button type="button" className="button" onClick={onLogin}>{t('登录后继续')}</button>
            </div>
          ) : null}

          {token ? <div className="tool-actions">
            <button type="button" className="button" aria-haspopup="dialog" disabled={Boolean(busy)}
              onClick={() => openEditor('create')}>{t('创建指南草稿')}</button>
            {guide ? <>
              <button type="button" className="button tool-secondary" aria-haspopup="dialog" disabled={Boolean(busy)}
                onClick={() => openEditor('draft')}>{t('编辑草稿')}</button>
              <button type="button" className="button tool-secondary" aria-haspopup="dialog" disabled={Boolean(busy)}
                onClick={() => openEditor('publish')}>{t('发布新版本')}</button>
              <button type="button" className="button tool-secondary" aria-haspopup="dialog" disabled={Boolean(busy)}
                onClick={() => openEditor('withdraw')}>{t('撤回当前版本')}</button>
            </> : null}
          </div> : null}

          {editor === 'create' && token ? (
            <ToolDialog title={t('创建指南草稿')} busy={busy} onClose={closeEditor} compact
              help={t('门店归属由入驻时设定。草稿由机构维护，发布后患者可扫码查看。')}>
              <form className="tool-form" onSubmit={createGuide}>
                <fieldset className="tool-form-fields" disabled={Boolean(busy)}>
                  <label>{t('门店 ID')}<input value={storeId} maxLength={80} required
                      onChange={(event) => setStoreId(event.target.value)} />
                  </label>
                  <label>{t('门店展示名')}<input value={draftForm.store_name} maxLength={60} required
                      onChange={(event) => setDraftForm({ ...draftForm, store_name: event.target.value })} />
                  </label>
                  <label>{t('适用院区全称（每行一个，最多 5 项）')}<textarea value={draftForm.campus_scope} rows={3} required
                      onChange={(event) => setDraftForm({ ...draftForm, campus_scope: event.target.value })} />
                  </label>
                  <label>{t('联系方式说明')}<input value={draftForm.contact_label} maxLength={60} required
                      onChange={(event) => setDraftForm({ ...draftForm, contact_label: event.target.value })} />
                  </label>
                  <label>{t('公开联系电话')}<input value={draftForm.contact_phone} maxLength={30} required
                      onChange={(event) => setDraftForm({ ...draftForm, contact_phone: event.target.value })} />
                  </label>
                  <button className="button" type="submit">
                    {busy === 'create' ? t('正在创建…') : t('创建草稿')}
                  </button>
                </fieldset>
              </form>
              {errorMessage}
            </ToolDialog>
          ) : null}

          {guide ? (
            <>
              <div className="ext-notice">
                <p>{t('指南') + ' '}{guide.guide_id} · {guideStatusLabel(guide.status)}{' ' + t('· 当前发布版') + ' '}{guide.version || 0}{' ' + t('· 修订号') + ' '}{revision}</p>
                <p className="tool-note">{t('适用院区：')}{guide.campus_scope.join('、')}</p>
              </div>

              <section className="ext-block" aria-labelledby="clinic-published-title">
                <h3 id="clinic-published-title">{t('患者当前看到的已发布版')}</h3>
                <p className="tool-note">{guide.confirmed_date ? t('确认：{v1}', { v1: guide.confirmed_date }) : t('尚未确认')}
                  {guide.valid_until ? t(' · 有效期至：{v1}', { v1: guide.valid_until }) : ''}
                  {guide.updated_at ? t(' · 更新：{v1}', { v1: formatMoment(guide.updated_at) }) : ''}</p>
                {publishedItems.length === 0 ? <p className="tool-note">{t('还没有已发布条目。')}</p> : null}
                <ul className="exam-list">
                  {publishedItems.map((item) => (
                    <li key={item.key}>
                      <strong>{item.question}</strong>
                      <p>{item.answer}</p>
                      <p className="tool-note">{t('依据：')}{item.source_label}{' ' + t('· 核实：')}{formatCalendarDate(item.verified_at)}</p>
                    </li>
                  ))}
                </ul>
              </section>

              {editor === 'draft' && token ? (
                <ToolDialog title={t('编辑草稿')} busy={busy} onClose={closeEditor}
                  help={t('保存草稿后，患者仍看到当前发布版。发布前请填完每条内容。本次没有改动条目时，保存不会覆盖服务端已存的草稿条目。')}>
                  <fieldset className="tool-form-fields" disabled={Boolean(busy)}>
                    {draftItems.map((item, index) => (
                      <fieldset className="ext-item" key={item.id}>
                        <legend>{t('条目') + ' '}{index + 1}</legend>
                        <label>{t('条目标识')}<input value={item.key} maxLength={40}
                            onChange={(event) => patchItem(item.id, 'key', event.target.value)} />
                        </label>
                        <label>{t('常见问题短句')}<input value={item.question} maxLength={80}
                            onChange={(event) => patchItem(item.id, 'question', event.target.value)} />
                        </label>
                        <label>{t('依据核准后的短答')}<textarea value={item.answer} maxLength={300} rows={2}
                            onChange={(event) => patchItem(item.id, 'answer', event.target.value)} />
                        </label>
                        <label>{t('机构依据说明')}<input value={item.source_label} maxLength={120}
                            onChange={(event) => patchItem(item.id, 'source_label', event.target.value)} />
                        </label>
                        {!itemReady(item) ? <p className="tool-note">{t('本条尚未填写完整。')}</p> : null}
                        <button type="button" className="button tool-secondary"
                          onClick={() => {
                            setItemsEdited(true)
                            setDraftItems((previous) => previous.filter((entry) => entry.id !== item.id))
                          }}>{t('移除本条')}</button>
                      </fieldset>
                    ))}
                    <button type="button" className="button tool-secondary" disabled={draftItems.length >= 5}
                      onClick={() => {
                        setItemsEdited(true)
                        setDraftItems((previous) => [...previous, emptyItem()])
                      }}>{t('添加条目（最多 5 条）')}</button>
                    <button type="button" className="button"
                      onClick={saveDraft}>{busy === 'draft' ? t('正在保存草稿…') : t('保存草稿')}</button>
                  </fieldset>
                  {errorMessage}
                </ToolDialog>
              ) : null}

              {editor === 'publish' && token ? (
                <ToolDialog title={t('发布新版本')} busy={busy} onClose={closeEditor} compact
                  help={t('发布成功后，患者扫码会看到这个版本。')}>
                  <form className="tool-form" onSubmit={publish}>
                    <fieldset className="tool-form-fields" disabled={Boolean(busy)}>
                      <label>{t('适用院区全称（每行一个）')}<textarea rows={3} value={publishForm.campus_scope}
                          onChange={(event) => setPublishForm({ ...publishForm, campus_scope: event.target.value })} />
                      </label>
                      <label>{t('核准人确认日期')}<input type="date" value={publishForm.confirmed_date}
                          onChange={(event) => setPublishForm({ ...publishForm, confirmed_date: event.target.value })} />
                      </label>
                      <label>{t('有效期截止日期')}<input type="date" value={publishForm.valid_until}
                          onChange={(event) => setPublishForm({ ...publishForm, valid_until: event.target.value })} />
                      </label>
                      <label>{t('已核验的门店公开电话')}<input value={publishForm.contact_phone} maxLength={30}
                          onChange={(event) => setPublishForm({ ...publishForm, contact_phone: event.target.value })} />
                      </label>
                    <button className="button" type="submit">
                        {busy === 'publish' ? t('正在发布…') : t('发布版本')}
                      </button>
                    </fieldset>
                  </form>
                  {errorMessage}
                </ToolDialog>
              ) : null}

              {editor === 'withdraw' && token ? (
                <ToolDialog title={t('撤回当前版本')} busy={busy} onClose={closeEditor} compact>
                  <form className="tool-form" onSubmit={withdraw}>
                    <fieldset className="tool-form-fields" disabled={Boolean(busy)}>
                      <label>{t('撤回原因（仅机构侧留痕）')}<input value={withdrawForm.reason} maxLength={200} required
                          onChange={(event) => setWithdrawForm({ ...withdrawForm, reason: event.target.value })} />
                      </label>
                      <label className="tool-check">
                        <input type="checkbox" checked={withdrawForm.restore_latest_valid}
                          onChange={(event) => setWithdrawForm({ ...withdrawForm, restore_latest_valid: event.target.checked })} />{t('恢复最近仍有效且已核准的版本（无历史则显示暂停）')}</label>
                    <button className="button tool-secondary" type="submit">
                        {busy === 'withdraw' ? t('正在撤回…') : t('撤回当前版本')}
                      </button>
                    </fieldset>
                  </form>
                  {errorMessage}
                </ToolDialog>
              ) : null}
              {withdrawResult ? (
                <p className="tool-note" role="status">
                  {withdrawResult.status === 'paused' ? t('暂无可用版本') : t('已恢复第 {v1} 版', { v1: withdrawResult.active_version })}{t('；撤回的是第') + ' '}{withdrawResult.withdrawn_version}{' ' + t('版。')}{withdrawResult.notice}
                </p>
              ) : null}

              <section className="ext-block" aria-labelledby="clinic-history-title">
                <div className="tool-heading-row">
                  <h3 id="clinic-history-title">{t('版本历史')}</h3>
                  <button type="button" className="button tool-secondary" disabled={Boolean(busy)}
                    onClick={() => loadVersions(guide.guide_id)}>{t('刷新版本历史')}</button>
                </div>
                {versions ? (
                  <>
                    <p className="tool-note">{t(versions.notice)}</p>
                    <ul className="exam-list">
                      {versions.items.map((item) => (
                        <li key={item.version}>
                          <strong>{t('第') + ' '}{item.version}{' ' + t('版 ·') + ' '}{versionStateLabel(item.state)}</strong>
                          <p>{t('确认：')}{formatCalendarDate(item.confirmed_date) || '—'}{' ' + t('· 有效期至：')}{formatCalendarDate(item.valid_until) || '—'}</p>
                          <p className="tool-note">{t('发布：')}{formatMoment(item.published_at)}{' ' + t('· 撤回：')}{formatMoment(item.withdrawn_at)}</p>
                        </li>
                      ))}
                    </ul>
                  </>
                ) : null}
              </section>

              <section className="ext-block" aria-labelledby="clinic-stats-title">
                <div className="tool-heading-row">
                  <h3 id="clinic-stats-title">{t('本门店访问汇总')}</h3>
                  <button type="button" className="button tool-secondary" disabled={Boolean(busy)}
                    onClick={() => loadStats(storeId)}>{t('刷新统计')}</button>
                </div>
                {stats ? (
                  <>
                    <p className="tool-note">{t('生成于') + ' '}{formatMoment(stats.generated_at)}。{t(stats.notice)}</p>
                    {stats.items.length === 0 ? <p className="tool-note">{t('暂无访问记录。')}</p> : null}
                    <ul className="exam-list">
                      {stats.items.map((item) => (
                        <li key={`${item.version}-${item.result}`}>{t('第') + ' '}{item.version}{' ' + t('版 ·') + ' '}{resultLabel(item.result)} · {item.count}{' ' + t('次 · 最近') + ' '}{formatMoment(item.last_at)}
                        </li>
                      ))}
                    </ul>
                  </>
                ) : null}
              </section>
            </>
          ) : null}
        </section>
      ) : (
        <section className="ext-block" aria-labelledby="clinic-public-title">
          <h2 id="clinic-public-title">{t('患者扫码端（公开只读）')}</h2>
          <p className="tool-note">{t('无需登录，也不要求账号；失效令牌不会影响本页读取。')}</p>
          <div className="tool-actions">
            <button type="button" className="button" aria-haspopup="dialog" disabled={Boolean(busy)}
              onClick={() => openEditor('public')}>{t('输入指南码')}</button>
          </div>
          {editor === 'public' ? (
            <ToolDialog title={t('读取公开指南')} busy={busy} onClose={closeEditor} compact
              help={t('公开指南可直接读取，无需登录。')}>
              <form className="tool-form" onSubmit={readPublic}>
                <fieldset className="tool-form-fields" disabled={Boolean(busy)}>
                  <label>{t('二维码中的公开指南码')}<input value={code} maxLength={80} required
                      onChange={(event) => setCode(event.target.value)} />
                  </label>
                  <button className="button" type="submit">
                    {busy === 'public' ? t('正在读取…') : t('读取公开指南')}
                  </button>
                </fieldset>
              </form>
              {errorMessage}
            </ToolDialog>
          ) : null}
          {publicGuide ? (
            <div className="ext-notice">
              <h3>{publicGuide.store_name}</h3>
              <p>{guideStatusLabel(publicGuide.status)}
                {publicGuide.version ? t(' · 第 {v1} 版', { v1: publicGuide.version }) : ''}</p>
              <p className="tool-note">{t('适用院区：')}{publicGuide.campus_scope.join('、')}</p>
              <p className="tool-note">{t(publicGuide.disclaimer)}</p>
              <p className="tool-note">{t(publicGuide.emergency_note)}</p>
              <p className="tool-note">{t(publicGuide.notice)}</p>
              <p>{t('联系：')}{publicGuide.contact.label} {publicGuide.contact.phone}</p>
              <p className="tool-note">
                {publicGuide.confirmed_date ? t('确认：{v1}', { v1: publicGuide.confirmed_date }) : ''}
                {publicGuide.valid_until ? t(' · 有效期至：{v1}', { v1: publicGuide.valid_until }) : ''}
              </p>
              {publicGuide.items.map((item) => (
                <section key={item.key} className="ext-fact">
                  <h4>{item.question}</h4>
                  <p>{item.answer}</p>
                  <p className="tool-note">{t('依据：')}{item.source_label}{' ' + t('· 核实：')}{formatCalendarDate(item.verified_at)}</p>
                </section>
              ))}
              {printText ? (
                <div className="ext-block">
                  <h4>{t('带到本机就诊准备单')}</h4>
                  <p className="tool-note">{t('打印件为本机准备单生成，不写入账号；数值请你自行核对医嘱。')}</p>
                  <button type="button" className="button" onClick={handoffToPrep}>{t('复制并打开本机准备单')}</button>
                  <label>{t('已发布的可带走文字（可手动复制）')}<textarea readOnly value={printText} rows={5} />
                  </label>
                </div>
              ) : null}
            </div>
          ) : null}
        </section>
      )}
    </main>
  )
}
