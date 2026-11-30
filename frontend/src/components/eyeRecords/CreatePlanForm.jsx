// 建计划与重新规划的表单：勾检查记录 → 逐条抄医嘱原文 → 选随访节奏 → 单独确认一次。
//
// 只做录入与提示，不生成日期：日期由后端按医嘱原文与已发布规则给出；
// 规则未核定时只出「按接诊机构安排」。原文留空就表示这张单没写复查时间，不猜。

import { useRef, useState } from 'react'

import { newMessageId } from '../../api.js'
import { GROWTH_PATH } from '../../routes.js'
import {
  MAX_ADVICE_QUOTE, MAX_BASIS_EXAMS, MAX_NOTE, PLAN_NOTICE_VERSION, VISIT_TYPES,
  examSummary, isBlockedExam, sourceLabel, visibleRecords,
} from './planText.js'

/**
 * 记住这次提交的幂等键：内容没变就沿用同一个 `request_id`
 * （后端同键同内容重试返回同一份计划），内容变了才换新键。
 * @param {{current: {fingerprint: string, id: string}}} store 保存上一次内容的 ref
 * @param {object} body 除 `request_id` 以外的请求正文
 * @returns {string} 32 位小写十六进制
 */
function requestIdFor(store, body) {
  const fingerprint = JSON.stringify(body)
  if (store.current.fingerprint !== fingerprint) {
    store.current = { fingerprint, id: newMessageId() }
  }
  return store.current.id
}

/**
 * 依据记录的选择与医嘱抄录。建计划与重新规划共用同一段界面。
 * @param {object} props
 * @param {Array<object>} props.records 这个孩子的检查记录
 * @param {string[]} props.picked 已勾选的记录 id，保持勾选顺序
 * @param {(id: string) => void} props.onToggle 勾选 / 取消
 * @param {Record<string, string>} props.quotes exam_id → 抄录的医嘱原文
 * @param {(id: string, value: string) => void} props.onQuote 改原文
 * @param {Record<string, string>} props.sources exam_id → 这句写在哪种材料上
 * @param {(id: string, value: string) => void} props.onSource 改来源
 * @param {(id: string) => object|null} props.resolve 按 id 取记录；退出登录后从本地快照取，草稿不丢
 * @param {boolean} props.disabled 请求中或收集关闭
 * @param {Function} props.onNavigate 站内跳转
 */
function ExamBasis({ records, picked, onToggle, quotes, onQuote, sources, onSource, resolve, disabled, onNavigate }) {
  const blocked = records.filter(isBlockedExam)
  const selectable = records.filter((exam) => !isBlockedExam(exam))
  return (
    <div className="cv-basis">
      <h3>1. 选择检查记录（1–{MAX_BASIS_EXAMS} 条）</h3>
      {selectable.length ? (
        <ul className="cv-exam-picker">
          {selectable.map((exam) => {
            const checked = picked.includes(exam.id)
            return (
              <li key={exam.id}>
                <label className="tool-check">
                  <input type="checkbox" checked={checked} disabled={disabled || (!checked && picked.length >= MAX_BASIS_EXAMS)}
                    onChange={() => onToggle(exam.id)} />
                  {examSummary(exam)}
                </label>
              </li>
            )
          })}
        </ul>
      ) : <p className="tool-note">这个孩子还没有可以用的检查记录。先去<a href={GROWTH_PATH} onClick={onNavigate}>成长册</a>录一张。</p>}
      {blocked.length ? (
        <div className="cv-flag">
          <p>下面这些记录的眼别对不上，不能作为依据。请先在成长册按检查单原件核对眼别。</p>
          <ul className="cv-inline-list">
            {blocked.map((exam) => <li key={exam.id}>{examSummary(exam)}</li>)}
          </ul>
          <a href={GROWTH_PATH} onClick={onNavigate}>去成长册核对原件</a>
        </div>
      ) : null}
      <h3>2. 逐条抄下医生写的原文</h3>
      {picked.length ? (
        <>
          <ul className="cv-advice-list">
            {picked.map((id, index) => {
              const exam = resolve(id)
              if (!exam) return null
              const quote = quotes[id] || ''
              return (
                <li key={id} className="cv-advice">
                  <p className="cv-advice-head">
                    第 {index + 1} 条依据：{examSummary(exam)}
                    <span className="cv-value-source">（原件摘录）</span>
                  </p>
                  <label>
                    医嘱原文（最多 {MAX_ADVICE_QUOTE} 字，可以留空）
                    <textarea rows="2" maxLength={MAX_ADVICE_QUOTE} value={quote} disabled={disabled}
                      onChange={(event) => onQuote(id, event.target.value)} />
                  </label>
                  <div className="tool-actions">
                    <label className="tool-inline-label">这句话写在
                      <select value={sources[id] || exam.source} disabled={disabled}
                        onChange={(event) => onSource(id, event.target.value)}>
                        {['school', 'clinic', 'other'].map((key) => (
                          <option key={key} value={key}>{sourceLabel(key)}</option>
                        ))}
                      </select>
                    </label>
                    <button type="button" className="link-button" disabled={disabled} onClick={() => onToggle(id)}>
                      不把这条作为依据
                    </button>
                  </div>
                  {quote.trim() ? <p className="tool-note">已抄 {quote.trim().length} 字，会原样引用。</p> : null}
                </li>
              )
            })}
          </ul>
        </>
      ) : (
        <p className="tool-note">勾选至少一条记录后，这里会逐条出现抄录框。</p>
      )}
    </div>
  )
}

/**
 * 新建草稿。
 * @param {object} props
 * @param {Array<object>} props.records 这个孩子的检查记录
 * @param {Array<object>} props.templates `/rules` 返回的随访节奏
 * @param {boolean} props.closed 收集开关关闭
 * @param {boolean} props.busy 请求中
 * @param {boolean} props.signedIn 当前是否登录
 * @param {(payload: object) => Promise<boolean>} props.onCreate 提交
 * @param {Function} props.onNavigate 站内跳转
 */
export default function CreatePlanForm({
  records, templates, closed, busy, signedIn, onCreate, onNavigate,
}) {
  const [picked, setPicked] = useState([])
  // 勾选时的记录快照：401 被动登出会清空服务端数据，草稿里的编号与原文仍要看得见。
  const [snapshots, setSnapshots] = useState({})
  const [quotes, setQuotes] = useState({})
  const [sources, setSources] = useState({})
  const [templateKey, setTemplateKey] = useState('')
  const [parentNote, setParentNote] = useState('')
  const [consent, setConsent] = useState(false)
  const [formError, setFormError] = useState('')
  const request = useRef({ fingerprint: '', id: '' })

  const template = (templates || []).find((item) => item.key === templateKey)
  const allPending = (templates || []).length > 0
    && (templates || []).every((item) => item.window?.pending_review)
  const pendingSchedule = template ? template.window?.pending_review : allPending
  const resolve = (id) => records.find((exam) => exam.id === id) || snapshots[id] || null
  const basisRecords = visibleRecords(records, picked, snapshots)
  const toggle = (id) => {
    const exam = records.find((item) => item.id === id)
    if (exam) setSnapshots((previous) => ({ ...previous, [id]: exam }))
    setPicked((previous) => (
      previous.includes(id)
        ? previous.filter((value) => value !== id)
        : (previous.length >= MAX_BASIS_EXAMS ? previous : [...previous, id])
    ))
  }

  const submit = async (event) => {
    event.preventDefault()
    setFormError('')
    if (!signedIn) {
      setFormError('需要先登录。已填写的内容还在这一页。')
      return
    }
    if (!picked.length) {
      setFormError('请先勾选 1–5 条检查记录作为依据。')
      return
    }
    if (!templateKey) {
      setFormError('请选择这次用哪个随访节奏。')
      return
    }
    if (!consent) {
      setFormError('请先阅读并确认监护人同意说明。')
      return
    }
    const advice = picked
      .filter((id) => (quotes[id] || '').trim())
      .map((id) => ({
        exam_id: id,
        quote: quotes[id].trim().slice(0, MAX_ADVICE_QUOTE),
        source: sources[id] || resolve(id)?.source || 'clinic',
      }))
    const body = {
      consent: { role: 'guardian', notice_version: PLAN_NOTICE_VERSION, confirmed: true },
      basis: {
        exam_ids: picked,
        advice,
        template_key: templateKey,
        parent_note: parentNote.trim() ? parentNote.trim().slice(0, MAX_NOTE) : null,
      },
    }
    await onCreate({ request_id: requestIdFor(request, body), ...body })
  }

  return (
    <form className="tool-form cv-form" onSubmit={submit} autoComplete="off">
      <p className="tool-note">草稿需要逐项核对并激活，之后才会生成提醒。</p>
      <ExamBasis records={basisRecords} picked={picked} onToggle={toggle} quotes={quotes} sources={sources}
        onQuote={(id, value) => setQuotes((previous) => ({ ...previous, [id]: value }))}
        onSource={(id, value) => setSources((previous) => ({ ...previous, [id]: value }))}
        resolve={resolve} disabled={busy || closed} onNavigate={onNavigate} />

      <fieldset className="tool-form-fields" disabled={busy || closed}>
        <h3>3. 选随访节奏</h3>
        <label>这份计划按哪个节奏排
          <select value={templateKey} onChange={(event) => setTemplateKey(event.target.value)} required>
            <option value="">请选择</option>
            {(templates || []).map((item) => (
              <option key={item.key} value={item.key}>
                {item.label} · {VISIT_TYPES[item.visit_type] || '复查'}
              </option>
            ))}
          </select>
        </label>
        {pendingSchedule ? (
          <p className="tool-note">随访节奏待核定。没有写明时间的医嘱时，计划显示「按接诊机构安排」。</p>
        ) : template ? (
          <p className="tool-note">
            复查窗口 {template.window?.min_days}–{template.window?.max_days} 天
            <span className="cv-value-source">（平台规则 · {template.key}）</span>
          </p>
        ) : null}

        <h3>4. 自己补一句（选填）</h3>
        <label>家长的想法，例如「想在暑假结束前去」
          <input value={parentNote} maxLength={MAX_NOTE} disabled={busy || closed}
            onChange={(event) => setParentNote(event.target.value)} />
        </label>

        <h3>5. 监护人单独确认一次</h3>
        <p>
          计划用孩子昵称、你已经录入的检查摘录和这次抄下的医嘱原文排出复查安排。
          内容保存在当前监护人账号下，<strong>保存到删除这份计划、删除孩子成长册或注销账号为止</strong>；
          可以用「撤回并删除计划」随时删除。<span className="cv-value-source">说明版本 {PLAN_NOTICE_VERSION}</span>
        </p>
        <label className="tool-check">
          <input type="checkbox" checked={consent} onChange={(event) => setConsent(event.target.checked)} required />
          我是孩子的监护人，已阅读并按以上说明同意生成这份计划。
        </label>
        <button type="submit" className="button" disabled={busy || closed}>
          {busy ? '正在生成草稿…' : '生成计划草稿'}
        </button>
      </fieldset>
      {closed ? <p className="tool-note">视力规划暂时停止新增和修改，现在可以读已有的计划。</p> : null}
      {formError ? <p role="alert" className="tool-error">{formError}</p> : null}
    </form>
  )
}

/**
 * 重新规划：换一批依据，旧节点按选择作废，产出新的 revision。
 * @param {object} props
 * @param {Array<object>} props.records 这个孩子的检查记录
 * @param {boolean} props.closed 收集开关关闭
 * @param {boolean} props.busy 请求中
 * @param {(payload: object) => Promise<boolean>} props.onSubmit 提交
 * @param {Function} props.onNavigate 站内跳转
 */
export function ReplanForm({ records, closed, busy, onSubmit, onNavigate }) {
  const [picked, setPicked] = useState([])
  const [snapshots, setSnapshots] = useState({})
  const [quotes, setQuotes] = useState({})
  const [sources, setSources] = useState({})
  const [supersede, setSupersede] = useState(true)
  const [formError, setFormError] = useState('')
  const request = useRef({ fingerprint: '', id: '' })
  const resolve = (id) => records.find((exam) => exam.id === id) || snapshots[id] || null
  const basisRecords = visibleRecords(records, picked, snapshots)
  const toggle = (id) => {
    const exam = records.find((item) => item.id === id)
    if (exam) setSnapshots((previous) => ({ ...previous, [id]: exam }))
    setPicked((previous) => (
      previous.includes(id)
        ? previous.filter((value) => value !== id)
        : (previous.length >= MAX_BASIS_EXAMS ? previous : [...previous, id])
    ))
  }

  const submit = async (event) => {
    event.preventDefault()
    setFormError('')
    if (!picked.length) {
      setFormError('请先勾选 1–5 条新的检查记录。')
      return
    }
    const advice = picked
      .filter((id) => (quotes[id] || '').trim())
      .map((id) => ({
        exam_id: id,
        quote: quotes[id].trim().slice(0, MAX_ADVICE_QUOTE),
        source: sources[id] || resolve(id)?.source || 'clinic',
      }))
    const body = { exam_ids: picked, advice, supersede_remaining: supersede }
    await onSubmit({ request_id: requestIdFor(request, body), ...body })
  }

  return (
    <form className="tool-form cv-form" onSubmit={submit} autoComplete="off">
      <ExamBasis records={basisRecords} picked={picked} onToggle={toggle} quotes={quotes} sources={sources}
        onQuote={(id, value) => setQuotes((previous) => ({ ...previous, [id]: value }))}
        onSource={(id, value) => setSources((previous) => ({ ...previous, [id]: value }))}
        resolve={resolve} disabled={busy || closed} onNavigate={onNavigate} />
      <fieldset className="tool-form-fields" disabled={busy || closed}>
        <label className="tool-check">
          <input type="checkbox" checked={supersede} onChange={(event) => setSupersede(event.target.checked)} />
          把还没完成的旧节点一起作废（不勾选时只作废没定日期的节点）
        </label>
        <button type="submit" className="button" disabled={busy || closed}>
          {busy ? '正在重新规划…' : '按新依据重新规划'}
        </button>
      </fieldset>
      {closed ? <p className="tool-note">视力规划暂时停止新增和修改，现在可以读已有的计划。</p> : null}
      {formError ? <p role="alert" className="tool-error">{formError}</p> : null}
    </form>
  )
}
