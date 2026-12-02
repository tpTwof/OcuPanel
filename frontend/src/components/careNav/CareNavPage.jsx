import { t } from '../../i18n.js'
// 就医导航：公开查询院区事实。全程不要求登录，不读取患者资料。
// 页面只展示「哪个院区、从哪进、官方预约渠道、地址电话」，不做分级/时限/去向/评分/距离。
// 院区详情不再在列表下展开，而是跳转到专门的详情页。

import { useEffect, useState } from 'react'

import {
  fetchCareNavCities, searchCareNavCampuses,
} from '../../api.js'
import { DOCTOR_PATH, campusDetailPath } from '../../routes.js'
import ToolDialog from '../ToolDialog.jsx'
import { failureText } from '../toolFailure.js'
import { stateLabel } from './factText.js'

const EMERGENCY_FALLBACK = '急症入口始终可直接打开，不受本页状态影响。'

export default function CareNavPage({ onNavigate }) {
  const [cities, setCities] = useState(null)
  const [city, setCity] = useState('')
  const [query, setQuery] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  const [results, setResults] = useState(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    fetchCareNavCities().then(
      (data) => {
        if (!active) return
        setCities(data)
        setCity((previous) => previous || data.cities?.[0]?.city || '')
      },
      (failure) => { if (active) setCities({ error: failureText(failure) }) },
    )
    return () => { active = false }
  }, [])

  async function search(criteria, offset = 0) {
    if (!criteria.city || busy) return
    setBusy('search')
    setError('')
    try {
      const data = await searchCareNavCampuses({ ...criteria, offset })
      setResults((previous) => offset && previous
        ? { ...data, criteria, items: [...previous.items, ...data.items] }
        : { ...data, criteria })
      setSearchOpen(false)
    } catch (failure) {
      setError(failureText(failure))
    } finally {
      setBusy('')
    }
  }

  return (
    <main className="tool-page care-nav">
      <header className="tool-header">
        <h1>{t('就医导航')}</h1>
        <p>{t('选城市、查院区，核对官方公开的院区事实与预约入口。')}</p>
        <p className="tool-note">{t('预约状态以官方渠道为准。')}</p>
        <div className="ext-emergency">
          <span>{t(EMERGENCY_FALLBACK)}</span>
          <a className="button tool-secondary" href={DOCTOR_PATH} onClick={onNavigate}>{t('打开急症入口')}</a>
        </div>
      </header>

      <section className="ext-block" aria-labelledby="care-nav-search-title">
        <h2 id="care-nav-search-title">{t('选择城市并搜索院区')}</h2>
        {cities?.error ? <p className="tool-error" role="alert">{cities.error}</p> : null}
        {cities && !cities.error ? (
          <p className="tool-note">{t('资料来源：')}{t(cities.source_label)}{' ' + t('· 更新时间：')}{cities.updated_at}{' ' + t('· 版本：')}{cities.rule_version}
          </p>
        ) : null}
        <div className="tool-actions">
          <button className="button" type="button" aria-haspopup="dialog" disabled={!city || Boolean(busy)}
            onClick={() => { setError(''); setSearchOpen(true) }}>{t('搜索院区')}</button>
        </div>
        {searchOpen ? (
          <ToolDialog title={t('搜索院区')} busy={busy} onClose={() => setSearchOpen(false)} compact
            help={t('可以只选城市查看院区，也可以用医院名、曾用名或院区名缩小范围。')}
            footerAction={<a href={DOCTOR_PATH} onClick={onNavigate}>{t('打开急症入口')}</a>}>
            <form className="tool-form" onSubmit={(event) => {
              event.preventDefault()
              void search({ city, q: query.trim() })
            }}>
              <fieldset className="tool-form-fields tool-fields" disabled={Boolean(busy)}>
                <label>{t('城市')}<select value={city} onChange={(event) => setCity(event.target.value)}>
                    {(cities?.cities || []).map((item) => (
                      <option key={item.city} value={item.city}>{item.city}（{item.hospital_count}{' ' + t('家医院）')}</option>
                    ))}
                  </select>
                </label>
                <label>{t('医院名、曾用名或院区名（可留空）')}<input value={query} maxLength={60} placeholder={t('例如：市一医院')}
                    onChange={(event) => setQuery(event.target.value)} />
                </label>
                <button className="button" type="submit" disabled={!city}>
                  {busy === 'search' ? t('正在查找…') : t('搜索院区')}
                </button>
              </fieldset>
            </form>
            {error ? <p className="tool-error" role="alert">{error}</p> : null}
          </ToolDialog>
        ) : null}

        {results ? (
          <div className="ext-results">
            <p className="tool-note">{results.criteria.city}{results.criteria.q ? ` · ${results.criteria.q}` : ''}{' ' + t('· 共') + ' '}{results.total}{' ' + t('个院区 · 更新于') + ' '}{results.updated_at}</p>
            <p className="tool-note">{t(results.notice)}</p>
            <ul className="exam-list">
              {results.items.map((item) => (
                <li key={item.campus_id}>
                  <div className="tool-heading-row">
                    <strong>{item.campus_name}</strong>
                    <span className="ext-state">{stateLabel(item.verification_state)}</span>
                  </div>
                  <p>{item.hospital_name} · {item.city}</p>
                  <p className="tool-note">
                    {item.verification_state === 'verified'
                      ? (item.address || t('地址暂未公布'))
                      : t('地址暂不展示（{v1}）', { v1: stateLabel(item.verification_state) })}
                  </p>
                  <a className="button tool-secondary" href={campusDetailPath(item.campus_id)}
                    onClick={onNavigate}>{t('查看院区详情')}</a>
                </li>
              ))}
            </ul>
            {results.items.length < results.total ? (
              <button type="button" className="button tool-secondary" disabled={Boolean(busy)}
                onClick={() => search(results.criteria, results.items.length)}>{t('加载更多')}</button>
            ) : null}
          </div>
        ) : null}
      </section>

      {error && !searchOpen ? <p className="tool-error" role="alert">{error}</p> : null}
    </main>
  )
}
