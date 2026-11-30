export default function AccountAvatar({ user, src = user?.avatar }) {
  const name = user?.display_name || user?.username || '访客'
  return src
    ? <img className="account-avatar" src={src} alt="" />
    : <span className="account-avatar" aria-hidden="true">{Array.from(name.trim())[0] || '访'}</span>
}
