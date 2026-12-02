import { t } from '../../i18n.js'
// 一个随访节点的展示：复查窗口、去哪类机构、依据、携带资料、想问的问题、观察项。
//
// 安全边界在这里落地：观察项必须逐项选「没有」才出现「可以按计划观察」；
// 任一未答或选了「有」，只给「尽快到眼科门诊」。不出现任何诊断或结论性判断。

import { useId, useState } from 'react'

import {
  MILESTONE_STATUS, VISIT_TYPES, adviceOf, basisText, bringText, watchConclusion, windowSource, windowText,
} from './planText.js'

const WATCH_ANSWER = { none: 'none', has: 'has' }

/**
 * 逐项否认的观察清单。
 * @param {{items: Array<{code: string, text: string}>, emergency: {href: string, onClick: Function}|null,
 *   verdicts?: {cleared?: string, reported?: string}}} props
 *   items 与 verdicts 都来自规则表：勾选只决定显示哪一条结论，文案不在前端写。
 */
export function WatchCheck({ items, emergency, verdicts }) {
  const heading = useId()
  const [answers, setAnswers] = useState({})
  if (!items.length) return null
  const { cleared, unanswered, reported } = watchConclusion(items, answers)
  const verdict = cleared ? verdicts?.cleared : verdicts?.reported
  return (
    <div className="cv-watch" role="group" aria-labelledby={heading}>
      <h4 id={heading}>{t('这段时间看什么变化')}</h4>
      <ul className="cv-watch-items">
        {items.map((item) => (
          <li key={item.code}>
            <p>{t(item.text)}</p>
            <div className="cv-choice" role="group" aria-label={t('{v1}，这段时间有没有出现', { v1: t(item.text) })}>
              <button type="button" className="cv-choice-button"
                aria-pressed={answers[item.code] === WATCH_ANSWER.none}
                onClick={() => setAnswers((previous) => ({ ...previous, [item.code]: WATCH_ANSWER.none }))}>{t('没有')}</button>
              <button type="button" className="cv-choice-button"
                aria-pressed={answers[item.code] === WATCH_ANSWER.has}
                onClick={() => setAnswers((previous) => ({ ...previous, [item.code]: WATCH_ANSWER.has }))}>{t('有')}</button>
            </div>
          </li>
        ))}
      </ul>
      {verdict ? (
        <p className={cleared ? 'cv-watch-result' : 'cv-watch-result cv-watch-result--act'}>{t(verdict)}</p>
      ) : (
        <p className="tool-note">{t('规则里的结论没有读到，请刷新这一页重试。')}</p>
      )}
      {unanswered ? (
        <p className="cv-watch-result">{t('还有') + ' '}{unanswered}{' ' + t('项没有回答，逐项回答完再判断。')}</p>
      ) : null}
      {reported ? <p className="cv-watch-result cv-watch-result--act">{t('你选了至少一项「有」。')}</p> : null}
      {emergency ? (
        <p className="tool-note">{t('出现突然看不清、眼痛或眼睛受伤，不要等复查日期，')}<a href={emergency.href} onClick={emergency.onClick}>{t('直接看急症指引')}</a>。
        </p>
      ) : null}
    </div>
  )
}

/**
 * 节点卡片。
 * @param {object} props
 * @param {object} props.milestone 后端返回的节点（含 due_start、bring、ask、watch 等）
 * @param {object} props.plan 计划详情，用于取回医嘱原文
 * @param {Map<string, object>} props.recordsById 孩子的检查记录，用于翻译携带资料
 * @param {{href: string, onClick: Function}|null} props.emergency 急症指引入口
 * @param {{cleared?: string, reported?: string}} [props.watchVerdicts] 来自规则表的结论
 * @param {React.ReactNode} props.footer 节点下方的操作区
 * @param {boolean} [props.showWatch] 是否显示逐项否认；已完成或已跳过的节点不显示
 */
export function MilestoneCard({
  milestone, plan, recordsById, emergency, watchVerdicts, footer, showWatch = true,
}) {
  const advice = adviceOf(plan, milestone)
  const note = milestone.date_note
  const quiet = milestone.status === 'superseded' || milestone.status === 'done'
  return (
    <li className={quiet ? 'cv-milestone cv-milestone--quiet' : 'cv-milestone'}>
      <div className="tool-heading-row">
        <h3>{t('第{number}项 · {visit}', { number: milestone.seq, visit: t(VISIT_TYPES[milestone.visit_type] || '复查') })}</h3>
        <span className="cv-badge">{t(MILESTONE_STATUS[milestone.status]) || milestone.status}</span>
      </div>
      <dl className="cv-facts">
        <div>
          <dt>{t('复查窗口')}</dt>
          <dd>
            {windowText(milestone)}
            <span className="cv-value-source">（{windowSource(milestone)}）</span>
            {note && note !== windowText(milestone) ? <span className="cv-note">{note}</span> : null}
          </dd>
        </div>
        <div>
          <dt>{t('去哪类机构')}</dt>
          <dd>{t(VISIT_TYPES[milestone.visit_type]) || t('按接诊机构安排')}</dd>
        </div>
        <div>
          <dt>{t('依据')}</dt>
          <dd>
            {basisText(milestone)}
            {advice ? (
              <span className="cv-quote">
                「{advice.quote}」
                <span className="cv-value-source">{t('（原件摘录 · 写在') + ' '}{sourceOf(advice)}
                  {advice.written_on ? t(' · 书写日期 {v1}', { v1: advice.written_on }) : ''}）
                </span>
              </span>
            ) : null}
          </dd>
        </div>
        <div>
          <dt>{t('携带资料')}</dt>
          <dd>
            {milestone.bring.length ? (
              <ul className="cv-inline-list">
                {milestone.bring.map((item) => <li key={bringKey(item)}>{bringText(item, recordsById)}</li>)}
              </ul>
            ) : t('没有特别要带的资料。')}
          </dd>
        </div>
        <div>
          <dt>{t('想问的问题')}</dt>
          <dd>
            {milestone.ask.length ? (
              <ul className="cv-inline-list">{milestone.ask.map((text) => <li key={text}>{text}</li>)}</ul>
            ) : t('这次没有记下想问的问题。')}
          </dd>
        </div>
      </dl>
      {milestone.basis_missing ? (
        <p className="cv-flag">{t('依据的检查记录已被删除。日期与状态都保持原样，请对照原件或重新规划。')}</p>
      ) : null}
      {milestone.outside_window ? (
        <p className="cv-flag">{t('完成日期不在原窗口内。这里只记录实际日期，不会顺手改期。')}</p>
      ) : null}
      {milestone.status === 'skipped' ? (
        <p className="cv-flag">{t('这一次没去成。计划不降级，这个节点仍记为未完成。')}</p>
      ) : null}
      {showWatch && milestone.status === 'pending' && (plan.status === 'active' || plan.status === 'paused') ? (
        <WatchCheck items={milestone.watch} emergency={emergency} verdicts={watchVerdicts} />
      ) : null}
      {footer}
    </li>
  )
}

/** 携带项的唯一键：检查记录用 exam_id，补充文字用文本本身。 */
function bringKey(item) {
  return item.kind === 'text' ? `text:${item.text}` : `exam:${item.exam_id}`
}

/** 医嘱的来源写法，只用于标注，不改原文。 */
function sourceOf(advice) {
  if (advice.source === 'school') return t('学校筛查单')
  if (advice.source === 'other') return t('其它来源')
  return t('医疗机构材料')
}
