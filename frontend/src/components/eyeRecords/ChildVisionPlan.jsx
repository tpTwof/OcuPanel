// 儿童视力规划 · 页面容器：孩子切换、计划列表、详情、建计划、重新规划、打印与提醒。
//
// 数据全部来自后端：日期只来自医嘱原文、已发布规则与家长自定；规则未核定时
// 只写「按接诊机构安排」。页面不做任何诊断、处方或疗效表述。
// 切换孩子时先清空上一个孩子的计划状态，再发请求，避免串档。

import { useEffect, useRef, useState, useSyncExternalStore } from 'react'

import {
  AuthError, PlanClosedError, completeChildVisionMilestone, createChildVisionPlan,
  deleteChildVisionPlan, fetchChildVisionAvailability, fetchChildVisionPlan, fetchChildVisionPlans,
  fetchChildVisionReminders, fetchChildVisionRules, fetchEyeChild, fetchEyeChildren, getToken,
  patchChildVisionPlan, printChildVisionPlan, replanChildVisionPlan, skipChildVisionMilestone,
  subscribeToToken,
} from '../../api.js'
import { DOCTOR_PATH, GROWTH_PATH } from '../../routes.js'
import ToolDialog from '../ToolDialog.jsx'
import CreatePlanForm, { ReplanForm } from './CreatePlanForm.jsx'
import PlanDetail from './PlanDetail.jsx'
import PlanPrintView from './PlanPrintView.jsx'
import {
  PLAN_STATUS, REMINDER_STATES, VISIT_TYPES, formatDateTime, nextDueText, windowOf,
} from './planText.js'

import './childVision.css'

const AUTH_HINT = '需要重新登录才能保存。请先登录——这一页填写的内容还在。'

/**
 * @param {{onLogin: Function, onNavigate: Function}} props
 *   `onLogin` 打开登录页并带回跳；`onNavigate` 站内导航（保留前进/后退）。
 */
export default function ChildVisionPlan({ onLogin, onNavigate }) {
  const token = useSyncExternalStore(subscribeToToken, getToken)
  const [availability, setAvailability] = useState({ loading: true })
  const [rules, setRules] = useState({ loading: true })
  const [children, setChildren] = useState({ loading: true })
  const [childId, setChildId] = useState('')
  const [plans, setPlans] = useState({ loading: true })
  const [reminders, setReminders] = useState({ loading: true })
  const [records, setRecords] = useState({ loading: true })
  const [detail, setDetail] = useState(null)
  // 换值时重挂详情：只在「按最新版本重新核对」时使用，普通重读保留本地改动。
  const [detailEpoch, setDetailEpoch] = useState(0)
  const [printData, setPrintData] = useState(null)
  const [view, setView] = useState({ kind: 'list' })
  const [busy, setBusy] = useState(false)
  const [closedNow, setClosedNow] = useState(false)
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const [hint, setHint] = useState('')
  const [listEpoch, setListEpoch] = useState(0)
  const planSequence = useRef(0)
  const recordsSequence = useRef(0)
  const detailId = useRef('')

  useEffect(() => {
    detailId.current = detail?.id || ''
  }, [detail])

  // 收集开关与规则是公开接口，不随登录态变化。
  useEffect(() => {
    let active = true
    fetchChildVisionAvailability().then(
      (data) => { if (active) setAvailability({ data }) },
      (failure) => { if (active) setAvailability({ error: failure.message }) },
    )
    fetchChildVisionRules().then(
      (data) => { if (active) setRules({ data }) },
      (failure) => { if (active) setRules({ error: failure.message }) },
    )
    return () => { active = false }
  }, [])

  // 退出登录（含 401 被动登出）：收起服务端内容，但草稿里家长抄的原文留在这一页。
  useEffect(() => {
    if (token) return
    planSequence.current += 1
    recordsSequence.current += 1
    setChildren({})
    setPlans({})
    setReminders({})
    setRecords({})
    setDetail(null)
    setPrintData(null)
    setView((previous) => (previous.kind === 'create' ? previous : { kind: 'list' }))
  }, [token])

  useEffect(() => {
    if (!token) return undefined
    let active = true
    setChildren({ loading: true })
    fetchEyeChildren().then(
      (items) => {
        if (!active) return
        setChildren({ data: items })
        setChildId((previous) => (
          items.some((item) => item.id === previous) ? previous : (items[0]?.id || '')
        ))
      },
      (failure) => { if (active) setChildren(failure instanceof AuthError ? {} : { error: failure.message }) },
    )
    return () => { active = false }
  }, [token])

  // 计划列表：序号推进让晚到的响应作废，切换孩子不会看到上一个孩子的窗口。
  useEffect(() => {
    const sequence = planSequence.current + 1
    planSequence.current = sequence
    if (!token || !childId) {
      setPlans({})
      return
    }
    setPlans({ loading: true })
    fetchChildVisionPlans(childId).then(
      (data) => { if (planSequence.current === sequence) setPlans({ data: data.items }) },
      (failure) => {
        if (planSequence.current !== sequence) return
        setPlans(failure instanceof AuthError ? {} : { error: failure.message })
      },
    )
  }, [childId, token, listEpoch])

  // 这个孩子的检查记录：既是建计划的依据候选，也是标记完成时要关联的对象。
  useEffect(() => {
    const sequence = recordsSequence.current + 1
    recordsSequence.current = sequence
    if (!token || !childId) {
      setRecords({})
      return
    }
    setRecords({ loading: true })
    fetchEyeChild(childId).then(
      (data) => { if (recordsSequence.current === sequence) setRecords({ data: data.records }) },
      (failure) => {
        if (recordsSequence.current !== sequence) return
        setRecords(failure instanceof AuthError ? {} : { error: failure.message })
      },
    )
  }, [childId, token, listEpoch])

  useEffect(() => {
    if (!token) return undefined
    let active = true
    setReminders({ loading: true })
    fetchChildVisionReminders(30).then(
      (data) => { if (active) setReminders({ data }) },
      (failure) => { if (active) setReminders(failure instanceof AuthError ? {} : { error: failure.message }) },
    )
    return () => { active = false }
  }, [token, listEpoch])

  /** 统一的请求包装：请求中去重，401 / 409 / 503 分别给出可操作的说法。 */
  const run = async (action) => {
    if (busy) return false
    setBusy(true)
    setError('')
    setConflict(false)
    setHint('')
    try {
      await action()
      return true
    } catch (failure) {
      if (failure instanceof AuthError) {
        setError(AUTH_HINT)
        return false
      }
      if (failure instanceof PlanClosedError) {
        setClosedNow(true)
        setHint(failure.message)
        return false
      }
      if (failure.status === 404) {
        // 计划不可见（含换账号、已删除）：收起旧详情、回列表并重读，不泄露原因，也不清 token。
        detailId.current = ''
        setDetail(null)
        setPrintData(null)
        setConflict(false)
        setView({ kind: 'list' })
        setListEpoch((epoch) => epoch + 1)
        setError('当前无法打开')
        return false
      }
      setError(failure.message)
      if (failure.status === 409) {
        setConflict(true)
        await rereadDetail()
      }
      return false
    } finally {
      setBusy(false)
    }
  }

  /** 冲突后重读详情：换掉服务端内容，保留家长这一轮的改动。 */
  const rereadDetail = async () => {
    if (!detailId.current) return
    try {
      const fresh = await fetchChildVisionPlan(detailId.current)
      setDetail(fresh)
    } catch {
      /* 计划可能已被删除：保留页面内容，由家长手动重试或返回列表 */
    }
  }

  /** 「按最新版本重新核对」：重读并丢弃本地改动，由家长重新勾选。 */
  const recheckLatest = () => run(async () => {
    if (!detailId.current) return
    const fresh = await fetchChildVisionPlan(detailId.current)
    setDetail(fresh)
    setDetailEpoch((value) => value + 1)
    setHint('已换成最新版本。请重新核对每一项，再提交。')
  })

  /** 切换孩子：先清空上一个孩子的计划状态，再发请求。 */
  const selectChild = (nextId) => {
    if (!nextId || nextId === childId) return
    planSequence.current += 1
    recordsSequence.current += 1
    setPlans({ loading: true })
    setRecords({ loading: true })
    setDetail(null)
    setPrintData(null)
    setView({ kind: 'list' })
    setError('')
    setConflict(false)
    setHint('')
    setChildId(nextId)
  }

  const openPlan = (planId) => run(async () => {
    const plan = await fetchChildVisionPlan(planId)
    setPrintData(null)
    setDetail(plan)
    setDetailEpoch((value) => value + 1)
    setView({ kind: 'detail' })
  })

  const openReminder = async (item) => {
    if (item.child_id !== childId) selectChild(item.child_id)
    await openPlan(item.plan_id)
  }

  const createPlan = (payload) => run(async () => {
    const plan = await createChildVisionPlan(childId, payload)
    setDetail(plan)
    setDetailEpoch((value) => value + 1)
    setPrintData(null)
    setView({ kind: 'detail' })
    setListEpoch((value) => value + 1)
    setHint('草稿已生成。请逐项核对每个节点的窗口和资料，全部勾选确认后再激活。')
  })

  const patchPlan = (payload) => run(async () => {
    const updated = await patchChildVisionPlan(detail.id, payload)
    setDetail(updated)
    setDetailEpoch((value) => value + 1)
    setListEpoch((value) => value + 1)
    if (updated.warning === 'outside_rule_window') {
      setHint('这个日期晚于平台规则窗口。按医嘱执行；临近规则窗口时，可以和接诊机构确认是否提前。')
    } else if (payload.action === 'activate') {
      setHint('计划已生效，站内提醒开始按窗口计算。')
    } else if (payload.action === 'pause') {
      setHint('计划已暂停，暂停期间不出现在提醒列表里。')
    } else if (payload.action === 'resume') {
      setHint('计划已恢复。')
    } else if (payload.action === 'complete_plan') {
      setHint('计划已结束。已完成的节点仍保留在打印件里。')
    } else {
      setHint('核对结果已保存。可以继续改，全部勾选确认后再激活。')
    }
  })

  const completeMilestone = (milestoneId, payload) => run(async () => {
    const updated = await completeChildVisionMilestone(detail.id, milestoneId, payload)
    setDetail(updated)
    setDetailEpoch((value) => value + 1)
    setListEpoch((value) => value + 1)
    setHint(updated.suggest_replan
      ? '这次检查单里提到了复查或随访。是否据此重新规划，由你决定。'
      : '已记录这次复查完成，关联的是你选的那条检查记录。')
  })

  const skipMilestone = (milestoneId, payload) => run(async () => {
    const updated = await skipChildVisionMilestone(detail.id, milestoneId, payload)
    setDetail(updated)
    setDetailEpoch((value) => value + 1)
    setListEpoch((value) => value + 1)
    setHint('已记录这次没有去的原因。计划不会降级，这个节点仍是未完成。')
  })

  const removePlan = () => run(async () => {
    await deleteChildVisionPlan(detail.id)
    setDetail(null)
    setPrintData(null)
    setView({ kind: 'list' })
    setListEpoch((value) => value + 1)
    setHint('已删除这份计划。已经打印或另存的文件由你保管。')
  })

  const showPrint = () => run(async () => {
    const data = await printChildVisionPlan(detail.id, {})
    setPrintData(data)
    setView({ kind: 'print' })
  })

  const submitReplan = (payload) => run(async () => {
    const updated = await replanChildVisionPlan(detail.id, payload)
    setDetail(updated)
    setDetailEpoch((value) => value + 1)
    setView({ kind: 'detail' })
    setListEpoch((value) => value + 1)
    setHint('已按新依据重新安排，旧节点按你的选择作废。请重新核对新的节点。')
  })

  const childrenList = children.data || []
  const activeChild = childrenList.find((item) => item.id === childId) || null
  const recordList = records.data || []
  const templates = rules.data?.templates || []
  const closed = closedNow || (availability.data ? availability.data.collection_enabled !== true : false)
  const emergency = { href: DOCTOR_PATH, onClick: onNavigate }
  const planItems = plans.data || []

  const printMode = view.kind === 'print' && printData
  const closeEditor = (kind) => {
    setError('')
    setConflict(false)
    setHint('')
    setView({ kind })
  }
  const feedback = <>
    {error ? (
      <div className="tool-actions">
        <p role="alert" className="tool-error">{error}</p>
        {conflict ? (
          <button type="button" className="button tool-secondary" disabled={busy} onClick={recheckLatest}>
            按最新版本重新核对
          </button>
        ) : null}
        {token ? null : <button type="button" className="button" onClick={onLogin}>登录</button>}
      </div>
    ) : null}
    {hint ? <p role="status" className="cv-hint">{hint}</p> : null}
  </>
  const editorEmergency = <a href={DOCTOR_PATH} onClick={onNavigate}>打开儿童急症指引</a>
  const basisHelp = '草稿的初始日期来自医嘱原文或已发布规则。可照原件抄写复查时间，原件没有写时可留空。'

  return (
    <main className="tool-page cv-page">
      {printMode ? (
        <PlanPrintView data={printData} busy={busy} onPrint={() => window.print()} onNavigate={onNavigate}
          onClose={() => { setPrintData(null); setView({ kind: 'detail' }) }} />
      ) : (
        <>
          <header className="tool-header">
            <h1>儿童视力规划</h1>
            <p>把已录入的检查单和医生写的一句话，变成接下来什么时候复查、带什么、看什么变化的安排。</p>
            <p className="tool-note">
              这里只排安排：不判断病情、不算度数、不给用药或训练建议。
              具体复查时间、配镜与治疗由接诊机构决定。
            </p>
          </header>

          <section className="cv-emergency" aria-labelledby="cv-emergency-title">
            <h2 id="cv-emergency-title">突然看不清、眼痛或眼睛受伤？</h2>
            <p>不用等计划里的复查日期，也不用先看计划到哪一步。下面这些情况直接去急诊。</p>
            {rules.data?.emergency_signals?.length ? (
              <ul className="cv-emergency-signals">
                {rules.data.emergency_signals.map((text) => <li key={text}>{text}</li>)}
              </ul>
            ) : <p className="tool-note">急症清单没有读到，请刷新这一页重试；入口仍可直接打开。</p>}
            <div className="tool-actions">
              <a className="button cv-emergency-link" href={DOCTOR_PATH} onClick={onNavigate}>
                打开儿童急症指引
              </a>
              <span className="tool-note">
                急症清单版本 {rules.data?.emergency_rule_version || '读取中'}（与规划规则分开发布）
              </span>
            </div>
          </section>

          {rules.error ? <p className="tool-note">随访节奏没有读出来：{rules.error}。已有计划仍可查看。</p> : null}
          {availability.error ? (
            <p className="tool-note">暂时读不到可用状态：{availability.error}。可以继续读已有计划。</p>
          ) : null}
          {closed ? (
            <p className="tool-note">视力规划暂时停止新增和修改。已有计划仍可查看、打印与删除。</p>
          ) : null}

          {!token ? (
            <section className="cv-login" aria-labelledby="cv-login-title">
              <h2 id="cv-login-title">规划保存在监护人账号下</h2>
              <p>孩子和检查记录来自成长册，所以需要先登录。登录后会回到这一页。</p>
              <button type="button" className="button" onClick={onLogin}>登录后继续</button>
            </section>
          ) : null}

          {view.kind === 'list' ? feedback : null}

          {token ? (
            children.loading ? <p role="status">正在读取孩子的成长册…</p> : null
          ) : null}
          {token && children.error ? (
            <div className="tool-actions">
              <p role="alert" className="tool-error">{children.error}</p>
              <button type="button" className="button tool-secondary" onClick={() => setListEpoch((value) => value + 1)}>
                重新读取
              </button>
            </div>
          ) : null}
          {token && children.data && !childrenList.length ? (
            <section className="cv-empty" aria-labelledby="cv-empty-title">
              <h2 id="cv-empty-title">还没有孩子的成长册</h2>
              <p>计划用成长册里的检查记录作依据。先在成长册建册，再录一张学校筛查或门诊检查。</p>
              <a className="button" href={GROWTH_PATH} onClick={onNavigate}>打开成长册</a>
            </section>
          ) : null}
          {token && childrenList.length ? (
            <div className="cv-child">
              <label className="tool-inline-label">当前孩子
                <select value={childId} onChange={(event) => selectChild(event.target.value)}>
                  {childrenList.map((item) => <option key={item.id} value={item.id}>{item.nickname}</option>)}
                </select>
              </label>
              <p className="tool-note">切换孩子会先清空上一个孩子的计划，再重新读取。</p>
            </div>
          ) : null}

          {view.kind === 'create' ? (
            <ToolDialog title={activeChild ? `${activeChild.nickname}的新计划` : '新建计划'}
              busy={busy} onClose={() => closeEditor('list')} footerAction={editorEmergency}
              help={`${basisHelp} 家长补充的话会标为「家长自定」。`}>
              {feedback}
              <CreatePlanForm records={recordList} templates={templates} closed={closed} busy={busy}
                signedIn={Boolean(token)} onCreate={createPlan} onNavigate={onNavigate} />
            </ToolDialog>
          ) : null}

          {view.kind === 'replan' && detail ? (
            <ToolDialog title="按新记录重新规划" busy={busy} onClose={() => closeEditor('detail')}
              footerAction={editorEmergency}
              help={<>
                <p>{basisHelp}</p>
                <p>重新规划会更新版本和依据。已完成的节点可继续查看、打印，作废节点会保留在记录中。</p>
              </>}>
              {feedback}
              <ReplanForm records={recordList} closed={closed} busy={busy}
                onSubmit={submitReplan} onNavigate={onNavigate} />
            </ToolDialog>
          ) : null}

          {(view.kind === 'detail' || view.kind === 'replan') && detail ? (
            <PlanDetail key={`${detail.id}:${detailEpoch}`} plan={detail} records={recordList}
              closed={closed} busy={busy}
              onBack={() => {
                setDetail(null)
                setError('')
                setConflict(false)
                setHint('')
                setView({ kind: 'list' })
              }}
              onPatch={patchPlan} onCompleteMilestone={completeMilestone} onSkipMilestone={skipMilestone}
              onDelete={removePlan} onPrint={showPrint}
              onReplan={() => { setError(''); setConflict(false); setHint(''); setView({ kind: 'replan' }) }}
              emergency={emergency} watchVerdicts={rules.data?.watch_verdicts}
              onNavigate={onNavigate} feedback={view.kind === 'detail' ? feedback : null} />
          ) : null}

          {(view.kind === 'list' || view.kind === 'create') && token && childId ? (
            <>
              <section className="cv-plans" aria-labelledby="cv-plans-title">
                <div className="tool-heading-row">
                  <h2 id="cv-plans-title">
                    {activeChild ? `${activeChild.nickname}的复查计划` : '复查计划'}
                  </h2>
                  <div className="tool-actions">
                    <button type="button" className="button" aria-haspopup="dialog" disabled={busy || closed}
                      onClick={() => { setError(''); setConflict(false); setHint(''); setView({ kind: 'create' }) }}>
                      新建计划
                    </button>
                    <button type="button" className="button tool-secondary" disabled={busy}
                      onClick={() => setListEpoch((value) => value + 1)}>
                      重新读取
                    </button>
                  </div>
                </div>
                <p className="tool-note">
                  计划要家长逐项核对确认后才生效。生效前不会生成任何提醒。
                </p>
                {plans.loading ? <p role="status">正在读取计划…</p> : null}
                {plans.error ? (
                  <p role="alert" className="tool-error">{plans.error}</p>
                ) : null}
                {planItems.length ? (
                  <ul className="cv-plan-list">
                    {planItems.map((item) => (
                      <li key={item.id} className="cv-plan-row">
                        <div className="cv-plan-main">
                          <div className="tool-heading-row">
                            <h3>复查计划</h3>
                            <span className="cv-badge">{PLAN_STATUS[item.status] || item.status}</span>
                          </div>
                          <p>{nextDueText(item.next_due)}</p>
                          <p className="tool-note">
                            规则版本 {item.rule_version} · 第 {item.revision} 版 ·
                            更新于 {formatDateTime(item.updated_at)}
                          </p>
                        </div>
                        <button type="button" className="button tool-secondary" disabled={busy}
                          onClick={() => openPlan(item.id)}>
                          打开计划
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : (plans.loading ? null : (
                  <p className="tool-note">
                    还没有计划。先勾选检查记录、抄下医嘱原文，生成草稿后再逐项确认。
                  </p>
                ))}
              </section>

              <section className="cv-reminders" aria-labelledby="cv-reminders-title">
                <h2 id="cv-reminders-title">接下来要去的复查</h2>
                <p className="tool-note">
                  只列出进行中的计划。没定日期的节点显示「按接诊机构安排」，由接诊机构告诉你具体时间。
                </p>
                {reminders.loading ? <p role="status">正在读取提醒…</p> : null}
                {reminders.error ? <p role="alert" className="tool-error">{reminders.error}</p> : null}
                {reminders.data?.overdue_count ? (
                  <p className="cv-hint">
                    有 {reminders.data.overdue_count} 项已经逾期。逾期不改变计划，也不会把紧急程度降下来。
                  </p>
                ) : null}
                {reminders.data?.items?.length ? (
                  <ul className="cv-reminder-list">
                    {reminders.data.items.map((item) => (
                      <li key={`${item.plan_id}:${item.milestone_id}`}>
                        <div>
                          <p>
                            <strong>{item.child_nickname}</strong> ·
                            {' '}{VISIT_TYPES[item.visit_type] || '复查'} ·
                            {' '}{windowOf(item.due_start, item.due_end)}
                          </p>
                          <p className="tool-note">{REMINDER_STATES[item.state] || item.state}</p>
                        </div>
                        <button type="button" className="button tool-secondary" disabled={busy}
                          onClick={() => openReminder(item)}>
                          打开这份计划
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : (reminders.data ? <p className="tool-note">三十天内没有要去的复查。</p> : null)}
              </section>
            </>
          ) : null}
        </>
      )}
    </main>
  )
}
