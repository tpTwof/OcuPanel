import { t } from '../../i18n.js'

const QUICK_PROMPTS = [
  { label: '眼睛干涩、发红怎么办？', value: '最近眼睛干涩、发红，可能是什么原因？需要注意什么？' },
  { label: '识别检查单 (/ocr)', value: '/ocr ' },
  { label: '生成就医建议 (/suggest)', value: '/suggest ' },
]

export default function PatientHome({ onPrompt }) {
  return (
    <li className="message message-assistant chat-welcome">
      <h1 className="welcome-title">{t('很高兴能够帮您')}</h1>
      {onPrompt ? (
        <div className="welcome-prompts" aria-label={t('快捷开始')}>
          {QUICK_PROMPTS.map((item) => (
            <button
              key={item.label}
              type="button"
              className="welcome-prompt-chip"
              onClick={() => onPrompt(t(item.value))}
            >
              {t(item.label)}
            </button>
          ))}
        </div>
      ) : null}
    </li>
  )
}
