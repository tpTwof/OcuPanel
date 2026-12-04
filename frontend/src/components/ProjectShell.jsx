import { Component, Suspense, lazy, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'

import LoginView from './login/LoginView.jsx'
import { fetchMe, getToken, subscribeToToken } from '../api.js'
import { t } from '../i18n.js'
import {
  ARCHIVE_PATH, CARE_NAV_PATH, CLINIC_GUIDE_PATH, DOCTOR_PATH, EDIT_PATH, GROWTH_PATH,
  HOME_PATH, LIST_PATH, LOGIN_PATH, PAGE_TITLES, PLAN_PATH, isVisitPath, isCampusDetailPath,
  loginHref, campusDetailId,
} from '../routes.js'

const ROUTE_LOADERS = {
  archive: () => import('./eyeRecords/EyeHealthArchive.jsx'),
  growth: () => import('./eyeRecords/GrowthBook.jsx'),
  plan: () => import('./eyeRecords/ChildVisionPlan.jsx'),
  visit: () => import('./VisitPrep.jsx'),
  careNav: () => import('./careNav/CareNavPage.jsx'),
  campusDetail: () => import('./careNav/CampusDetailPage.jsx'),
  clinicGuide: () => import('./clinicGuide/ClinicGuidePage.jsx'),
}

function createLazyRoutes() {
  return {
    EyeHealthArchive: lazy(ROUTE_LOADERS.archive),
    GrowthBook: lazy(ROUTE_LOADERS.growth),
    ChildVisionPlan: lazy(ROUTE_LOADERS.plan),
    VisitPrep: lazy(ROUTE_LOADERS.visit),
    CareNavPage: lazy(ROUTE_LOADERS.careNav),
    CampusDetailPage: lazy(ROUTE_LOADERS.campusDetail),
    ClinicGuidePage: lazy(ROUTE_LOADERS.clinicGuide),
  }
}

class RouteErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { failed: false }
  }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  componentDidUpdate(prevProps) {
    if (this.state.failed && (prevProps.resetKey !== this.props.resetKey || prevProps.retryKey !== this.props.retryKey)) {
      this.setState({ failed: false })
    }
  }

  render() {
    if (this.state.failed) {
      return (
        <div className="boot" role="alert">
          <p>{t('页面加载失败，请重试。')}</p>
          <button type="button" className="button" onClick={this.props.onRetry}>{t('重试')}</button>
        </div>
      )
    }
    return this.props.children
  }
}

// 壳层只负责三件事：路径 → 页面、标题、导航。
// `/` 是对话。DoctorWorkspace 根据路径显示会话侧栏或就医工具分栏。

const currentPath = () => window.location.pathname.replace(/\/$/, '') || HOME_PATH

function getPage() {
  const path = currentPath()
  const known = Object.hasOwn(PAGE_TITLES, path) || isVisitPath(path) || isCampusDetailPath(path) ? path : HOME_PATH
  // 旧地址 `/ai-doctor` 并入 `/`，对外不再区分。
  return known === DOCTOR_PATH ? HOME_PATH : known
}

export default function ProjectShell({ DoctorWorkspace, language }) {
  const [page, setPage] = useState(getPage)
  // 完整地址（含查询串）：`/login?next=…` 换目标时路径不变，靠它触发重渲染。
  const [href, setHref] = useState(() => `${window.location.pathname}${window.location.search}`)
  const token = useSyncExternalStore(subscribeToToken, getToken)
  const [verification, setVerification] = useState(null)
  const [attempt, setAttempt] = useState(0)
  const [routeRetry, setRouteRetry] = useState(0)
  const lazyRoutes = useMemo(() => createLazyRoutes(), [routeRetry])
  const visitGuard = useRef(null)
  const position = useRef({ page, index: 0 })
  const restoring = useRef(false)

  const syncPage = () => {
    const next = getPage()
    position.current = { page: next, index: window.history.state?.position ?? 0 }
    setPage(next)
    setHref(`${window.location.pathname}${window.location.search}`)
  }

  useEffect(() => {
    // 旧地址直接替换成 `/`，不留一条多余的历史记录。
    if (currentPath() === DOCTOR_PATH) window.history.replaceState(window.history.state, '', HOME_PATH)
    window.history.replaceState({ ...window.history.state, position: position.current.index }, '')
    const onPop = () => {
      if (restoring.current) {
        restoring.current = false
        syncPage()
        return
      }
      const previous = position.current
      const next = getPage()
      if (previous.page !== next && visitGuard.current?.(previous.page, next) === false) {
        const target = window.history.state?.position
        if (Number.isInteger(target) && target !== previous.index) {
          restoring.current = true
          window.history.go(previous.index - target)
        } else {
          window.history.pushState({ position: previous.index }, '', previous.page)
        }
        return
      }
      syncPage()
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])

  useEffect(() => {
    const fallback = isCampusDetailPath(page) ? PAGE_TITLES[CARE_NAV_PATH] : PAGE_TITLES[EDIT_PATH]
    document.title = t(PAGE_TITLES[page] ?? fallback)
  }, [page, language])

  useEffect(() => {
    if (token || page === LOGIN_PATH) return
    window.history.replaceState(window.history.state, '', loginHref(href))
    syncPage()
  }, [token, page, href])

  useEffect(() => {
    if (!token) return undefined
    let active = true
    fetchMe()
      .then(({ user }) => { if (active) setVerification({ token, attempt, user }) })
      .catch(() => { if (active) setVerification({ token, attempt, user: null }) })
    return () => { active = false }
  }, [token, attempt])

  /** 新增一条历史记录（保留前进/后退）。`pathname` 可以带查询串，如 `/login?next=…`。 */
  const open = (pathname) => {
    const target = pathname === DOCTOR_PATH ? HOME_PATH : pathname
    if (target === `${window.location.pathname}${window.location.search}`) return
    window.history.pushState({ position: position.current.index + 1 }, '', target)
    syncPage()
  }
  /** 替换当前历史记录（不新增条目）。登录成功后用它跳回目标页，后退就不会回到登录页。 */
  const replace = (pathname) => {
    const target = pathname === DOCTOR_PATH ? HOME_PATH : pathname
    window.history.replaceState({ position: position.current.index }, '', target)
    syncPage()
  }

  /** 既接 `<a onClick>` 的事件，也接一个站内路径（工具页里不带链接的跳转，如文件页复制后去对话）。 */
  const navigate = (target) => {
    let pathname
    if (typeof target === 'string') {
      if (!target.startsWith('/')) return
      pathname = target === DOCTOR_PATH ? HOME_PATH : target
      if (page !== pathname && visitGuard.current?.(page, pathname) === false) return
      open(pathname)
      return
    }
    if (target.button !== 0 || target.ctrlKey || target.metaKey || target.shiftKey || target.altKey) return
    target.preventDefault()
    const href = target.currentTarget.getAttribute('href') || ''
    if (!href.startsWith('/')) return
    const query = href.indexOf('?')
    pathname = query === -1 ? href : href.slice(0, query)
    if (page !== pathname && visitGuard.current?.(page, pathname) === false) return
    open(href)
  }

  /** 从工具页回到对话。准备单有未保存内容时先过草稿确认，用户取消就留在原页。 */
  const leaveTool = () => {
    if (page !== HOME_PATH && visitGuard.current?.(page, HOME_PATH) === false) return false
    open(HOME_PATH)
    return true
  }

  if (page === LOGIN_PATH) {
    return <div className="app-main login-host"><LoginView key={href} onDone={replace} /></div>
  }
  if (!token) return null
  if (verification?.token !== token || verification.attempt !== attempt) {
    return <p className="boot" role="status">{t('正在核验登录…')}</p>
  }
  if (!verification.user) {
    return <div className="boot" role="alert">
      <p>{t('暂时无法核验登录状态。')}</p>
      <button type="button" className="button" onClick={() => setAttempt((value) => value + 1)}>{t('重试')}</button>
    </div>
  }

  const {
    EyeHealthArchive,
    GrowthBook,
    ChildVisionPlan,
    VisitPrep,
    CareNavPage,
    CampusDetailPage,
    ClinicGuidePage,
  } = lazyRoutes

  const toolPages = (
    <RouteErrorBoundary
      resetKey={page}
      retryKey={routeRetry}
      onRetry={() => setRouteRetry((value) => value + 1)}
    >
      <Suspense fallback={<p className="boot" role="status">{t('正在加载页面…')}</p>}>
        {page === ARCHIVE_PATH ? (
          <EyeHealthArchive key={token} token={token} onLogin={() => open(loginHref(ARCHIVE_PATH))}
            onNavigate={navigate} />
        ) : null}
        {page === GROWTH_PATH ? (
          <GrowthBook onLogin={() => open(loginHref(GROWTH_PATH))} onNavigate={navigate}
            onOpenDoctor={navigate} doctorPath={HOME_PATH} />
        ) : null}
        {page === PLAN_PATH ? (
          <ChildVisionPlan onLogin={() => open(loginHref(PLAN_PATH))} onNavigate={navigate} />
        ) : null}
        {isVisitPath(page) ? (
          <VisitPrep path={page} open={open} navigate={navigate} draftGuard={visitGuard} />
        ) : null}

        {page === CARE_NAV_PATH ? <CareNavPage onNavigate={navigate} /> : null}
        {isCampusDetailPath(page) ? (
          <CampusDetailPage key={page} campusId={campusDetailId(page)} onNavigate={navigate} />
        ) : null}
        {page === CLINIC_GUIDE_PATH ? (
          <ClinicGuidePage onLogin={() => open(loginHref(CLINIC_GUIDE_PATH))} onNavigate={navigate} />
        ) : null}
      </Suspense>
    </RouteErrorBoundary>
  )

  return (
    <DoctorWorkspace page={page} authenticatedUser={verification.user} onNavigate={navigate} onLeaveTool={leaveTool}
      onLogin={() => open(loginHref(page))}>
      {toolPages}
    </DoctorWorkspace>
  )
}
