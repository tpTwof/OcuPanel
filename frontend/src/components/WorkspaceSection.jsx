import { t } from '../i18n.js'
import { useEffect, useRef } from 'react'

export default function WorkspaceSection({ title, navigation, onBack, children }) {
  const heading = useRef(null)

  useEffect(() => {
    heading.current?.focus({ preventScroll: true })
  }, [])

  return (
    <div className="workspace-section">
      <nav className="workspace-rail section-rail" aria-label={title}>
        <div className="section-rail-heading">
          <h2 ref={heading} tabIndex={-1}>{title}</h2>
          <button type="button" className="nav-button section-back" onClick={onBack}>{t('返回聊天')}</button>
        </div>
        <div className="section-rail-items">{navigation}</div>
      </nav>
      {children}
    </div>
  )
}
