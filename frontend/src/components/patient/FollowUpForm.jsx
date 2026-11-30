import { useId } from 'react'

const CHOICES = [
  { value: 'yes', label: '有' },
  { value: 'no', label: '没有' },
  { value: 'unknown', label: '不清楚' }
]
const EYE_CHOICES = ['右眼', '左眼', '双眼']

export default function FollowUpForm({ question, showQuestion, onAnswer, busy }) {
  const labelId = useId()
  if (!question) return null

  const isEye = question.key === 'laterality'
  const isFreeText = ['detail', 'laterality_conflict'].includes(question.key)
  const choices = isEye
    ? [...EYE_CHOICES.map((eye) => ({ label: eye, text: eye })), CHOICES[2]]
    : CHOICES

  return (
    <div className="chat-question">
      {showQuestion ? <p className="message-text">{question.question}</p> : null}
      {isFreeText ? null : (
        <div className="choice-row" role="group" aria-labelledby={labelId}>
          <span className="visually-hidden" id={labelId}>{question.question}</span>
          {choices.map(({ value, label, text }) => (
            <button type="button" className="chat-chip" key={label} disabled={busy}
              onClick={() => onAnswer(text ? { text } : { answers: { [question.key]: value } })}>
              {label}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
