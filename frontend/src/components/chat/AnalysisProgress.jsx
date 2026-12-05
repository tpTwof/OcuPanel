import { useId } from 'react'
import { t } from '../../i18n.js'

export default function AnalysisProgress({ text, fundus, complete, expanded, onToggle }) {
  const contentId = useId()
  const title = fundus ? t(complete ? '分析过程' : '分析中…') : t(complete ? '处理进展' : '处理中…')
  const progress = fundus ? text : text.trimEnd().split('\n').map((stage) => t(stage)).join('\n')
  return (
    <div className="chat-analysis">
      <button type="button" className="chat-analysis-toggle" aria-expanded={expanded}
        aria-controls={contentId} onClick={() => onToggle(!expanded)}>
        <span>{title}</span>
        <span className="chat-analysis-arrow" aria-hidden="true" />
      </button>
      <p id={contentId} hidden={!expanded} aria-live={complete ? 'off' : 'polite'}
        className="chat-analysis-text">{progress}</p>
    </div>
  )
}
