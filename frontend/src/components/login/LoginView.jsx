import { t } from '../../i18n.js'
import { useEffect, useState, useSyncExternalStore } from 'react'

import { fetchMe, getToken, subscribeToToken } from '../../api.js'
import { HOME_PATH, safeNextPath } from '../../routes.js'
import LoginPage from '../LoginPage.jsx'

// `/login` 读取回跳目标并渲染登录表单，已认证时提供直接返回来源页的入口。

/** 从当前地址栏读 `next`，校验失败一律回首页。 */
function readTarget() {
  const raw = new URLSearchParams(window.location.search).get('next')
  return safeNextPath(raw) || HOME_PATH
}

export default function LoginView({ onDone }) {
  const token = useSyncExternalStore(subscribeToToken, getToken)
  const [me, setMe] = useState(null)
  const target = readTarget()

  useEffect(() => {
    if (!token) {
      setMe(null)
      return undefined
    }
    let alive = true
    fetchMe()
      .then((data) => {
        if (alive) setMe(data.user)
      })
      .catch(() => {
        // token 失效时 `api.js` 会自己清掉它，订阅者会重新渲染成表单，这里不用额外提示。
        if (alive) setMe(null)
      })
    return () => {
      alive = false
    }
  }, [token])

  if (token) {
    return (
      <main className="login-page">
        <div className="login-card">
          <h1 className="section-title">{t('你已登录')}</h1>
          <p className="muted">
            {me ? t('你已登录：{v1}', { v1: me.display_name || me.username }) : t('你已登录。')}
            {target === HOME_PATH ? '' : t(' 继续可回到刚才的页面。')}
          </p>
          <button type="button" className="button primary block" onClick={() => onDone(target)}>{t('继续')}</button>
        </div>
      </main>
    )
  }

  return (
    <main className="login-page">
      <LoginPage
        onAuthed={() => onDone(target)}
      />
    </main>
  )
}
