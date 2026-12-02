export const DEFAULT_APPEARANCE = 'light'
export const DEFAULT_LANGUAGE = 'zh-CN'
export const APPEARANCES = ['system', 'light', 'dark']
export const LANGUAGES = ['zh-CN', 'en']

function readPreference(key, values, fallback) {
  try {
    const value = globalThis.localStorage?.getItem(key)
    return values.includes(value) ? value : fallback
  } catch {
    return fallback
  }
}

const appearanceKey = 'ocupanel:appearance'
const languageKey = 'ocupanel:language'
let appearance = readPreference(appearanceKey, APPEARANCES, DEFAULT_APPEARANCE)
let language = readPreference(languageKey, LANGUAGES, DEFAULT_LANGUAGE)
const listeners = new Set()

export function subscribeToPreferences(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export const getAppearance = () => appearance
export const getLanguage = () => language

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
