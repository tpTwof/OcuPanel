import {
  ARCHIVE_PATH, CARE_NAV_PATH, CLINIC_GUIDE_PATH, EDIT_PATH, FILES_PATH, GROWTH_PATH, PLAN_PATH,
  isCampusDetailPath, isVisitPath,
} from '../routes.js'
import WorkspaceSection from './WorkspaceSection.jsx'

const TOOL_GROUPS = [
  {
    label: '记录',
    items: [
      { path: ARCHIVE_PATH, label: '眼健康档案' },
      { path: GROWTH_PATH, label: '儿童视力成长册' },
      { path: FILES_PATH, label: '文件与附件' },
    ],
  },
  {
    label: '安排',
    items: [
      { path: PLAN_PATH, label: '儿童视力规划' },
      { path: EDIT_PATH, label: '就诊准备单', matches: isVisitPath },
    ],
  },
  {
    label: '就医',
    items: [
      { path: CARE_NAV_PATH, label: '就医导航', matches: isCampusDetailPath },
      { path: CLINIC_GUIDE_PATH, label: '门诊宣教' },
    ],
  },
]

export default function ToolsWorkspace({ page, panelRef, onNavigate, onBack, children }) {
  const navigation = TOOL_GROUPS.map(({ label, items }) => (
    <section className="section-rail-group" key={label} aria-label={label}>
      <h3>{label}</h3>
      <ul className="section-rail-list">
        {items.map((item) => (
          <li key={item.path}>
            <a className="nav-button" href={item.path} onClick={onNavigate}
              aria-current={page === item.path || item.matches?.(page) ? 'page' : undefined}>
              {item.label}
            </a>
          </li>
        ))}
      </ul>
    </section>
  ))

  return (
    <WorkspaceSection title="就医工具" navigation={navigation} onBack={onBack}>
      <div ref={panelRef} className="app-main tool-host" role="region" aria-label="就医工具内容" tabIndex={0}>
        {children}
      </div>
    </WorkspaceSection>
  )
}
