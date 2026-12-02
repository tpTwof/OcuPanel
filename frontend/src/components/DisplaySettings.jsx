import { useState, useSyncExternalStore } from 'react'

import { t } from '../i18n.js'
import {
  APPEARANCES, DEFAULT_APPEARANCE, LANGUAGES,
  getAppearance, getLanguage, setAppearance, setLanguage, subscribeToPreferences,
} from '../preferences.js'

const appearanceNames = { system: '跟随系统', light: '浅色', dark: '深色' }
const languageNames = { 'zh-CN': '简体中文', en: 'English' }

export default function DisplaySettings({ section }) {
  const appearance = useSyncExternalStore(subscribeToPreferences, getAppearance)
  const language = useSyncExternalStore(subscribeToPreferences, getLanguage)
  const [saveFailed, setSaveFailed] = useState(false)
  const isAppearance = section === 'appearance'

  const selectAppearance = (value) => setSaveFailed(!setAppearance(value))

  return (
    <div className="display-settings">
      {isAppearance ? (
        <>
          <fieldset className="display-options">
            <legend>{t('模式')}</legend>
            <div className="appearance-options">
              {APPEARANCES.map((value) => (
                <label key={value} className="display-option">
                  <input type="radio" name="appearance" value={value} checked={appearance === value}
                    onChange={() => selectAppearance(value)} />
                  <span className="appearance-preview" data-preview={value} aria-hidden="true">
                    <span className="appearance-preview-rail" />
                    <span className="appearance-preview-chat" />
                  </span>
                  <span>{t(appearanceNames[value])}</span>
                </label>
              ))}
            </div>
          </fieldset>
          <button type="button" className="button" onClick={() => selectAppearance(DEFAULT_APPEARANCE)}>
            {t('重置为默认设置')}
          </button>
        </>
      ) : (
        <fieldset className="display-options">
          <legend>{t('界面语言')}</legend>
          <div className="language-options">
            {LANGUAGES.map((value) => (
              <label key={value} className="display-option">
                <input type="radio" name="language" value={value} checked={language === value}
                  onChange={() => setSaveFailed(!setLanguage(value))} />
                <span lang={value}>{languageNames[value]}</span>
              </label>
            ))}
          </div>
        </fieldset>
      )}
      <p role="status" className="display-save-status">
        {saveFailed ? t('当前已生效，但浏览器无法保存此设置。刷新后可能恢复默认值。') : ''}
      </p>
    </div>
  )
}
