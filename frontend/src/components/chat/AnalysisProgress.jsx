import { useId } from 'react'
import { t } from '../../i18n.js'

export default function AnalysisProgress({ text, complete, expanded, onToggle }) {
  const contentId = useId()
  return (
    <div className="chat-analysis">
      <button type="button" className="chat-analysis-toggle" aria-expanded={expanded}
        aria-controls={contentId} onClick={() => onToggle(!expanded)}>
        <span>{t(complete ? '分析过程' : '分析中…')}</span>
        <span className="chat-analysis-arrow" aria-hidden="true" />
      </button>
      <p id={contentId} hidden={!expanded} className="chat-analysis-text">{text}</p>
    </div>
  )
}
