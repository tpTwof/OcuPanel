import { getLanguage } from './preferences.js'
import english from './locales/en.js'

export function t(source, values = {}) {
  if (typeof source !== 'string') return source
  const message = getLanguage() === 'en' && Object.hasOwn(english, source) ? english[source] : source
  return message.replace(/\{(\w+)\}/g, (token, key) => Object.hasOwn(values, key) ? String(values[key]) : token)
}
