// 统一封装后端接口：带 token、带匿名会话 key、错误可读化。
//
// 患者端只有两个凭据来源：
//   - 登录 token（存 localStorage，用于历史与导出）；
//   - 匿名会话 key（存 localStorage，用于急症入口创建的记录）。
// 两者都不存在时仍然可以问询：急症指引与首次问诊不需要账号。

const envBase = import.meta.env.VITE_API_BASE_URL
export const API_BASE_URL =
  envBase === undefined || envBase === '' ? '' : envBase.replace(/\/$/, '')

const TOKEN_KEY = 'ocupanel.token'
const GUEST_KEY = 'ocupanel.guestKey'
const GUEST_SESSION_KEY = 'ocupanel.guestSession'
const inMemory = new Map()

export class AuthError extends Error {}

function readLocal(key) {
  try {
    return localStorage.getItem(key) || ''
  } catch {
    return inMemory.get(key) || ''
  }
}

function writeLocal(key, value) {
  if (value) inMemory.set(key, value)
  else inMemory.delete(key)
  try {
    if (value) localStorage.setItem(key, value)
    else localStorage.removeItem(key)
  } catch {
    /* 隐私模式下不可写：不影响本次会话，只是刷新后丢失 */
  }
}

export const getToken = () => readLocal(TOKEN_KEY)
const tokenListeners = new Set()
export const setToken = (token) => {
  if (token === getToken()) return
  writeLocal(TOKEN_KEY, token)
  tokenListeners.forEach((listener) => listener())
}
export function subscribeToToken(listener) {
  const onStorage = (event) => {
    if (event.key === TOKEN_KEY || event.key === null) listener()
  }
  tokenListeners.add(listener)
  window.addEventListener('storage', onStorage)
  return () => {
    tokenListeners.delete(listener)
    window.removeEventListener('storage', onStorage)
  }
}
export const getGuestKey = () => readLocal(GUEST_KEY)
export const saveGuestKey = (key) => writeLocal(GUEST_KEY, key)
export const getGuestSession = () => readLocal(GUEST_SESSION_KEY)
export const saveGuestSession = (id) => writeLocal(GUEST_SESSION_KEY, id)

export function newMessageId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
}

/** 生成本机匿名 key。它不是账号，只用来认领这台设备创建的问询记录。 */
export function ensureGuestKey() {
  const existing = getGuestKey()
  if (existing) return existing
  const key = newMessageId()
  saveGuestKey(key)
  return key
}

function headers(extra = {}, token) {
  const next = { ...extra }
  if (token) {
    next.Authorization = `Bearer ${token}`
  } else {
    const guest = getGuestKey()
    if (guest) next['X-Patient-Key'] = guest
  }
  return next
}

async function callApi({ url, init = {}, read = (res) => res.json(), authenticated = true, asGuest = false }) {
  let res
  const token = asGuest ? '' : getToken()
  try {
    res = await fetch(url, { ...init, headers: authenticated ? headers(init.headers, token) : init.headers })
  } catch (err) {
    // 断网与服务端 5xx 要分开描述：前者可以重试，后者要看后端日志
    throw new Error(
      '无法连接服务。请检查网络；如果服务刚重启，稍等几秒再试。'
    )
  }

  if (!res.ok) {
    const text = await res.text().catch(() => '')
    let message = text
    try {
      const body = JSON.parse(text)
      if (body?.detail) {
        message = Array.isArray(body.detail)
          ? body.detail.map((item) => item.msg).filter(Boolean).join('。')
          : String(body.detail)
      }
    } catch {
      /* 非 JSON，保持原文 */
    }
    if (res.status === 401) {
      if (authenticated && getToken() === token) setToken('')
      throw new AuthError(message || '登录已过期，请重新登录')
    }
    const error = new Error(message || `请求失败（${res.status}）`)
    error.status = res.status
    throw error
  }
  return read(res)
}

const json = (res) => res.json()
const text = (res) => res.text()
const STREAM_TYPE = 'application/x-ndjson'

async function readStream(response, onProgress) {
  if (!response.body || !response.headers.get('Content-Type')?.includes(STREAM_TYPE)) {
    throw new Error('服务暂时无法返回流式回复，请重试。')
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  try {
    while (true) {
      const chunk = await reader.read()
      if (chunk.done) break
      buffer += chunk.value
      const lines = buffer.split('\n')
      buffer = lines.pop()
      for (const line of lines) {
        if (!line) continue
        const event = JSON.parse(line)
        if (event.type === 'done') return event.data
        if (event.type === 'error') {
          const error = new Error(event.detail)
          error.status = event.status
          throw error
        }
        if (event.type === 'start' || !onProgress) continue
        onProgress(event)
      }
    }
    throw new Error('回复传输中断，请重试。')
  } finally {
    void reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}

// ---------------------------------------------------------------------------
// 账号
// ---------------------------------------------------------------------------
export const register = (username, password, displayName) =>
  callApi({
    url: `${API_BASE_URL}/api/account/register`,
    authenticated: false,
    init: {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password, display_name: displayName }),
    },
  })

export const login = (username, password) =>
  callApi({
    url: `${API_BASE_URL}/api/account/login`,
    authenticated: false,
    init: {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    },
  })

export const logout = () =>
  callApi({ url: `${API_BASE_URL}/api/account/logout`, init: { method: 'POST' } })

export const fetchMe = () => callApi({ url: `${API_BASE_URL}/api/account/me`, init: { cache: 'no-store' } })

export const updateProfile = (profile) => callApi({
  url: `${API_BASE_URL}/api/account/me`,
  init: {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(profile),
  },
})

export const changePassword = (currentPassword, newPassword) => callApi({
  url: `${API_BASE_URL}/api/account/password`,
  init: {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  },
})

const visitSheetsUrl = `${API_BASE_URL}/api/visit-prep/sheets`
const visitSheetUrl = (id) => `${visitSheetsUrl}/${encodeURIComponent(id)}`
const visitSheetRequest = (url, init = {}, read) =>
  callApi({ url, init: { ...init, cache: 'no-store', signal: AbortSignal.timeout?.(15000) }, read })

export const listVisitSheets = (cursor) =>
  visitSheetRequest(cursor ? `${visitSheetsUrl}?cursor=${encodeURIComponent(cursor)}` : visitSheetsUrl)
export const fetchVisitSheet = (id) => visitSheetRequest(visitSheetUrl(id))
export const createVisitSheet = (key, payload) => visitSheetRequest(visitSheetsUrl, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
  body: JSON.stringify(payload),
})
export const updateVisitSheet = (id, expected_revision, content) => visitSheetRequest(visitSheetUrl(id), {
  method: 'PUT', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ expected_revision, content }),
})
export const deleteVisitSheet = (id, revision) =>
  visitSheetRequest(`${visitSheetUrl(id)}?expected_revision=${revision}`, { method: 'DELETE' }, () => undefined)

// ---------------------------------------------------------------------------
// 患者问询
// ---------------------------------------------------------------------------
export const fetchSafetyGuide = () => callApi({ url: `${API_BASE_URL}/api/patient/safety` })

export const fetchRules = () => callApi({ url: `${API_BASE_URL}/api/patient/rules` })

export const startIntake = ({ text = '', answers = {}, flags = [], material_text = '' }) =>
  callApi({
    url: `${API_BASE_URL}/api/patient/intake`,
    init: {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, answers, flags, material_text, guest_key: getGuestKey() || null }),
    },
  })

const sessionUrl = (id, suffix = '') =>
  `${API_BASE_URL}/api/patient/sessions/${encodeURIComponent(id)}${suffix}`

export const fetchSession = (id) => callApi({ url: sessionUrl(id) })

export const createSession = (title = '新的眼部问询') => callApi({
  url: `${API_BASE_URL}/api/patient/sessions`,
  init: {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title, guest_key: ensureGuestKey() }),
  },
})

export function uploadChatFiles(id, files, asGuest) {
  const body = new FormData()
  for (const file of files) body.append('files', file)
  return callApi({ url: sessionUrl(id, '/attachments'), asGuest, init: { method: 'POST', body } })
}

export const sendMessage = (id, payload, onProgress, { asGuest = false } = {}) => callApi({
  url: sessionUrl(id, '/messages'),
  asGuest,
  init: {
    method: 'POST', headers: { 'Content-Type': 'application/json', Accept: STREAM_TYPE },
    body: JSON.stringify(payload),
  },
  read: (response) => readStream(response, onProgress),
})

export const fetchMessages = (id) => callApi({ url: sessionUrl(id, '/messages') })

export const sendAnswers = (id, { text = '', answers = {} }) =>
  callApi({
    url: sessionUrl(id, '/answers'),
    init: {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, answers }),
    },
  })

export const reassessSession = (id, { text = '', answers = {} }) =>
  callApi({
    url: sessionUrl(id, '/reassess'),
    init: {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, answers }),
    },
  })

export const sendMaterial = (id, payload) =>
  callApi({
    url: sessionUrl(id, '/materials'),
    init: {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  })

export const saveReminder = (id, payload, { asGuest = false } = {}) =>
  callApi({
    url: sessionUrl(id, '/reminders'),
    asGuest,
    init: {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  })

export const saveSummary = (id, adviceMessageId, onProgress, { asGuest = false } = {}) => callApi({
  url: sessionUrl(id, adviceMessageId
    ? `/summary?${new URLSearchParams({ advice_message_id: adviceMessageId })}`
    : '/summary'),
  asGuest,
  init: { method: 'POST', headers: { Accept: STREAM_TYPE } },
  read: (response) => readStream(response, onProgress),
})

export const fetchPersonalRecords = ({ asGuest = false } = {}) => callApi({
  url: `${API_BASE_URL}/api/patient/personal`,
  asGuest,
  init: { cache: 'no-store' },
})

export const deleteSession = (id, { asGuest = false } = {}) =>
  callApi({ url: sessionUrl(id), asGuest, init: { method: 'DELETE' } })

export const renameSession = (id, title) => callApi({
  url: sessionUrl(id),
  init: {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title }),
  },
})

/** 问询列表：archived=true 返回已归档会话，默认在架列表已按置顶排序。 */
export const listSessions = ({ archived = false } = {}) => callApi({
  url: `${API_BASE_URL}/api/patient/sessions${archived ? '?archived=true' : ''}`,
  init: { cache: 'no-store' },
})

export const pinSession = (id, pinned) => callApi({
  url: sessionUrl(id, '/pin'),
  init: {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pinned }),
  },
})

export const archiveSession = (id, archived) => callApi({
  url: sessionUrl(id, '/archive'),
  init: {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ archived }),
  },
})

/** 导出 JSON 文本，由页面触发生成下载。 */
export const exportAll = () => callApi({ url: `${API_BASE_URL}/api/patient/export`, read: text })

const eyeRecords = (path, method = 'GET', payload) => callApi({
  url: `${API_BASE_URL}/api/eye-records${path}`,
  init: {
    method,
    cache: 'no-store',
    ...(payload === undefined ? {} : {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  },
  read: method === 'DELETE' ? () => undefined : json,
})

const childPath = (id) => `/children/${encodeURIComponent(id)}`
export const fetchEyeRecordsAvailability = () => eyeRecords('/availability')
export const fetchEyeChildren = () => eyeRecords('/children')
export const createEyeChild = (form) => eyeRecords('/children', 'POST', form)
export const fetchEyeChild = (id) => eyeRecords(childPath(id))
export const deleteEyeChild = (id) => eyeRecords(childPath(id), 'DELETE')
export const createEyeExam = (id, form) => eyeRecords(`${childPath(id)}/exams`, 'POST', form)
export const updateEyeExam = (id, examId, patch) =>
  eyeRecords(`${childPath(id)}/exams/${encodeURIComponent(examId)}`, 'PATCH', patch)
export const deleteEyeExam = (id, examId) =>
  eyeRecords(`${childPath(id)}/exams/${encodeURIComponent(examId)}`, 'DELETE')
// 复诊资料统一走 `POST /summary`（摘要页）；`POST /print` 端点保留在后端，前端不再调用。
/** 多孩子总览：只返回计数与最近一次检查，口径由后端现算。 */
export const fetchEyeOverview = () => eyeRecords('/children/overview')
/** 复诊摘要：只读路径，请求体里的 question 不落库。 */
export const createEyeSummary = (id, payload) => eyeRecords(`${childPath(id)}/summary`, 'POST', payload)

// ---------------------------------------------------------------------------
// 儿童视力规划
//
// 这一组端点全部走 `CurrentUser`：没有 Bearer 或带匿名密钥一律 401，因此这里
// 不提供匿名分支，收到 401 由 `callApi` 抛 `AuthError`（页面据此提示登录并保留草稿）。
// 业务错误只有中文 `detail`，没有机器可读 code，页面按状态码与文案分支。
// ---------------------------------------------------------------------------
/** 收集开关关闭：创建、调整、激活、重新规划返回 503；读取、删除、打印仍可用。 */
export class PlanClosedError extends Error {}

const childVisionCall = async (path, { method = 'GET', payload, read = json } = {}) => {
  try {
    return await callApi({
      url: `${API_BASE_URL}/api/child-vision${path}`,
      init: {
        method,
        cache: 'no-store',
        ...(payload === undefined ? {} : {
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        }),
      },
      read,
    })
  } catch (error) {
    // 503 与断网、404 要分开：只有「开关关闭」值得让家长知道「已有关卡仍可用」。
    if (error?.status === 503) throw new PlanClosedError(error.message)
    throw error
  }
}

const planPath = (planId) => `/plans/${encodeURIComponent(planId)}`
const planMilestonePath = (planId, milestoneId, action) =>
  `${planPath(planId)}/milestones/${encodeURIComponent(milestoneId)}/${action}`

export const fetchChildVisionAvailability = () => childVisionCall('/availability')
export const fetchChildVisionRules = () => childVisionCall('/rules')
export const fetchChildVisionPlans = (childId, status) => childVisionCall(
  `/children/${encodeURIComponent(childId)}/plans${status ? `?status=${encodeURIComponent(status)}` : ''}`,
)
export const createChildVisionPlan = (childId, payload) =>
  childVisionCall(`/children/${encodeURIComponent(childId)}/plans`, { method: 'POST', payload })
export const fetchChildVisionPlan = (planId) => childVisionCall(planPath(planId))
export const patchChildVisionPlan = (planId, payload) =>
  childVisionCall(planPath(planId), { method: 'PATCH', payload })
export const deleteChildVisionPlan = (planId) =>
  childVisionCall(planPath(planId), { method: 'DELETE', read: () => undefined })
export const completeChildVisionMilestone = (planId, milestoneId, payload) =>
  childVisionCall(planMilestonePath(planId, milestoneId, 'complete'), { method: 'POST', payload })
export const skipChildVisionMilestone = (planId, milestoneId, payload) =>
  childVisionCall(planMilestonePath(planId, milestoneId, 'skip'), { method: 'POST', payload })
export const replanChildVisionPlan = (planId, payload) =>
  childVisionCall(`${planPath(planId)}/replan`, { method: 'POST', payload })
/** 打印用数据：不含账号与联系方式，浏览器负责分页与另存 PDF。 */
export const printChildVisionPlan = (planId, payload = {}) =>
  childVisionCall(`${planPath(planId)}/print`, { method: 'POST', payload })
export const fetchChildVisionReminders = (windowDays = 30) =>
  childVisionCall(`/reminders?window_days=${windowDays}`)

const archiveMemberPath = (id) => `/archive/members/${encodeURIComponent(id)}`
const archiveRecordPath = (id, recordId) => `${archiveMemberPath(id)}/records/${encodeURIComponent(recordId)}`
export const fetchArchiveAvailability = () => eyeRecords('/archive/availability')
export const fetchArchiveMembers = () => eyeRecords('/archive/members')
export const enableSelfArchive = (form) => eyeRecords(archiveMemberPath('self'), 'PUT', form)
export function archiveTransport(memberId) {
  const path = archiveMemberPath(memberId)
  return {
    timeline: (status, cursor) => {
      const query = new URLSearchParams({ date_status: status })
      if (cursor) query.set('cursor', cursor)
      return eyeRecords(`${path}/records?${query}`)
    },
    detail: (id) => eyeRecords(archiveRecordPath(memberId, id)),
    save: (id, form) => id
      ? eyeRecords(archiveRecordPath(memberId, id), 'PATCH', form)
      : eyeRecords(`${path}/records`, 'POST', form),
    remove: (id) => eyeRecords(archiveRecordPath(memberId, id), 'DELETE'),
    compare: (ids) => eyeRecords(`${path}/compare`, 'POST', { record_ids: ids }),
    print: (ids) => eyeRecords(`${path}/print`, 'POST', { record_ids: ids }),
  }
}

// ---------------------------------------------------------------------------
// 拓展业务（追加段）：就医导航 / 门诊宣教与复查服务 / 文件与附件
//
// 这一段只新增，不改动上面的任何函数。三个业务各有自己的凭据口径：
//   - 就医导航、扫码端：完全公开，**不携带**任何凭据；
//   - 机构端：沿用 callApi 的 Bearer（缺凭据由 callApi 抛 AuthError，页面提示登录）；
//   - 文件附件：Bearer 与 X-Patient-Key **只能二选一**，同时出现后端返回 422，
//     因此不能复用 headers()，这里单独实现。
// ---------------------------------------------------------------------------

async function readErrorDetail(res) {
  const raw = await res.text().catch(() => '')
  try {
    const body = JSON.parse(raw)
    if (body?.detail) {
      return Array.isArray(body.detail)
        ? body.detail.map((item) => item.msg).filter(Boolean).join('。')
        : String(body.detail)
    }
  } catch {
    /* 非 JSON 响应，保持原文 */
  }
  return raw
}

/** 公开读取：不带令牌也不带匿名密钥，失效令牌不会影响结果。 */
async function publicCall(path, init = {}) {
  let res
  try {
    res = await fetch(`${API_BASE_URL}${path}`, {
      ...init, cache: 'no-store', headers: { ...(init.headers || {}) },
    })
  } catch {
    throw new Error('无法连接服务。请检查网络后重试。')
  }
  if (!res.ok) {
    const detail = await readErrorDetail(res)
    const error = new Error(detail || `请求失败（${res.status}）`)
    error.status = res.status
    throw error
  }
  return res.json()
}

// 就医导航：四个端点全部匿名。
export const fetchCareNavCities = () => publicCall('/api/care-nav/cities')
export function searchCareNavCampuses({ city, q = '', limit = 20, offset = 0 } = {}) {
  const query = new URLSearchParams({ city, limit: String(limit), offset: String(offset) })
  if (q) query.set('q', q)
  return publicCall(`/api/care-nav/campuses?${query}`)
}
export const fetchCareNavCampus = (campusId) =>
  publicCall(`/api/care-nav/campuses/${encodeURIComponent(campusId)}`)
export const submitCareNavCorrection = ({ campusId, fieldKey, suggestedText, sourceUrl = null }) =>
  publicCall('/api/care-nav/corrections', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      campus_id: campusId, field_key: fieldKey,
      suggested_text: suggestedText, source_url: sourceUrl || null,
    }),
  })

// 门诊宣教：机构侧 Bearer 走 callApi；扫码侧公开读取走 publicCall。
const clinicGuideUrl = (path) => `${API_BASE_URL}/api/clinic-guide${path}`
const clinicGuideWrite = (path, method, payload) => callApi({
  url: clinicGuideUrl(path),
  init: {
    method, headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  },
})
export const createClinicGuide = (storeId, form) =>
  clinicGuideWrite(`/stores/${encodeURIComponent(storeId)}/guides`, 'POST', form)
export const patchClinicGuide = (guideId, form) =>
  clinicGuideWrite(`/guides/${encodeURIComponent(guideId)}`, 'PATCH', form)
export const publishClinicGuide = (guideId, form) =>
  clinicGuideWrite(`/guides/${encodeURIComponent(guideId)}/publish`, 'POST', form)
export const withdrawClinicGuide = (guideId, form) =>
  clinicGuideWrite(`/guides/${encodeURIComponent(guideId)}/withdraw`, 'POST', form)
export function fetchClinicGuideVersions(guideId, { limit = 20, offset = 0 } = {}) {
  const query = new URLSearchParams({ limit: String(limit), offset: String(offset) })
  return callApi({ url: clinicGuideUrl(`/guides/${encodeURIComponent(guideId)}/versions?${query}`) })
}
export const fetchPublicClinicGuide = (guideCode) =>
  publicCall(clinicGuideUrl(`/public/${encodeURIComponent(guideCode)}`))
export const fetchStoreStats = (storeId) =>
  callApi({ url: clinicGuideUrl(`/stores/${encodeURIComponent(storeId)}/stats`) })

// 文件附件：一次请求只发送一种凭据；Bearer 失效时清令牌并按匿名口径重试。
function filesHeaders() {
  const token = getToken()
  return token
    ? { Authorization: `Bearer ${token}` }
    : { 'X-Patient-Key': ensureGuestKey() }
}

async function filesCall(path, init = {}, retryAnonymous = true) {
  const hadToken = Boolean(getToken())
  let res
  try {
    res = await fetch(`${API_BASE_URL}/api/files${path}`, {
      ...init, cache: 'no-store',
      headers: { ...filesHeaders(), ...(init.headers || {}) },
    })
  } catch {
    throw new Error('无法连接服务。请检查网络后重试。')
  }
  if (!res.ok) {
    const detail = await readErrorDetail(res)
    if (res.status === 401 && hadToken && retryAnonymous) {
      setToken('')
      return filesCall(path, init, false)
    }
    const error = new Error(detail || `请求失败（${res.status}）`)
    error.status = res.status
    throw error
  }
  return res.status === 204 ? undefined : res.json()
}

export const fetchAttachment = (attachmentId) =>
  filesCall(`/attachments/${encodeURIComponent(attachmentId)}`)
export const retryAttachment = (attachmentId, mode = 'reextract') =>
  filesCall(`/attachments/${encodeURIComponent(attachmentId)}/retry`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode }),
  })
export const confirmAttachment = (attachmentId, lines, clientToken = null) =>
  filesCall(`/attachments/${encodeURIComponent(attachmentId)}/confirm`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      lines, ...(clientToken ? { client_token: clientToken } : {}),
    }),
  })
export const deleteAttachment = (attachmentId) =>
  filesCall(`/attachments/${encodeURIComponent(attachmentId)}`, { method: 'DELETE' })

/** 上传进度走 XHR（fetch 没有上传进度事件）；凭据口径与 filesCall 一致。 */
export function uploadAttachment(sessionId, file, onProgress) {
  const send = (retryAnonymous) => new Promise((resolve, reject) => {
    const hadToken = Boolean(getToken())
    const form = new FormData()
    form.append('session_id', sessionId)
    form.append('file', file)
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `${API_BASE_URL}/api/files/attachments`)
    // 不设 Content-Type：浏览器会为 multipart 自动补 boundary。
    Object.entries(filesHeaders()).forEach(([key, value]) => xhr.setRequestHeader(key, value))
    xhr.upload?.addEventListener('progress', (event) => {
      if (event.lengthComputable && onProgress) {
        onProgress(Math.round((event.loaded / event.total) * 100))
      }
    })
    xhr.addEventListener('load', () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText))
        } catch {
          reject(new Error('服务返回异常，请重试。'))
        }
        return
      }
      if (xhr.status === 401 && hadToken && retryAnonymous) {
        setToken('')
        send(false).then(resolve, reject)
        return
      }
      let detail = ''
      try {
        const body = JSON.parse(xhr.responseText)
        detail = Array.isArray(body?.detail)
          ? body.detail.map((item) => item.msg).filter(Boolean).join('。')
          : String(body?.detail || '')
      } catch {
        /* 非 JSON，保持空文案 */
      }
      const error = new Error(detail || `请求失败（${xhr.status}）`)
      error.status = xhr.status
      reject(error)
    })
    xhr.addEventListener('error', () => reject(new Error('无法连接服务。请检查网络后重试。')))
    xhr.send(form)
  })
  return send(true)
}
