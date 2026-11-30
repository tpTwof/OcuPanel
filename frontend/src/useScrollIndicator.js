// 滚动指示条：原生滑块只保留拖动区域，可见的圆角条由这里驱动。
// 会话列表（滚动时出现、停下隐藏）和对话区（一直显示）共用这一份逻辑。

import { useCallback, useEffect, useRef } from 'react'

/**
 * @param {number} [idleHideMs] 停止滚动多久后隐藏；0 表示常驻显示
 * @returns {{area: import('react').RefObject<HTMLElement>, content: import('react').RefObject<HTMLElement>,
 *   thumb: import('react').RefObject<HTMLElement>, sync: () => void}}
 *   `area` 挂到滚动容器，`content` 挂到内部内容（可选），`thumb` 挂到指示条元素。
 */
export function useScrollIndicator(idleHideMs = 0) {
  const area = useRef(null)
  const content = useRef(null)
  const thumb = useRef(null)
  const hideTimer = useRef(null)

  const sync = useCallback(() => {
    const scrollArea = area.current
    const marker = thumb.current
    if (!scrollArea || !marker) return
    const { clientHeight, scrollHeight, scrollTop } = scrollArea
    const range = scrollHeight - clientHeight
    if (range <= 1) {
      marker.removeAttribute('data-visible')
      return
    }
    marker.style.setProperty('--scroll-visible', String(clientHeight / scrollHeight))
    marker.style.setProperty('--scroll-progress', String(Math.min(1, Math.max(0, scrollTop / range))))
    marker.setAttribute('data-visible', '')
    if (idleHideMs) {
      window.clearTimeout(hideTimer.current)
      hideTimer.current = window.setTimeout(() => marker.removeAttribute('data-visible'), idleHideMs)
    }
  }, [idleHideMs])

  useEffect(() => {
    const scrollArea = area.current
    if (!scrollArea) return undefined
    sync()
    // 会隐藏的那种（会话列表）初次挂载不显示，等用户真的滚动再出现。
    if (idleHideMs) {
      window.clearTimeout(hideTimer.current)
      thumb.current?.removeAttribute('data-visible')
    }
    scrollArea.addEventListener('scroll', sync, { passive: true })
    const observer = new ResizeObserver(sync)
    observer.observe(scrollArea)
    if (content.current) observer.observe(content.current)
    return () => {
      window.clearTimeout(hideTimer.current)
      scrollArea.removeEventListener('scroll', sync)
      observer.disconnect()
    }
  }, [sync, idleHideMs])

  return { area, content, thumb, sync }
}
