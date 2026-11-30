import { useState } from 'react'

import { getToken, login, register, setToken } from '../api.js'

// 登录/注册。刻意做成可选步骤：急症问询与首次问诊都不需要登录。

export default function LoginPage({
  onAuthed, onClose,
  description = '登录后可在不同设备查看问诊记录、眼健康档案、成长册与账号准备单。不登录也能问诊、查看急症指引、使用就诊准备单与虚构样例。',
  closeLabel = '先不登录，返回',
}) {
  const [mode, setMode] = useState('login')
  const [form, setForm] = useState({ username: '', password: '', confirmPassword: '', displayName: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async (event) => {
    event.preventDefault()
    if (busy) return
    setError('')
    const username = form.username.trim()
    if (!username || (mode === 'register' && username.length < 3)) {
      setError(mode === 'register' ? '用户名至少 3 个字符' : '请输入用户名')
      return
    }
    if (mode === 'register' && form.password !== form.confirmPassword) {
      setError('两次输入的密码不一致')
      return
    }
    const token = getToken()
    setBusy(true)
    try {
      const data =
        mode === 'login'
          ? await login(username, form.password)
          : await register(username, form.password, form.displayName.trim())
      if (getToken() !== token) return
      setToken(data.token)
      await onAuthed(data)
    } catch (err) {
      setError(err?.message || String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login">
      <div className="login-card">
        <h1 className="section-title">{mode === 'login' ? '登录' : '注册'}</h1>
        <p className="muted">{description}</p>

        <form onSubmit={submit}>
          <label className="field">
            <span className="field-label">用户名</span>
            <input
              className="input"
              name="username"
              value={form.username}
              onChange={(event) => setForm({ ...form, username: event.target.value })}
              autoComplete="username"
              required
              maxLength={mode === 'register' ? 32 : undefined}
              disabled={busy}
            />
          </label>
          <label className="field">
            <span className="field-label">密码</span>
            <input
              className="input"
              name="password"
              type="password"
              value={form.password}
              onChange={(event) => setForm({ ...form, password: event.target.value })}
              autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
              required
              minLength={mode === 'register' ? 6 : undefined}
              maxLength={mode === 'register' ? 128 : undefined}
              disabled={busy}
            />
          </label>
          {mode === 'register' ? <>
            <label className="field">
              <span className="field-label">确认密码</span>
              <input className="input" name="confirmPassword" type="password" autoComplete="new-password"
                required minLength={6} maxLength={128} value={form.confirmPassword} disabled={busy}
                onChange={(event) => setForm({ ...form, confirmPassword: event.target.value })} />
            </label>
            <label className="field">
              <span className="field-label">昵称（可选）</span>
              <input
                className="input"
                value={form.displayName}
                maxLength={32}
                onChange={(event) => setForm({ ...form, displayName: event.target.value })}
                disabled={busy}
              />
            </label>
          </> : null}

          {error ? <p className="error" role="alert">{error}</p> : null}

          <button className="button primary block" type="submit" disabled={busy}>
            {busy ? '请稍候…' : mode === 'login' ? '登录' : '注册并登录'}
          </button>
        </form>

        <div className="login-links">
          <button
            type="button"
            className="link-button"
            disabled={busy}
            onClick={() => {
              setError('')
              setForm({ ...form, password: '', confirmPassword: '' })
              setMode(mode === 'login' ? 'register' : 'login')
            }}
          >
            {mode === 'login' ? '没有账号？注册' : '已有账号？登录'}
          </button>
          <button type="button" className="link-button" disabled={busy} onClick={onClose}>
            {closeLabel}
          </button>
        </div>
      </div>
    </div>
  )
}
