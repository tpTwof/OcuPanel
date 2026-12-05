import { useRef, useState } from 'react'

import { exportAll, getToken } from '../api.js'
import { downloadBlob } from '../patient/download.js'
import { formatDate } from '../patient/formatTime.js'
import { t } from '../i18n.js'
import AccountSettings from './account/AccountSettings.jsx'
import DisplaySettings from './DisplaySettings.jsx'
import PrivacyPolicyLink from './PrivacyPolicyLink.jsx'
import WorkspaceSection from './WorkspaceSection.jsx'

const SECTIONS = {
  account: '账号',
  appearance: '外观',
  language: '语言',
  data: '问询数据',
  archived: '已归档对话',
  privacy: '隐私与服务说明',
}

export default function SettingsView({
  user, sessionCount, archivedSessions = [], busyScopes, deleting, deleteError,
  onLogin, onLogout, onProfileChange, onDeleteAll, onRestore, onOpen, onDelete, onBack,
}) {
  const [section, setSection] = useState('account')
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState('')
  const panel = useRef(null)
  const title = t(SECTIONS[section])
  const navigation = (
    <ul className="section-rail-list">
      {Object.entries(SECTIONS).map(([id, label]) => (
        <li key={id}>
          <button type="button" className="nav-button" aria-current={section === id ? 'page' : undefined}
            onClick={() => {
              setSection(id)
              panel.current?.scrollTo({ top: 0 })
            }}>
            {t(label)}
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
      downloadBlob(`ocupanel-export-${new Date().toISOString().slice(0, 10)}.json`, blob)
    } catch (err) {
      setExportError(err?.message || String(err))
    } finally {
      setExporting(false)
    }
  }

  return (
    <WorkspaceSection title={t('设置与隐私')} navigation={navigation} onBack={onBack}>
      <main ref={panel} className="app-main settings-main" aria-labelledby="settings-section-title" tabIndex={0}>
        <div className="settings-content" key={section}>
          <h1 className="session-title" id="settings-section-title">{title}</h1>
          {section === 'appearance' || section === 'language' ? <DisplaySettings section={section} /> : null}
          {section === 'account' ? (
            user ? (
              <AccountSettings user={user} sessionCount={sessionCount} onProfileChange={onProfileChange}
                onLogout={onLogout} />
            ) : (
              <div className="settings-rows">
                <div className="settings-row">
                  <p>{t('请登录以使用平台功能并访问账号记录。')}</p>
                  <button type="button" className="button primary" onClick={onLogin}>{t('登录或注册')}</button>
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
                      <p>{t('下载当前账号的 AI 医生问询记录副本。')}</p>
                      <button type="button" className="button" onClick={download} disabled={exporting || deleting}>
                        {exporting ? t('正在导出…') : t('导出问询记录（JSON）')}
                      </button>
                    </div>
                    <div className="settings-row">
                      <p>{t('删除当前账号的 AI 医生问询记录及关联资料。删除后无法恢复。')}</p>
                      <button type="button" className="button danger"
                        onClick={() => {
                          setExportError('')
                          onDeleteAll()
                        }}
                        disabled={exporting || deleting || sessionCount === 0}>
                        {deleting ? t('正在清空…') : t('清空问询历史')}
                      </button>
                    </div>
                  </>
                ) : <div className="settings-row"><p>{t('登录后可以导出或清空账号里的 AI 医生问询记录。')}</p></div>}
              </div>
              {exportError || deleteError ? <p className="error settings-error" role="alert">{exportError || deleteError}</p> : null}
            </>
          ) : null}

          {section === 'archived' ? (
            <div className="settings-archived">
              <p className="settings-hint">{t('归档的对话不会出现在左侧记录里，但没有被删除。恢复后回到原来的位置；归档的对话仍可查看、导出与删除。')}</p>
              {archivedSessions.length ? (
                <ul className="settings-archive-list">
                  {archivedSessions.map((item) => {
                    const itemBusy = deleting || busyScopes?.has(`change:${item.session_id}`)
                      || busyScopes?.has(`open:${item.session_id}`)
                    return (
                      <li key={item.session_id} className="settings-archive-row">
                        <div>
                          <p>{item.title || t('未命名问询')}</p>
                          <p className="small">{t('归档于') + ' '}{formatDate(item.archived_at)}{' ' + t('· 原更新时间') + ' '}{formatDate(item.updated_at)}</p>
                        </div>
                        <div className="button-row">
                          <button type="button" className="button" disabled={itemBusy}
                            onClick={() => onOpen(item)}>{t('查看')}</button>
                          <button type="button" className="button" disabled={itemBusy}
                            onClick={() => onRestore(item)}>{t('恢复')}</button>
                          <button type="button" className="button danger" aria-haspopup="dialog" disabled={itemBusy}
                            onClick={() => onDelete(item)}>{t('删除')}</button>
                        </div>
                      </li>
                    )
                  })}
                </ul>
              ) : <p className="muted">{t('还没有已归档的对话。')}</p>}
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
        <h2>{t('数据如何使用')}</h2>
        <ul className="plain-list">
          <li>{t('系统保存你描述的症状、追问答案、眼别与时间，用于判断紧急程度和给出行动指引。')}</li>
          <li>{t('上传的文件和图片随账号会话保存。对话助手读取附件时会核验账号和会话归属。')}</li>
          <li>{t('对话助手将当前消息、同一会话的聊天摘录及相关工具结果发送给平台配置的在线模型。读取图像时，也会发送需要识别的图像。建议由模型根据对话和平台提示生成。')}</li>
          <li>{t('在线模型供应商的数据保留和使用方式取决于此站点的服务配置。提交资料前，请移除与问询无关的身份信息，并查看运营方提供的隐私说明。')} <PrivacyPolicyLink /></li>
        </ul>
      </section>
      <section>
        <h2>{t('记录如何保留与删除')}</h2>
        <ul className="plain-list">
          <li>{t('账号问询记录可跨设备查看，也可以在「问询数据」中导出或清空。')}</li>
          <li>{t('删除单次记录时，在聊天顶部点「管理本次对话」→「删除这次记录」。相关资料、提醒和摘要会一起删除，无法恢复。')}</li>
          <li>{t('儿童检查资料可在「儿童视力成长册」中打印或删除。')}</li>
        </ul>
      </section>
      <section>
        <h2>{t('AI 服务范围')}</h2>
        <ul className="plain-list">
          <li>{t('AI 医生提供自动化眼科自助指引。内容由 AI 生成，供健康信息参考与就医准备。人工接诊、病例派单、人工审核和签发均在服务范围之外。')}</li>
          <li>{t('互联网诊疗由医疗机构提供。确诊、排查严重疾病、开处方、调整剂量或疗程、停换药和签发正式医学报告，请联系医疗机构。')}</li>
          <li>{t('需要现场检查时，指引会给出就医方向，由你自行联系医疗机构。')}</li>
          <li>{t('模型或网络故障时，本轮对话会结束并显示错误；已经保存的记录仍可查看。')}</li>
        </ul>
      </section>
    </div>
  )
}
