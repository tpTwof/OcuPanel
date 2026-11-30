import { useRef, useState } from 'react'

import { exportAll, getToken } from '../api.js'
import AccountSettings from './account/AccountSettings.jsx'
import WorkspaceSection from './WorkspaceSection.jsx'

const SECTIONS = {
  account: '账号',
  data: '问询数据',
  archived: '已归档对话',
  privacy: '隐私与服务说明',
}

function formatDay(value) {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric', year: 'numeric' })
}

export default function SettingsView({
  user, sessionCount, archivedSessions = [], busyScopes, deleting, deleteError,
  onLogin, onLogout, onProfileChange, onDeleteAll, onRestore, onDelete, onBack,
}) {
  const [section, setSection] = useState('account')
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState('')
  const panel = useRef(null)
  const title = SECTIONS[section]
  const navigation = (
    <ul className="section-rail-list">
      {Object.entries(SECTIONS).map(([id, label]) => (
        <li key={id}>
          <button type="button" className="nav-button" aria-current={section === id ? 'page' : undefined}
            onClick={() => {
              setSection(id)
              panel.current?.scrollTo({ top: 0 })
            }}>
            {label}
          </button>
        </li>
      ))}
    </ul>
  )

  const download = async () => {
    const token = getToken()
    if (!token) return
    setExportError('')
    setExporting(true)
    try {
      const text = await exportAll()
      if (getToken() !== token) return
      const blob = new Blob([text], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = `ocupanel-export-${new Date().toISOString().slice(0, 10)}.json`
      link.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      setExportError(err?.message || String(err))
    } finally {
      setExporting(false)
    }
  }

  return (
    <WorkspaceSection title="设置与隐私" navigation={navigation} onBack={onBack}>
      <main ref={panel} className="app-main settings-main" aria-labelledby="settings-section-title" tabIndex={0}>
        <div className="settings-content" key={section}>
          <h1 className="session-title" id="settings-section-title">{title}</h1>
          {section === 'account' ? (
            user ? (
              <AccountSettings user={user} sessionCount={sessionCount} onProfileChange={onProfileChange}
                onLogout={onLogout} />
            ) : (
              <div className="settings-rows">
                <div className="settings-row">
                  <p>当前是访客状态，可以直接问询。登录后可跨设备查看账号里的记录。</p>
                  <button type="button" className="button primary" onClick={onLogin}>登录或注册</button>
                </div>
              </div>
            )
          ) : null}

          {section === 'data' ? (
            <>
              <div className="settings-rows">
                {user ? (
                  <>
                    <div className="settings-row">
                      <p>下载当前账号的 AI 医生问询记录副本。</p>
                      <button type="button" className="button" onClick={download} disabled={exporting || deleting}>
                        {exporting ? '正在导出…' : '导出问询记录（JSON）'}
                      </button>
                    </div>
                    <div className="settings-row">
                      <p>删除当前账号的 AI 医生问询记录及关联资料。删除后无法恢复。</p>
                      <button type="button" className="button danger"
                        onClick={() => {
                          setExportError('')
                          onDeleteAll()
                        }}
                        disabled={exporting || deleting || sessionCount === 0}>
                        {deleting ? '正在清空…' : '清空问询历史'}
                      </button>
                    </div>
                  </>
                ) : <div className="settings-row"><p>登录后可以导出或清空账号里的 AI 医生问询记录。</p></div>}
              </div>
              {exportError || deleteError ? <p className="error settings-error" role="alert">{exportError || deleteError}</p> : null}
            </>
          ) : null}

          {section === 'archived' ? (
            <div className="settings-archived">
              <p className="settings-hint">归档的对话不会出现在左侧记录里，但没有被删除。恢复后回到原来的位置；归档的对话仍可查看、导出与删除。</p>
              {archivedSessions.length ? (
                <ul className="settings-archive-list">
                  {archivedSessions.map((item) => {
                    const itemBusy = deleting || Boolean(busyScopes?.has(`change:${item.session_id}`))
                    return (
                      <li key={item.session_id} className="settings-archive-row">
                        <div>
                          <p>{item.title || '未命名问询'}</p>
                          <p className="small">归档于 {formatDay(item.archived_at)} · 原更新时间 {formatDay(item.updated_at)}</p>
                        </div>
                        <div className="button-row">
                          <button type="button" className="button" disabled={itemBusy}
                            onClick={() => onRestore(item)}>恢复</button>
                          <button type="button" className="button danger" aria-haspopup="dialog" disabled={itemBusy}
                            onClick={() => onDelete(item)}>删除</button>
                        </div>
                      </li>
                    )
                  })}
                </ul>
              ) : <p className="muted">还没有已归档的对话。</p>}
              {!user ? <p className="small muted">访客记录按本机密钥认领，默认保留 30 天，清除浏览器数据会失去访问权限。</p> : null}
            </div>
          ) : null}

          {section === 'privacy' ? <PrivacyAndServiceDetails /> : null}
        </div>
      </main>
    </WorkspaceSection>
  )
}

function PrivacyAndServiceDetails() {
  return (
    <div className="settings-privacy">
      <section>
        <h2>数据如何使用</h2>
        <ul className="plain-list">
          <li>系统保存你描述的症状、追问答案、眼别与时间，用于判断紧急程度和给出行动指引。</li>
          <li>你粘贴的检查单文字会按行保存，方便核对原文。</li>
          <li>对话助手会向平台配置的模型发送当前消息、本窗口按本轮话题选取的历史聊天、术语解释与症状追问原话或摘录、已识别的症状和回答、规则级别以及当前和候选追问，用于选择下一步和核验文字回复。行动建议依据平台已发布的规则生成。</li>
          <li>平台仅收集问询所需的信息，禁止将资料用于模型训练或广告投放。</li>
        </ul>
      </section>
      <section>
        <h2>记录如何保留与删除</h2>
        <ul className="plain-list">
          <li>未登录的记录凭当前浏览器的本机密钥找回。清除浏览器数据会失去访问权限。匿名记录默认保留 30 天，过期记录会在服务启动时清理。</li>
          <li>账号问询记录可跨设备查看，也可以在「问询数据」中导出或清空。</li>
          <li>删除单次记录时，在聊天输入框旁点「+」→「管理本次对话」→「删除这次记录」。相关资料、提醒和摘要会一起删除，无法恢复。</li>
          <li>儿童检查资料可在「儿童视力成长册」中打印或删除。</li>
        </ul>
      </section>
      <section>
        <h2>AI 服务范围</h2>
        <ul className="plain-list">
          <li>AI 医生提供 24 小时自动化眼科自助指引。内容由 AI 生成，供自助指引与研究开发参考。人工接诊、病例派单、人工审核和签发均在服务范围之外。</li>
          <li>互联网诊疗由医疗机构提供。确诊、排查严重疾病、开处方、调整剂量或疗程、停换药和签发正式医学报告，请联系医疗机构。</li>
          <li>需要现场检查时，指引会给出就医方向，由你自行联系医疗机构。</li>
          <li>模型或网络故障时，仍可查看固定的急症清单。</li>
        </ul>
      </section>
    </div>
  )
}
