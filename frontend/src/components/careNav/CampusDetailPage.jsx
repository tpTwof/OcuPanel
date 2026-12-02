import { t } from '../../i18n.js'
// 就医导航 · 院区详情：独立页面，从列表点「查看院区详情」跳转进入。
// 全程不要求登录，不读取患者资料；只展示院区事实，不做分级/时限/去向/评分/距离。

import { useEffect, useState } from 'react'

import { fetchCareNavCampus, submitCareNavCorrection } from '../../api.js'
import { CARE_NAV_PATH, DOCTOR_PATH } from '../../routes.js'
import ToolDialog from '../ToolDialog.jsx'
import { failureText } from '../toolFailure.js'
import { canOpenLink, factNotice, factValue, linkPrompt, stateLabel, verificationDetail } from './factText.js'

const LINK_KIND = { booking: '官方预约', notice: '官方公告', contact: '官方联系' }
const PHONE_KIND = { campus: '院区电话', general: '医院总机' }
const DEFAULT_DISCLAIMER = '预约状态以官方渠道为准。'
const EMERGENCY_FALLBACK = '急症入口始终可直接打开，不受本页状态影响。'

export default function CampusDetailPage({ campusId, onNavigate }) {
  const [detail, setDetail] = useState(null)
  const [pendingLink, setPendingLink] = useState(null)
  const [correction, setCorrection] = useState({ fieldKey: '', suggestedText: '', sourceUrl: '' })
  const [correctionResult, setCorrectionResult] = useState(null)
  const [correctionOpen, setCorrectionOpen] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    setBusy('detail')
    setError('')
    setDetail(null)
    fetchCareNavCampus(campusId).then(
      (data) => {
        if (!active) return
        setDetail(data)
        setCorrection({ fieldKey: data.fields?.[0]?.key || '', suggestedText: '', sourceUrl: '' })
      },
      (failure) => { if (active) setError(failureText(failure)) },
    ).finally(() => { if (active) setBusy('') })
    return () => { active = false }
  }, [campusId])

  async function saveCorrection(event) {
    event.preventDefault()
    if (!detail) return
    setBusy('correction')
    setError('')
    try {
      const data = await submitCareNavCorrection({
        campusId: detail.campus_id,
        fieldKey: correction.fieldKey,
        suggestedText: correction.suggestedText,
        sourceUrl: correction.sourceUrl.trim() || null,
      })
      // 只记录待核实内容：现场展示的公开事实不变。
      setCorrectionResult(data)
      setCorrection((previous) => ({ ...previous, suggestedText: '', sourceUrl: '' }))
      setCorrectionOpen(false)
    } catch (failure) {
      setError(failureText(failure))
    } finally {
      setBusy('')
    }
  }

  return (
    <main className="tool-page care-nav care-nav-detail">
      <header className="tool-header">
        <a className="back-link" href={CARE_NAV_PATH} onClick={onNavigate}>{t('← 返回就医导航')}</a>
        <h1>{detail ? detail.campus_name : t('院区详情')}</h1>
        <p className="tool-note">{t(detail?.disclaimer || DEFAULT_DISCLAIMER)}</p>
        <div className="ext-emergency">
          <span>{t(detail?.emergency_note || EMERGENCY_FALLBACK)}</span>
          <a className="button tool-secondary" href={DOCTOR_PATH} onClick={onNavigate}>{t('打开急症入口')}</a>
        </div>
      </header>

      {busy === 'detail' ? <p className="tool-note">{t('正在读取院区详情…')}</p> : null}
      {error && !correctionOpen ? <p className="tool-error" role="alert">{error}</p> : null}

      {detail ? (
        <section className="ext-block" aria-labelledby="care-nav-detail-title">
          <h2 id="care-nav-detail-title">{detail.campus_name}</h2>
          <p>{detail.hospital_name} · {detail.city}{' ' + t('· 内容维护：')}{detail.maintainer_label}</p>
          <p className="tool-note">{t('下次复核：')}{detail.review_due_at}{' ' + t('· 本页更新：')}{detail.data_updated_at}</p>
          <p className="tool-note">{t(detail.notice)}</p>

          <h3>{t('院区事实（逐项核实）')}</h3>
          <ul className="exam-list">
            {detail.fields.map((field) => (
              <li key={field.key} className="ext-fact">
                <div className="tool-heading-row">
                  <strong>{field.label}</strong>
                  <span className="ext-state">{stateLabel(field.verification_state)}</span>
                </div>
                {factValue(field)
                  ? <p>{factValue(field)}</p>
                  : <p className="tool-note">{factNotice(field)}</p>}
                <p className="tool-note">{verificationDetail(field)}</p>
              </li>
            ))}
          </ul>

          <h3>{t('官方入口')}</h3>
          <ul className="exam-list">
            {detail.official_links.map((link, index) => (
              <li key={`${link.label}-${index}`} className="ext-fact">
                <div className="tool-heading-row">
                  <strong>{link.label}（{LINK_KIND[link.link_kind] || t('官方页面')}）</strong>
                  <span className="ext-state">{stateLabel(link.verification_state)}</span>
                </div>
                <p>{t('目标机构：')}{link.target_org}</p>
                <p className="tool-note">{t('网址：')}{link.url}</p>
                <p className="tool-note">{t('适用院区：')}{link.applies_to}{' ' + t('· 核实：')}{link.verified_at}
                  {link.valid_until ? t(' · 有效期至：{v1}', { v1: link.valid_until }) : t(' · 有效期：长期')}</p>
                {canOpenLink(link) ? (
                  <button type="button" className="button tool-secondary"
                    onClick={() => setPendingLink(link)}>{t('核对后打开官方页面')}</button>
                ) : (
                  <p className="tool-note">{t('该入口当前不提供跳转，请通过已核实电话咨询。')}</p>
                )}
              </li>
            ))}
          </ul>

          <h3>{t('咨询电话')}</h3>
          <ul className="exam-list">
            {detail.phones.map((phone, index) => (
              <li key={`${phone.label}-${index}`} className="ext-fact">
                <div className="tool-heading-row">
                  <strong>{phone.label}（{PHONE_KIND[phone.phone_kind] || t('联系电话')}）</strong>
                  <span className="ext-state">{stateLabel(phone.verification_state)}</span>
                </div>
                <p>{phone.number || t('暂不展示，请通过其他已核实渠道核实')}</p>
                <p className="tool-note">{t('出处：')}{phone.source_label}</p>
              </li>
            ))}
          </ul>

          <h3>{t('无障碍信息')}</h3>
          <ul className="exam-list">
            {detail.accessibility.map((item, index) => (
              <li key={`${item.label}-${index}`} className="ext-fact">
                <div className="tool-heading-row">
                  <strong>{item.label}</strong>
                  <span className="ext-state">{stateLabel(item.verification_state)}</span>
                </div>
                <p>{item.detail || t('暂不展示，请向院区服务台核实')}</p>
                <p className="tool-note">{t('出处：')}{item.source_label}</p>
              </li>
            ))}
          </ul>

          <section className="ext-block" aria-labelledby="care-nav-correction-title">
            <h3 id="care-nav-correction-title">{t('发现资料有误？')}</h3>
            <div className="tool-actions">
              <button type="button" className="button tool-secondary" aria-haspopup="dialog"
                onClick={() => { setError(''); setCorrectionOpen(true) }}>{t('提交纠错')}</button>
            </div>
            {correctionOpen ? (
              <ToolDialog title={t('提交纠错')} busy={busy} onClose={() => setCorrectionOpen(false)} compact
                help={t('纠错内容与公开来源会提交核实。核实前，院区页上的公开资料继续按原记录显示。')}
                footerAction={<a href={DOCTOR_PATH} onClick={onNavigate}>{t('打开急症入口')}</a>}>
                <form className="tool-form" onSubmit={saveCorrection}>
                  <fieldset className="tool-form-fields" disabled={Boolean(busy)}>
                    <label>{t('有误字段')}<select value={correction.fieldKey}
                        onChange={(event) => setCorrection((previous) => ({ ...previous, fieldKey: event.target.value }))}>
                        {detail.fields.map((field) => (
                          <option key={field.key} value={field.key}>{field.label}</option>
                        ))}
                      </select>
                    </label>
                    <label>{t('你建议的更正文字')}<textarea value={correction.suggestedText} maxLength={500} required
                        onChange={(event) => setCorrection((previous) => ({ ...previous, suggestedText: event.target.value }))} />
                      <span className="tool-note">{t('请只填写公开资料，勿填姓名、联系方式或问诊内容。')}</span>
                    </label>
                    <label>{t('公开来源链接（选填，请勿填写隐私内容）')}<input value={correction.sourceUrl} maxLength={500}
                        onChange={(event) => setCorrection((previous) => ({ ...previous, sourceUrl: event.target.value }))} />
                    </label>
                    <div className="tool-actions">
                      <button className="button" type="submit">
                        {busy === 'correction' ? t('正在提交…') : t('提交纠错')}
                      </button>
                    </div>
                  </fieldset>
                </form>
                {error ? <p className="tool-error" role="alert">{error}</p> : null}
              </ToolDialog>
            ) : null}
            {correctionResult ? (
              <p className="tool-note" role="status">{t('已受理（')}{correctionResult.state}{t('），受理编号') + ' '}{correctionResult.correction_id}{t('， 约定核实截止') + ' '}{correctionResult.review_due_at}。{t(correctionResult.notice)}
              </p>
            ) : null}
          </section>
        </section>
      ) : null}

      {pendingLink ? (
        <ToolDialog title={t('确认打开官方页面')} onClose={() => setPendingLink(null)} compact
          footerAction={<a href={DOCTOR_PATH} onClick={onNavigate}>{t('打开急症入口')}</a>}>
          <p>{linkPrompt(pendingLink)}</p>
          <div className="tool-actions">
            <button type="button" className="button" onClick={() => {
              const url = pendingLink.url
              setPendingLink(null)
              window.open(url, '_blank', 'noopener,noreferrer')
            }}>{t('确认在新标签打开')}</button>
          </div>
        </ToolDialog>
      ) : null}
    </main>
  )
}
