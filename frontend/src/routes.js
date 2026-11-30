// 全站路径常量、页面标题与 `next` 回跳校验。
//
// 这个文件**刻意不 import 任何东西**：`frontend/tests/*.test.js` 用 `node --test`
// 直接 import 源码，一旦这里依赖 `api.js`（里面的 `import.meta.env`）测试就跑不起来。
// 因此所有路径白名单都收敛在这里，`visitPrep/content.js` 与 `ProjectShell` 都从这里取，
// 保证「只有一处定义」。

/** AI 医生，也是全站唯一的界面入口（`/`）。 */
export const HOME_PATH = '/'
/** AI 医生的旧地址。只为兼容旧链接与 `next` 回跳保留，打开时由壳层归一到 `/`。 */
export const DOCTOR_PATH = '/ai-doctor'
/** 儿童视力成长册。 */
export const GROWTH_PATH = '/vision-growth'
export const ARCHIVE_PATH = '/eye-health-archive'
/** 儿童视力规划。 */
export const PLAN_PATH = '/vision-plan'
/** 就医导航（公开查询）。 */
export const CARE_NAV_PATH = '/care-navigation'
/** 院区详情：`/care-navigation/campus/{campus_id}`。 */
export const CAMPUS_DETAIL_PREFIX = '/care-navigation/campus/'
/** 门诊宣教与复查服务（机构端 + 患者扫码端）。 */
export const CLINIC_GUIDE_PATH = '/clinic-guide'
/** 文件与附件（集成进患者问询）。 */
export const FILES_PATH = '/files'
/** 就诊准备单编辑页。 */
export const EDIT_PATH = '/visit-prep'
/** 我的准备单列表页。 */
export const LIST_PATH = '/visit-prep/saved'
/** 全站唯一的登录页（前端路由，不是后端接口）。 */
export const LOGIN_PATH = '/login'

/**
 * 路径 → `document.title`。`getPage()` 用这张表判定「这是不是一个已知页面」，
 * 所以每个可直达路径都必须登记；`/login` 漏登记会被兜底成 AI 医生。
 */
export const PAGE_TITLES = {
  [HOME_PATH]: 'AI 医生 | OcuPanel',
  [DOCTOR_PATH]: 'AI 医生 | OcuPanel',
  [GROWTH_PATH]: '儿童视力成长册 | OcuPanel',
  [ARCHIVE_PATH]: '眼健康档案 | OcuPanel',
  [PLAN_PATH]: '儿童视力规划 | OcuPanel',
  [CARE_NAV_PATH]: '就医导航 | OcuPanel',
  [CLINIC_GUIDE_PATH]: '门诊宣教与复查服务 | OcuPanel',
  [FILES_PATH]: '文件与附件 | OcuPanel',
  [EDIT_PATH]: '就诊准备单 | OcuPanel',
  [LIST_PATH]: '我的准备单 | OcuPanel',
  [LOGIN_PATH]: '登录 | OcuPanel',
}

/** 已保存准备单详情：`/visit-prep/saved/{local|account}/{32 位小写十六进制}`。 */
const DETAIL_PATTERN = /^\/visit-prep\/saved\/(local|account)\/([a-f0-9]{32})$/

/** 院区详情：`/care-navigation/campus/{campus_id}`，`campus_id` 形如 `nav-hz-001`。 */
const CAMPUS_DETAIL_PATTERN = /^\/care-navigation\/campus\/([a-z0-9][a-z0-9-]{0,63})$/

/**
 * 解析院区详情路径，返回 `campus_id`；不匹配返回 null。
 * @param {string} path 形如 `/care-navigation/campus/nav-hz-001`
 * @returns {string|null}
 */
export function campusDetailId(path) {
  const match = CAMPUS_DETAIL_PATTERN.exec(typeof path === 'string' ? path : '')
  return match ? match[1] : null
}

/**
 * 构造院区详情页路径。
 * @param {string} campusId
 * @returns {string}
 */
export function campusDetailPath(campusId) {
  return `${CAMPUS_DETAIL_PREFIX}${campusId}`
}

/**
 * `next` 允许的静态字面路径。与 `PAGE_TITLES` 同源，
 * 但排除 `/login`：登录成功后再回到登录页是死循环。
 */
const STATIC_PATHS = new Set(Object.keys(PAGE_TITLES).filter((path) => path !== LOGIN_PATH))

/** `next` 长度上限，防止日志与 URL 膨胀。 */
const NEXT_MAX_LENGTH = 512

/**
 * 解析已保存准备单的详情路径。
 * @param {string} path 形如 `/visit-prep/saved/local/<32 位小写十六进制>` 的路径
 * @returns {{scope: 'local'|'account', id: string}|null} 不匹配时返回 null
 */
export function detailRoute(path) {
  const match = DETAIL_PATTERN.exec(typeof path === 'string' ? path : '')
  return match ? { scope: match[1], id: match[2] } : null
}

/**
 * 判断某个路径是否属于就诊准备单模块（编辑页、列表页或详情页）。
 * @param {string} path 站点路径
 * @returns {boolean} 是准备单路径返回 true
 */
export function isVisitPath(path) {
  return path === EDIT_PATH || path === LIST_PATH || Boolean(detailRoute(path))
}

/**
 * 判断某个路径是否是院区详情页。
 * @param {string} path 站点路径
 * @returns {boolean}
 */
export function isCampusDetailPath(path) {
  return Boolean(campusDetailId(path))
}

/**
 * 校验 `next` 参数。校验失败返回空串，调用方自行降级到 AI 医生
 * （`safeNextPath(raw) || HOME_PATH`）。不报错、不提示、不写 history。
 * @param {unknown} raw 来自 `?next=` 的原始值
 * @returns {string} 合法的站内路径，或空串
 */
export function safeNextPath(raw) {
  if (typeof raw !== 'string' || raw === '') return ''
  if (raw.length > NEXT_MAX_LENGTH) return ''
  // 相对路径与绝对 URL（`https://…`）一律拒绝：只接受以单个 `/` 开头的站内路径。
  if (!raw.startsWith('/')) return ''
  // 协议相对地址：`//evil.example/login` 会被浏览器当成另一个站点。
  if (raw.startsWith('//')) return ''
  // 反斜杠会被 URL 解析规范化为 `/`，`/\evil.example` 等价于 `//evil.example`。
  if (raw.includes('\\')) return ''
  // 兜底拦掉自带协议的写法。
  if (raw.includes('://')) return ''
  // 白名单页面都不靠 query / hash 表达状态；`%2F%2Fevil.example` 也在这一条之前被首字符拦下。
  if (raw.includes('?') || raw.includes('#')) return ''
  // 控制字符与空白：URL 解析会剥掉 `\t` `\n` `\r`，`"/\t/evil.example"` 会变成 `//evil.example`。
  for (const char of raw) {
    const code = char.codePointAt(0)
    if (code < 0x21 || code === 0x7f) return ''
  }
  // 去尾斜杠，与 `ProjectShell.getPage()` 的口径一致。
  const path = raw.length > 1 ? raw.replace(/\/+$/, '') : raw
  if (STATIC_PATHS.has(path)) return path
  if (DETAIL_PATTERN.test(path)) return path
  if (CAMPUS_DETAIL_PATTERN.test(path)) return path
  return ''
}

/**
 * 生成登录页地址。`from` 不在白名单时退化为不带 `next` 的 `/login`。
 *
 * 白名单路径只含 `[a-z0-9/]`，不会出现需要转义的 `&`、`#`、`?`，
 * 所以直接把路径拼进 query，保持 `/login?next=/vision-growth` 这种可读、可分享的形态。
 * @param {string} from 当前页路径
 * @returns {string} 登录页地址
 */
export function loginHref(from) {
  const target = safeNextPath(from)
  return target && target !== HOME_PATH ? `${LOGIN_PATH}?next=${target}` : LOGIN_PATH
}
