// 一份计划的详情与操作：逐项核对、激活、完成、未完成、暂停、恢复、结束、打印、重新规划。
//
// 前端只做提示，状态迁移都由后端判定：未逐项确认时激活按钮不可用并说明原因，
// 后端也会以 422「请先逐项核对并确认每个随访节点」拒绝。版本冲突（409）时
// 这一页保留本地改动，由家长按最新版本重新核对。

import { useState } from 'react'

import { GROWTH_PATH } from '../../routes.js'
import ConfirmDialog from '../ConfirmDialog.jsx'
import ToolDialog from '../ToolDialog.jsx'
import { MilestoneCard } from './PlanMilestones.jsx'
import {
  MAX_NOTE, PLAN_STATUS, SKIP_REASONS, examSummary, formatDateTime, planStatusHint, todayISO,
} from './planText.js'

/** 本地核对状态：以服务端值为初值，之后由家长改写。 */
function seedEdits(plan) {
  return Object.fromEntries(plan.milestones.map((milestone) => [milestone.id, {
    due_start: milestone.due_start || '',
    due_end: milestone.due_end || '',
    confirmed: Boolean(milestone.confirmed),
  }]))
}

/**
 * 计划详情。
 * @param {object} props
 * @param {object} props.plan 计划详情（含 milestones、basis、notices）
 * @param {Array<object>} props.records 这个孩子的检查记录，用于标记完成时挑选
 * @param {boolean} props.closed 收集开关关闭（创建、调整、激活、重新规划不可用）
 * @param {boolean} props.busy 请求中
 * @param {Function} props.onBack 返回列表
 * @param {Function} props.onPatch 提交 PATCH（activate / adjust / pause / resume / complete_plan）
 * @param {(milestoneId: string, payload: object) => Promise<boolean>} props.onCompleteMilestone 标记完成
 * @param {(milestoneId: string, payload: object) => Promise<boolean>} props.onSkipMilestone 标记未完成
 * @param {Function} props.onDelete 撤回并删除
 * @param {Function} props.onPrint 打开打印预览
 * @param {Function} props.onReplan 打开重新规划
 * @param {{href: string, onClick: Function}|null} props.emergency 急症指引入口
 * @param {{cleared?: string, reported?: string}} [props.watchVerdicts] 观察项结论，来自规则表
 * @param {Function} props.onNavigate 站内跳转
 */
export default function PlanDetail({
  plan, records, closed, busy, onBack, onPatch, onCompleteMilestone, onSkipMilestone,
  onDelete, onPrint, onReplan, emergency, watchVerdicts, onNavigate, feedback,
}) {
  const [edits, setEdits] = useState(() => seedEdits(plan))
  const [openForm, setOpenForm] = useState(null)
  const [formError, setFormError] = useState('')
  const [examId, setExamId] = useState('')
  const [completedOn, setCompletedOn] = useState(todayISO)
  const [skipReason, setSkipReason] = useState(SKIP_REASONS[0].value)
  const [skipNote, setSkipNote] = useState('')
  const [confirm, setConfirm] = useState(null)

  const pending = plan.milestones.filter((milestone) => milestone.status === 'pending')
  const unconfirmed = pending.filter((milestone) => !edits[milestone.id]?.confirmed)
  const recordsById = new Map(records.map((exam) => [exam.id, exam]))
  const draft = plan.status === 'draft'
  const canRecord = plan.status === 'active' || plan.status === 'paused'
  const closeForm = () => {
    setOpenForm(null)
    setFormError('')
  }
  const failureMessage = formError ? <p role="alert" className="tool-error">{formError}</p> : null
  const emergencyLink = emergency ? <a href={emergency.href} onClick={emergency.onClick}>打开儿童急症指引</a> : null

  const changeDate = (id, field, value) => setEdits((previous) => ({
    ...previous, [id]: { ...previous[id], [field]: value },
  }))
  const changeConfirmed = (id, value) => setEdits((previous) => ({
    ...previous, [id]: { ...previous[id], confirmed: value },
  }))

  /** 只提交本地改过的字段，避免把没碰过的节点写一遍。 */
  const patches = () => pending.map((milestone) => {
    const edit = edits[milestone.id]
    if (!edit) return null
    const patch = { id: milestone.id }
    if (edit.confirmed !== Boolean(milestone.confirmed)) patch.confirmed = edit.confirmed
    if ((edit.due_start || null) !== (milestone.due_start || null)) patch.due_start = edit.due_start || null
    if ((edit.due_end || null) !== (milestone.due_end || null)) patch.due_end = edit.due_end || null
    return patch
  }).filter(Boolean)

  /** 提交前的本地校验：后端也会校验，这里只让家长少走一趟。 */
  const dateProblem = () => {
    for (const milestone of pending) {
      const edit = edits[milestone.id]
      if (!edit) continue
      if (Boolean(edit.due_start) !== Boolean(edit.due_end)) {
        return `第 ${milestone.seq} 项：开始和结束日期要么都填，要么都留空。`
      }
      if (edit.due_start && edit.due_end && edit.due_start > edit.due_end) {
        return `第 ${milestone.seq} 项：开始日期不能晚于结束日期。`
      }
    }
    return ''
  }

  const saveEdits = async () => {
    const problem = dateProblem()
    if (problem) { setFormError(problem); return }
    setFormError('')
    const ok = await onPatch({ expected_revision: plan.revision, action: 'adjust', milestones: patches() })
    if (ok) closeForm()
  }

  const activate = async () => {
    if (unconfirmed.length) {
      setFormError(`还有 ${unconfirmed.length} 项没有勾选「我已核对」，所以现在不能激活。`)
      return
    }
    const problem = dateProblem()
    if (problem) { setFormError(problem); return }
    setFormError('')
    const ok = await onPatch({ expected_revision: plan.revision, action: 'activate', milestones: patches() })
    if (ok) closeForm()
  }

  const openMilestoneForm = (id, kind) => {
    setFormError('')
    setExamId('')
    setCompletedOn(todayISO())
    setSkipReason(SKIP_REASONS[0].value)
    setSkipNote('')
    setOpenForm({ id, kind })
  }

  const submitComplete = async (event) => {
    event.preventDefault()
    if (!examId) { setFormError('请选一条这个孩子的检查记录。'); return }
    setFormError('')
    const ok = await onCompleteMilestone(openForm.id, { exam_id: examId, completed_on: completedOn })
    if (ok) closeForm()
  }

  const submitSkip = async (event) => {
    event.preventDefault()
    const note = skipNote.trim()
    if (skipReason === 'other' && !note) { setFormError('选「其它原因」时，请补一句说明。'); return }
    setFormError('')
    const ok = await onSkipMilestone(openForm.id, { reason: skipReason, note: note ? note.slice(0, MAX_NOTE) : null })
    if (ok) closeForm()
  }

  const finishPlan = () => setConfirm('finish')

  const removePlan = () => setConfirm('delete')

  return (
    <section className="cv-detail" aria-labelledby="cv-detail-title">
      <div className="tool-heading-row">
        <h2 id="cv-detail-title">复查计划</h2>
        <div className="tool-actions">
          <span className="cv-badge">{PLAN_STATUS[plan.status] || plan.status}</span>
          <button type="button" className="button tool-secondary" onClick={onBack} disabled={busy}>
            返回计划列表
          </button>
        </div>
      </div>
      <p>{planStatusHint(plan.status)}</p>
      {openForm ? null : feedback}
      <p className="tool-note">
        规划规则版本 {plan.rule_version} · 急症清单版本 {plan.emergency_rule_version} ·
        第 {plan.revision} 版 · 更新于 {formatDateTime(plan.updated_at)}
        {plan.activated_at ? ` · 生效于 ${formatDateTime(plan.activated_at)}` : ''}
      </p>

      <section className="cv-basis-summary" aria-labelledby="cv-basis-title">
        <h3 id="cv-basis-title">这份计划依据什么</h3>
        <ul className="cv-inline-list">
          {plan.basis.exam_ids.map((id) => (
            <li key={id}>
              {recordsById.get(id)
                ? examSummary(recordsById.get(id))
                : '一条已被删除的检查记录（请对照原件）'}
            </li>
          ))}
        </ul>
        {plan.basis.advice.length ? (
          <ul className="cv-advice-quotes">
            {plan.basis.advice.map((item) => (
              <li key={item.exam_id}>
                「{item.quote}」
                <span className="cv-value-source">
                  （原件摘录{item.written_on ? ` · 书写日期 ${item.written_on}` : ''}）
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="tool-note">没有抄到写明时间的医嘱原文，日期只来自平台规则或家长自定。</p>
        )}
        {plan.basis.parent_note ? (
          <p className="cv-quote">家长补充：{plan.basis.parent_note}<span className="cv-value-source">（家长自填）</span></p>
        ) : null}
        <p className="tool-note">随访节奏：{plan.basis.template_key}<span className="cv-value-source">（平台规则）</span></p>
      </section>

      <ol className="cv-milestones">
        {plan.milestones.map((milestone) => (
          <MilestoneCard key={milestone.id} milestone={milestone} plan={plan} recordsById={recordsById}
            emergency={emergency} watchVerdicts={watchVerdicts}
            footer={canRecord && milestone.status === 'pending' ? (
              <div className="cv-milestone-actions">
                <div className="tool-actions">
                  <button type="button" className="button tool-secondary" aria-haspopup="dialog" disabled={busy}
                    onClick={() => openMilestoneForm(milestone.id, 'complete')}>标记完成</button>
                  <button type="button" className="button tool-secondary" aria-haspopup="dialog" disabled={busy}
                    onClick={() => openMilestoneForm(milestone.id, 'skip')}>标记未完成</button>
                </div>
                {openForm?.id === milestone.id && openForm.kind === 'complete' ? (
                  <ToolDialog title={`标记第 ${milestone.seq} 项完成`} busy={busy}
                    onClose={closeForm} footerAction={emergencyLink} compact>
                    <form className="cv-subform" onSubmit={submitComplete}>
                      <label>用哪一次检查作为这次复查
                        <select value={examId} onChange={(event) => setExamId(event.target.value)} required>
                          <option value="">请选一条检查记录</option>
                          {records.map((exam) => (
                            <option key={exam.id} value={exam.id}>{examSummary(exam)}</option>
                          ))}
                        </select>
                      </label>
                      <label>检查日期
                        <input type="date" value={completedOn} required
                          onChange={(event) => setCompletedOn(event.target.value)} />
                      </label>
                      {records.length ? null : (
                        <p className="tool-note">
                          这个孩子还没有检查记录。先在
                          <a href={GROWTH_PATH} onClick={onNavigate}>成长册</a>
                          添加一次，再来标记完成。
                        </p>
                      )}
                      <div className="tool-actions">
                        <button type="submit" className="button" disabled={busy || !examId || !records.length}>
                          记录完成
                        </button>
                      </div>
                    </form>
                    {failureMessage}
                    {feedback}
                  </ToolDialog>
                ) : null}
                {openForm?.id === milestone.id && openForm.kind === 'skip' ? (
                  <ToolDialog title={`标记第 ${milestone.seq} 项未完成`} busy={busy}
                    onClose={closeForm} footerAction={emergencyLink} compact
                    help="这里记录未完成的原因。复查节点保留在计划中，紧急程度保持原样。">
                    <form className="cv-subform" onSubmit={submitSkip}>
                      <label>这次为什么没去
                        <select value={skipReason} onChange={(event) => setSkipReason(event.target.value)}>
                          {SKIP_REASONS.map((item) => (
                            <option key={item.value} value={item.value}>{item.label}</option>
                          ))}
                        </select>
                      </label>
                      {skipReason === 'other' ? (
                        <label>补一句说明（必填，最多 {MAX_NOTE} 字）
                          <input value={skipNote} maxLength={MAX_NOTE} required
                            onChange={(event) => setSkipNote(event.target.value)} />
                        </label>
                      ) : null}
                      <div className="tool-actions">
                        <button type="submit" className="button" disabled={busy}>记录未完成</button>
                      </div>
                    </form>
                    {failureMessage}
                    {feedback}
                  </ToolDialog>
                ) : null}
              </div>
            ) : null} />
        ))}
      </ol>

      {plan.notices.length ? (
        <ul className="cv-notices">
          {plan.notices.map((text) => <li key={text}>{text}</li>)}
        </ul>
      ) : null}

      {draft ? (
        <section className="cv-actions" aria-labelledby="cv-draft-actions">
          <h3 id="cv-draft-actions">草稿核对</h3>
          <p className="tool-note">
            全部 {pending.length} 项都勾选「我已核对」后才能激活。激活后开始按窗口生成站内提醒。
          </p>
          {unconfirmed.length ? (
            <p className="tool-note">
              还有 {unconfirmed.length} 项没有勾选，所以现在不能激活。
            </p>
          ) : null}
          {closed ? <p className="tool-note">视力规划暂时停止新增和修改，草稿可以查看但不能激活。</p> : null}
          <div className="tool-actions">
            <button type="button" className="button" aria-haspopup="dialog" disabled={busy || closed}
              onClick={() => openMilestoneForm(null, 'review')}>核对草稿</button>
            <button type="button" className="button tool-secondary" disabled={busy} onClick={removePlan}>
              撤回并删除计划
            </button>
          </div>
          {openForm?.kind === 'review' ? (
            <ToolDialog title="核对复查计划草稿" busy={busy} onClose={closeForm} footerAction={emergencyLink}
              help="可以先保存核对结果，稍后继续。全部核对并激活后才会生成提醒。">
              <ol className="cv-milestones">
                {pending.map((milestone) => (
                  <MilestoneCard key={milestone.id} milestone={milestone} plan={plan} recordsById={recordsById}
                    showWatch={false} footer={(
                      <fieldset className="cv-confirm" disabled={busy || closed}>
                        <legend>核对这一项</legend>
                        <div className="cv-dates">
                          <label>开始日期
                            <input type="date" value={edits[milestone.id]?.due_start ?? ''}
                              required={Boolean(milestone.due_start)}
                              onChange={(event) => changeDate(milestone.id, 'due_start', event.target.value)} />
                          </label>
                          <label>结束日期
                            <input type="date" value={edits[milestone.id]?.due_end ?? ''}
                              required={Boolean(milestone.due_end)}
                              onChange={(event) => changeDate(milestone.id, 'due_end', event.target.value)} />
                          </label>
                        </div>
                        <p className="tool-note">
                          {milestone.due_start
                            ? '这个日期来自上面的依据。可以改早；改晚不能超过平台规则的上限，超出会被拒绝。'
                            : '还没有日期：留空就写「按接诊机构安排」。要自己填，请把起止两天都填上。'}
                        </p>
                        <label className="tool-check">
                          <input type="checkbox" checked={Boolean(edits[milestone.id]?.confirmed)}
                            onChange={(event) => changeConfirmed(milestone.id, event.target.checked)} />
                          我已按原件核对过这一项的时间、去向和要带的东西
                        </label>
                      </fieldset>
                    )} />
                ))}
              </ol>
              {unconfirmed.length ? <p className="tool-note">还有 {unconfirmed.length} 项未核对。</p> : null}
              {failureMessage}
              {feedback}
              <div className="tool-actions">
                <button type="button" className="button" disabled={busy || closed || unconfirmed.length > 0}
                  onClick={activate}>确认无误，激活计划</button>
                <button type="button" className="button tool-secondary" disabled={busy || closed}
                  onClick={saveEdits}>只保存核对结果</button>
              </div>
            </ToolDialog>
          ) : null}
        </section>
      ) : (
        <section className="cv-actions" aria-labelledby="cv-plan-actions">
          <h3 id="cv-plan-actions">接下来可以做什么</h3>
          <div className="tool-actions">
            {plan.status === 'active' ? (
              <button type="button" className="button tool-secondary" disabled={busy}
                onClick={() => onPatch({ expected_revision: plan.revision, action: 'pause' })}>
                暂停计划
              </button>
            ) : null}
            {plan.status === 'paused' ? (
              <button type="button" className="button tool-secondary" disabled={busy}
                onClick={() => onPatch({ expected_revision: plan.revision, action: 'resume' })}>
                恢复计划
              </button>
            ) : null}
            {plan.status === 'active' || plan.status === 'paused' ? (
              <button type="button" className="button tool-secondary" disabled={busy} onClick={finishPlan}>
                结束这份计划
              </button>
            ) : null}
            <button type="button" className="button" disabled={busy} onClick={onPrint}>打印带走</button>
            {plan.status !== 'completed' ? (
              <button type="button" className="button tool-secondary" aria-haspopup="dialog" disabled={busy || closed}
                onClick={onReplan}>按新记录重新规划</button>
            ) : null}
            <button type="button" className="button tool-secondary" disabled={busy} onClick={onBack}>
              返回计划列表
            </button>
            <button type="button" className="button tool-secondary" disabled={busy} onClick={removePlan}>
              撤回并删除计划
            </button>
          </div>
          {plan.status === 'completed' ? (
            <p className="tool-note">这份计划已结束。要接着排下一段，请新建一份计划。</p>
          ) : null}
        </section>
      )}

      {confirm === 'finish' ? (
        <ConfirmDialog
          title="结束这份计划"
          detail="还没完成的节点会标为「已被新安排替代」，已完成的记录仍保留在打印件里。"
          confirmLabel="结束计划"
          progressLabel="正在结束…"
          danger={false}
          busy={busy}
          onConfirm={async () => {
            setFormError('')
            await onPatch({ expected_revision: plan.revision, action: 'complete_plan' })
            return true
          }}
          onClose={() => setConfirm(null)} />
      ) : null}
      {confirm === 'delete' ? (
        <ConfirmDialog
          title="撤回并删除这份计划"
          detail="删除后无法恢复；已经打印或另存的文件由你保管。"
          confirmLabel="撤回并删除"
          progressLabel="正在删除…"
          busy={busy}
          onConfirm={async () => {
            await onDelete()
            return true
          }}
          onClose={() => setConfirm(null)} />
      ) : null}

    </section>
  )
}
