import { t } from '../../i18n.js'
import { useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

import { BASE_CHAT_SKILLS } from '../../patient/chatSkills.js'
import { getLanguage } from '../../preferences.js'
import { useScrollIndicator } from '../../useScrollIndicator.js'
import { CHAT_ACCEPT } from '../../uploads.js'

const ICONS = {
  upload: 'M12 18V6m-4 4 4-4 4 4M5 16v4h14v-4',
  suggest: 'M4 5h16v11H9l-5 4zM8 9h8m-8 3h6',
  ocr: 'M8 4H4v4m12-4h4v4M4 16v4h4m12-4v4h-4M8 10h8m-8 4h5',
  fundus: 'M2 12s4-6 10-6 10 6 10 6-4 6-10 6S2 12 2 12zM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0z',
}

function MenuItem({ id, name, description, fundus, onClick }) {
  const language = fundus ? (getLanguage() === 'en' ? 'en' : 'zh-CN') : id === 'upload' ? 'zh-CN' : 'en'
  return <button type="button" className="chat-menu-item" role="menuitem" onClick={onClick}>
    <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none"
      stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <path d={ICONS[fundus ? 'fundus' : id]} />
    </svg>
    <span className="chat-menu-name">{t(name)}</span>
    <small lang={language}>{fundus ? t(description) : description}</small>
  </button>
}

function AttachmentMenu({ id, bounds, skills, onUpload, onSkill, onClose }) {
  const { area, content, thumb } = useScrollIndicator()
  const dragStart = useRef(null)
  useEffect(() => area.current?.querySelector('[role=menuitem]')?.focus({ preventScroll: true }), [area])

  function startDrag(event) {
    if (event.button !== 0) return
    const { clientHeight, scrollHeight, scrollTop } = area.current
    const travel = clientHeight - thumb.current.offsetHeight
    if (travel <= 0) return
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    dragStart.current = {
      y: event.clientY, scrollTop, ratio: (scrollHeight - clientHeight) / travel,
    }
  }

  function moveThumb(event) {
    const start = dragStart.current
    if (start) area.current.scrollTop = start.scrollTop + (event.clientY - start.y) * start.ratio
  }

  function moveFocus(event) {
    if (event.key === 'Escape') {
      event.preventDefault()
      onClose(true)
      return
    }
    if (event.key === 'Tab') {
      onClose(true)
      return
    }
    if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return
    event.preventDefault()
    const items = Array.from(area.current.querySelectorAll('[role=menuitem]'))
    const current = items.indexOf(document.activeElement)
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1
      : (current + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length
    items[next]?.focus()
  }

  return <div className="chat-attachment-menu" id={id} style={bounds} role="menu" aria-label={t('添加与技能')}
    onKeyDown={moveFocus}>
    <div className="chat-menu-scroll" ref={area}>
      <div className="chat-menu-content" ref={content}>
        <div role="group" aria-label={t('添加')}>
          <div className="chat-menu-heading" aria-hidden="true">{t('添加')}</div>
          <MenuItem id="upload" name="上传文件" description={t('添加图片或检查资料')} onClick={onUpload} />
        </div>
        <div role="group" aria-label={t('技能')}>
          <div className="chat-menu-heading" aria-hidden="true">{t('技能')}</div>
          {(skills || BASE_CHAT_SKILLS).map((skill) => <MenuItem key={skill.id} {...skill} onClick={() => onSkill(skill.id)} />)}
        </div>
      </div>
    </div>
    <span className="chat-menu-thumb" ref={thumb} aria-hidden="true" onPointerDown={startDrag}
      onPointerMove={moveThumb} onLostPointerCapture={() => { dragStart.current = null }} />
  </div>
}

export default function AttachmentPicker({ busy, skills, onUpload, onSkill, onOpen }) {
  const picker = useRef(null)
  const trigger = useRef(null)
  const menuId = useId()
  const [open, setOpen] = useState(false)
  const [bounds, setBounds] = useState(null)

  function position() {
    const box = trigger.current?.closest('.chat-input-box')?.getBoundingClientRect()
    if (box) setBounds({
      left: box.left,
      bottom: window.innerHeight - box.top + 8,
      maxWidth: box.width,
      maxHeight: Math.max(0, box.top - 16),
    })
  }

  function close(focusTrigger = false) {
    setOpen(false)
    if (focusTrigger) trigger.current?.focus()
  }

  useEffect(() => {
    if (!open) return undefined
    function outside(event) {
      if (!trigger.current?.contains(event.target)
          && !document.getElementById(menuId)?.contains(event.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', outside)
    window.addEventListener('resize', position)
    window.addEventListener('scroll', position, true)
    return () => {
      document.removeEventListener('pointerdown', outside)
      window.removeEventListener('resize', position)
      window.removeEventListener('scroll', position, true)
    }
  }, [open, menuId])

  return <>
    <input type="file" ref={picker} hidden multiple accept={CHAT_ACCEPT}
      onChange={(event) => {
        const files = Array.from(event.target.files)
        event.target.value = ''
        if (files.length) void onUpload(files)
      }} />
    <button ref={trigger} type="button" className="chat-upload" disabled={busy}
      onClick={() => {
        if (!open) {
          position()
          onOpen?.()
        }
        setOpen(!open)
      }} aria-haspopup="menu" aria-expanded={open && !busy}
      aria-controls={open && !busy ? menuId : undefined} aria-label={t('添加与技能')} title={t('添加与技能')}>
      <span aria-hidden="true">+</span>
    </button>
    {open && !busy ? createPortal(<AttachmentMenu id={menuId} bounds={bounds} skills={skills} onClose={close}
      onUpload={() => { close(true); picker.current.click() }}
      onSkill={(skill) => { close(); onSkill(skill) }} />, document.body) : null}
  </>
}
