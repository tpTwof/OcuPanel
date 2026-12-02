import { t } from '../../i18n.js'
import { useEffect, useId, useRef, useState } from 'react'

import { changePassword, getToken, updateProfile } from '../../api.js'
import ToolDialog from '../ToolDialog.jsx'
import AccountAvatar from './AccountAvatar.jsx'

const MAX_AVATAR_SIZE = 2 * 1024 * 1024
const AVATAR_TYPES = ['image/jpeg', 'image/png', 'image/webp']
const EDITOR = {
  nickname: { title: '修改昵称', success: '昵称已保存。', help: '昵称留空时，保存后会显示登录用户名。' },
  avatar: { title: '更换头像', success: '头像已更新。', help: '选择或移除头像后，点击保存使改动生效。' },
  password: { title: '修改密码', success: '密码已修改，其他设备需重新登录。',
    help: '密码修改后，当前会话仍保持登录，其他会话需要重新登录。' },
}

function encodeAvatar(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1])
    reader.onerror = () => reject(new Error(t('无法读取头像，请重新选择图片。')))
    reader.readAsDataURL(file)
  })
}

function PasswordFields({ username, busy }) {
  return <>
    <input type="hidden" name="username" autoComplete="username" value={username} />
    <label className="field">
      <span className="field-label">{t('当前密码')}</span>
      <input className="input" type="password" name="currentPassword" autoComplete="current-password"
        required maxLength={128} disabled={busy} />
    </label>
    <label className="field">
      <span className="field-label">{t('新密码')}</span>
      <input className="input" type="password" name="newPassword" autoComplete="new-password"
        required minLength={6} maxLength={128} disabled={busy} />
    </label>
    <label className="field">
      <span className="field-label">{t('确认新密码')}</span>
      <input className="input" type="password" name="confirmPassword" autoComplete="new-password"
        required minLength={6} maxLength={128} disabled={busy} />
    </label>
  </>
}

function AccountEditDialog({ editor, user, onSave, onClose }) {
  const fileInput = useRef(null)
  const avatarHintId = useId()
  const [nickname, setNickname] = useState(user.display_name)
  const [avatar, setAvatar] = useState(undefined)
  const [preview, setPreview] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const avatarSource = avatar === undefined ? user.avatar : avatar ? preview : null
  const changed = editor === 'password'
    || (editor === 'nickname' && nickname.trim() !== user.display_name)
    || (editor === 'avatar' && avatar !== undefined)

  useEffect(() => {
    if (!avatar) {
      setPreview('')
      return undefined
    }
    const url = URL.createObjectURL(avatar)
    setPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [avatar])

  const selectAvatar = (event) => {
    const file = event.target.files?.[0]
    if (!file) return
    if (!AVATAR_TYPES.includes(file.type) || file.size > MAX_AVATAR_SIZE) {
      event.target.value = ''
      setAvatar(undefined)
      setError(t('请选择 2 MB 以内的 JPG、PNG 或 WebP 图片。'))
      return
    }
    setError('')
    setAvatar(file)
  }

  const removeAvatar = () => {
    fileInput.current.value = ''
    setAvatar(user.avatar ? null : undefined)
    setError('')
  }

  const save = async (event) => {
    event.preventDefault()
    const token = getToken()
    if (busy || !token || !changed) return
    const fields = new FormData(event.currentTarget)
    if (editor === 'password' && fields.get('newPassword') !== fields.get('confirmPassword')) {
      setError(t('两次输入的新密码不一致。'))
      return
    }
    setError('')
    setBusy(true)
    try {
      let updated
      if (editor === 'password') {
        await changePassword(fields.get('currentPassword'), fields.get('newPassword'))
      } else {
        const profile = editor === 'nickname'
          ? { display_name: nickname.trim() }
          : { avatar: avatar ? await encodeAvatar(avatar) : null }
        if (getToken() !== token) return
        updated = (await updateProfile(profile)).user
      }
      if (getToken() !== token) return
      onSave(updated)
      onClose()
    } catch (failure) {
      if (getToken() === token) setError(failure.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <ToolDialog title={t(EDITOR[editor].title)} help={t(EDITOR[editor].help)} busy={busy} onClose={onClose} compact>
      <form onSubmit={save} aria-busy={busy} onInput={() => { if (editor === 'password') setError('') }}>
        {editor === 'nickname' ? <label className="field">
          <span className="field-label">{t('昵称')}</span>
          <input className="input" name="nickname" autoComplete="nickname" maxLength={32}
            placeholder={user.username} value={nickname} disabled={busy}
            onChange={(event) => { setNickname(event.target.value); setError('') }} />
        </label> : null}
        {editor === 'avatar' ? <>
          <div className="profile-avatar-field">
            <AccountAvatar user={user} src={avatarSource ?? null} />
            <label className="field">
              <span className="field-label">{t('头像文件')}</span>
              <input ref={fileInput} type="file" name="avatar" accept={AVATAR_TYPES.join(',')}
                disabled={busy} onChange={selectAvatar} aria-describedby={avatarHintId} />
              <span className="muted small" id={avatarHintId}>{t('支持 JPG、PNG 和 WebP，最大 2 MB。')}</span>
            </label>
          </div>
          {avatarSource || avatar ? <button className="link-button" type="button" disabled={busy}
            onClick={removeAvatar}>{t('移除头像')}</button> : null}
        </> : null}
        {editor === 'password' ? <PasswordFields username={user.username} busy={busy} /> : null}
        {error ? <p className="error" role="alert">{error}</p> : null}
        <div className="button-row">
          <button className="button primary" type="submit" disabled={busy || !changed}>
            {busy ? t('正在保存…') : editor === 'password' ? t('更新密码') : t('保存')}
          </button>
          <button className="button" type="button" disabled={busy} onClick={onClose}>{t('取消')}</button>
        </div>
      </form>
    </ToolDialog>
  )
}

function AccountEditButton({ editor, onOpen }) {
  return <button type="button" className="button" aria-haspopup="dialog" onClick={() => onOpen(editor)}>
    {t(EDITOR[editor].title)}
  </button>
}

export default function AccountSettings({ user, sessionCount, onLogout, onProfileChange }) {
  const [editor, setEditor] = useState(null)
  const [notice, setNotice] = useState('')

  const openEditor = (next) => {
    setNotice('')
    setEditor(next)
  }

  return (
    <>
      <div className="settings-rows account-settings">
        <div className="settings-row">
          <span>{t('登录用户名')}</span><span className="account-setting-value">{user.username}</span>
        </div>
        <div className="settings-row">
          <span>{t('昵称')}</span>
          <span className="account-setting-value">{user.display_name || user.username}</span>
          <AccountEditButton editor="nickname" onOpen={openEditor} />
        </div>
        <div className="settings-row">
          <span>{t('头像')}</span>
          <AccountAvatar user={user} />
          <AccountEditButton editor="avatar" onOpen={openEditor} />
        </div>
        <div className="settings-row">
          <span>{t('密码')}</span>
          <AccountEditButton editor="password" onOpen={openEditor} />
        </div>
        <div className="settings-row">
          <span className="small muted">{t('已保存') + ' '}{sessionCount}{' ' + t('次问询')}</span>
          <button type="button" className="button" onClick={onLogout}>{t('退出登录')}</button>
        </div>
      </div>
      {notice ? <p className="settings-notice muted" role="status">{t(notice)}</p> : null}
      {editor ? <AccountEditDialog editor={editor} user={user} onClose={() => setEditor(null)}
        onSave={(updated) => {
          if (updated) onProfileChange(updated)
          setNotice(EDITOR[editor].success)
        }} /> : null}
    </>
  )
}
