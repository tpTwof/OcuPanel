import { t } from '../../i18n.js'
import { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'

import { getLanguage } from '../../preferences.js'

const ICONS = {
  suggest: 'M4 5h16v11H9l-5 4zM8 9h8m-8 3h6',
  ocr: 'M8 4H4v4m12-4h4v4M4 16v4h4m12-4v4h-4M8 10h8m-8 4h5',
  fundus: 'M2 12s4-6 10-6 10 6 10 6-4 6-10 6S2 12 2 12zM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0z',
}

export default function SkillAutocomplete({ id, bounds, skills, activeIndex, onHover, onSelect }) {
  const listRef = useRef(null)

  useEffect(() => {
    const active = listRef.current?.querySelector('[aria-selected="true"]')
    active?.scrollIntoView({ block: 'nearest' })
  }, [activeIndex, skills])

  if (!bounds) return null

  return createPortal(
    <div
      className="chat-attachment-menu chat-skill-autocomplete"
      id={id}
      style={bounds}
      role="listbox"
      aria-label={t('匹配技能')}
      onMouseDown={(event) => event.preventDefault()}
    >
      <div className="chat-menu-scroll" ref={listRef}>
        <div className="chat-menu-content">
          <div className="chat-menu-heading" aria-hidden="true">{t('技能命令')}</div>
          {skills.length ? skills.map((skill, index) => {
            const selected = index === activeIndex
            const language = skill.fundus ? (getLanguage() === 'en' ? 'en' : 'zh-CN') : 'en'
            return (
              <button
                key={skill.id}
                type="button"
                className={`chat-menu-item${selected ? ' is-active' : ''}`}
                role="option"
                aria-selected={selected}
                onMouseEnter={() => onHover(index)}
                onClick={() => onSelect(skill.id)}
              >
                <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none"
                  stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                  <path d={ICONS[skill.fundus ? 'fundus' : skill.id]} />
                </svg>
                <span className="chat-menu-name">
                  <span className="chat-skill-slash">/{skill.id}</span>
                  {skill.name && skill.name !== skill.id ? ` · ${t(skill.name)}` : ''}
                </span>
                <small lang={language}>{skill.fundus ? t(skill.description) : skill.description}</small>
              </button>
            )
          }) : (
            <p className="chat-skill-empty">{t('没有匹配的技能')}</p>
          )}
        </div>
      </div>
    </div>,
    document.body
  )
}
