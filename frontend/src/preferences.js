export const DEFAULT_APPEARANCE = 'light'
export const DEFAULT_LANGUAGE = 'zh-CN'
export const APPEARANCES = ['system', 'light', 'dark']
export const LANGUAGES = ['zh-CN', 'en']
export const MIN_SIDEBAR_WIDTH = 200
export const MAX_SIDEBAR_WIDTH = 480

function readPreference(key, values, fallback) {
  try {
    const value = globalThis.localStorage?.getItem(key)
    return values.includes(value) ? value : fallback
  } catch {
    return fallback
  }
}

function readSidebarWidth(key) {
  try {
    const raw = globalThis.localStorage?.getItem(key)
    if (!raw) return null
    const parsed = Number(raw)
    if (!Number.isFinite(parsed)) return null
    return Math.round(Math.min(MAX_SIDEBAR_WIDTH, Math.max(MIN_SIDEBAR_WIDTH, parsed)))
  } catch {
    return null
  }
}

const appearanceKey = 'ocupanel:appearance'
const languageKey = 'ocupanel:language'
const sidebarWidthKey = 'ocupanel:sidebar-width'
let appearance = readPreference(appearanceKey, APPEARANCES, DEFAULT_APPEARANCE)
let language = readPreference(languageKey, LANGUAGES, DEFAULT_LANGUAGE)
let sidebarWidth = readSidebarWidth(sidebarWidthKey)
const listeners = new Set()

export function subscribeToPreferences(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export const getAppearance = () => appearance
export const getLanguage = () => language
export const getSidebarWidth = () => sidebarWidth

export function applyPreferences(root = globalThis.document?.documentElement) {
  if (!root) return
  root.dataset.appearance = appearance
  root.lang = language
}

function savePreference(key, value) {
  applyPreferences()
  for (const listener of listeners) listener()
  try {
    globalThis.localStorage.setItem(key, value)
    return true
  } catch {
    return false
  }
}

export function setAppearance(value) {
  appearance = APPEARANCES.includes(value) ? value : DEFAULT_APPEARANCE
  return savePreference(appearanceKey, appearance)
}

export function setLanguage(value) {
  language = LANGUAGES.includes(value) ? value : DEFAULT_LANGUAGE
  return savePreference(languageKey, language)
}

export function setSidebarWidth(value) {
  if (value == null) {
    sidebarWidth = null
    for (const listener of listeners) listener()
    try {
      globalThis.localStorage.removeItem(sidebarWidthKey)
      return true
    } catch {
      return false
    }
  }
  const parsed = Number(value)
  if (!Number.isFinite(parsed)) return false
  sidebarWidth = Math.round(Math.min(MAX_SIDEBAR_WIDTH, Math.max(MIN_SIDEBAR_WIDTH, parsed)))
  for (const listener of listeners) listener()
  try {
    globalThis.localStorage.setItem(sidebarWidthKey, String(sidebarWidth))
    return true
  } catch {
    return false
  }
}
