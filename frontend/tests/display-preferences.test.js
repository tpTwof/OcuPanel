import assert from 'node:assert/strict'
import { test } from 'node:test'

test('display preferences persist independently and invalid values fall back', async () => {
  const values = new Map([['ocupanel:appearance', 'invalid'], ['ocupanel:language', 'invalid']])
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
    getItem: (key) => values.get(key),
    setItem: (key, value) => values.set(key, value),
  } })

  try {
    const preferences = await import('../src/preferences.js')
    const { t } = await import('../src/i18n.js')
    const { formatCalendarDate } = await import('../src/patient/formatTime.js')
    const root = { dataset: {} }
    assert.equal(preferences.getAppearance(), 'light')
    assert.equal(preferences.getLanguage(), 'zh-CN')
    assert.equal(formatCalendarDate('2026-12-02'), '2026-12-02')

    assert.equal(preferences.setAppearance('system'), true)
    assert.equal(preferences.setLanguage('en'), true)
    preferences.applyPreferences(root)
    assert.equal(root.dataset.appearance, 'system')
    assert.equal(root.lang, 'en')
    assert.equal(t('外观'), 'Appearance')
    assert.equal(t('第{line}行', { line: 8 }), 'Line 8')
    assert.equal(t('服务端原文'), '服务端原文')
    assert.equal(formatCalendarDate('2026-12-02'), '12/2/2026')

    const reloaded = await import('../src/preferences.js?reload')
    assert.equal(reloaded.getAppearance(), 'system')
    assert.equal(reloaded.getLanguage(), 'en')
    assert.equal(preferences.setAppearance(preferences.DEFAULT_APPEARANCE), true)
    assert.equal(preferences.getLanguage(), 'en')

    globalThis.localStorage.setItem = () => { throw new Error('Storage unavailable') }
    assert.equal(preferences.setAppearance('dark'), false)
    assert.equal(preferences.getAppearance(), 'dark')
    assert.equal(values.get('ocupanel:appearance'), 'light')
    assert.equal(preferences.setLanguage('zh-CN'), false)
    assert.equal(t('外观'), '外观')
    assert.equal(values.get('ocupanel:language'), 'en')
  } finally {
    delete globalThis.localStorage
  }
})
