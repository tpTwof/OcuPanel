// `/login?next=…` 回跳校验的纯函数回归：`node --test` 直接 import 源码，不需要 DOM。
// `routes.js` 零 import 就是为了能这样跑（`api.js` 里的 `import.meta.env` 在 node 下会炸）。
import assert from 'node:assert/strict'
import test from 'node:test'

import {
  DOCTOR_PATH, EDIT_PATH, GROWTH_PATH, HOME_PATH, LIST_PATH, LOGIN_PATH, PAGE_TITLES,
  detailRoute, isVisitPath, loginHref, safeNextPath,
  campusDetailId, campusDetailPath, isCampusDetailPath, CAMPUS_DETAIL_PREFIX,
} from '../src/routes.js'

const SHEET_ID = '0123456789abcdef0123456789abcdef'
const LOCAL_SHEET_PATH = `${LIST_PATH}/local/${SHEET_ID}`
const ACCOUNT_SHEET_PATH = `${LIST_PATH}/account/${SHEET_ID}`

/** 调用方的实际用法：校验失败降级回首页。 */
const target = (raw) => safeNextPath(raw) || HOME_PATH

test('rejects every hostile next sample from the contract (§5.3)', () => {
  for (const raw of [
    '//evil.example/login',            // 协议相对：整站跳到外站
    '/\\evil.example/login',           // 浏览器把 \ 当 /
    '/\t/evil.example',                // 制表符被 URL 解析剥掉后变成 //
    '/\n/evil.example',                // 同上，换行
    '/\r/evil.example',                // 同上，回车
    'https://evil.example',            // 绝对 URL
    'http://evil.example',             // 绝对 URL（http）
    '%2F%2Fevil.example',              // 百分号编码变体：不解码，直接降级
    '/%2F%2Fevil.example',             // 带前导斜杠的编码变体
    '/../../etc/passwd',               // 不在白名单
    '/visit-prep?saved=account',       // 含 query
    '/visit-prep#top',                 // 含 hash
    '/login',                          // 自身不在白名单，避免登录后回到登录页
  ]) {
    assert.equal(safeNextPath(raw), '', raw)
    assert.equal(target(raw), HOME_PATH, raw)
  }
})

test('rejects non-string, empty and over-long input', () => {
  for (const raw of [undefined, null, 0, false, {}, [], '', `/${'a'.repeat(512)}`]) {
    assert.equal(safeNextPath(raw), '')
  }
  // 长度上限按字符数：恰好 512 仍可进入后续判定（但不在白名单，因此仍然为空）。
  assert.equal(safeNextPath(`/${'a'.repeat(511)}`), '')
  // 白名单路径叠加超长垃圾后缀同样被拒。
  assert.equal(safeNextPath(`${GROWTH_PATH}/${'a'.repeat(600)}`), '')
})

test('accepts the static whitelist and normalises trailing slashes', () => {
  for (const path of [HOME_PATH, DOCTOR_PATH, GROWTH_PATH, EDIT_PATH, LIST_PATH]) {
    assert.equal(safeNextPath(path), path)
    // 根路径只有单个 `/`：再加一个斜杠就成了协议相对地址，必须拒绝。
    if (path === HOME_PATH) {
      assert.equal(safeNextPath(`${path}/`), '')
      continue
    }
    assert.equal(safeNextPath(`${path}/`), path, `${path}/`)
    assert.equal(safeNextPath(`${path}//`), path, `${path}//`)
  }
  assert.equal(safeNextPath('/'), HOME_PATH)
})

test('accepts saved-sheet detail paths inside the regex bounds', () => {
  for (const [path, scope] of [[LOCAL_SHEET_PATH, 'local'], [ACCOUNT_SHEET_PATH, 'account']]) {
    assert.equal(safeNextPath(path), path)
    assert.deepEqual(detailRoute(path), { scope, id: SHEET_ID })
    assert.equal(isVisitPath(path), true)
    // 详情页的 `?next=` 也要能一路带回详情页。
    assert.equal(target(loginHref(path).split('next=')[1]), path)
  }
  assert.equal(safeNextPath(`${LOCAL_SHEET_PATH}/`), LOCAL_SHEET_PATH)
})

test('rejects near-miss detail paths (regex boundary)', () => {
  for (const path of [
    `${LIST_PATH}/local/${SHEET_ID.slice(1)}`,        // 31 位
    `${LIST_PATH}/local/${SHEET_ID}0`,                // 33 位
    `${LIST_PATH}/local/${SHEET_ID.toUpperCase()}`,   // 大写十六进制
    `${LIST_PATH}/local/${SHEET_ID.replace('a', 'g')}`, // 非十六进制字符
    `${LIST_PATH}/guest/${SHEET_ID}`,                 // 未知作用域
    `${LIST_PATH}/local/${SHEET_ID}/extra`,           // 多一段
    `${LIST_PATH}/local`,                             // 缺 id
    `${LIST_PATH}/${SHEET_ID}`,                       // 缺作用域
    `/visit-prep/saved/local/${SHEET_ID}/print`,      // 子路径不是详情页
    `/visit-prep-saved/local/${SHEET_ID}`,            // 错误前缀
  ]) {
    assert.equal(safeNextPath(path), '', path)
    assert.equal(detailRoute(path), null, path)
  }
})

test('every PAGE_TITLES key is a valid next target except the login page', () => {
  const keys = Object.keys(PAGE_TITLES)
  assert.ok(keys.includes(LOGIN_PATH), '登录页必须登记进 PAGE_TITLES，否则会被兜底成首页')
  for (const path of keys) {
    if (path === LOGIN_PATH) {
      // 自身不在白名单：登录成功后回到登录页就是死循环。
      assert.equal(safeNextPath(path), '')
      assert.equal(target(path), HOME_PATH)
      continue
    }
    assert.equal(safeNextPath(path), path, `${path} 不在 next 白名单里，从该页登录会静默回首页`)
  }
})

test('safeNextPath never returns a path the shell cannot render', () => {
  const samples = [
    HOME_PATH, DOCTOR_PATH, GROWTH_PATH, EDIT_PATH, LIST_PATH, LOGIN_PATH,
    LOCAL_SHEET_PATH, ACCOUNT_SHEET_PATH, '//evil.example', '/\t/evil.example', 'https://evil.example',
  ]
  for (const raw of samples) {
    const path = safeNextPath(raw)
    if (!path) continue
    const known = Object.hasOwn(PAGE_TITLES, path) || Boolean(detailRoute(path))
    assert.ok(known, `${path} 通过了校验但壳层不认识`)
  }
})

test('campus detail paths round-trip and stay inside the whitelist', () => {
  const id = 'nav-hz-001'
  const path = campusDetailPath(id)
  assert.equal(path, `${CAMPUS_DETAIL_PREFIX}${id}`)
  assert.equal(campusDetailId(path), id)
  assert.equal(isCampusDetailPath(path), true)
  // 详情页是站内可达路径，`next` 也认可它。
  assert.equal(safeNextPath(path), path)
  assert.equal(safeNextPath(`${path}/`), path)
  // 列表页不是详情页。
  assert.equal(isCampusDetailPath('/care-navigation'), false)
  assert.equal(isCampusDetailPath('/care-navigation/campus/'), false)
  // 非法 id：非 `[a-z0-9-]` 或过短/开头是连字符。
  for (const bad of [
    '/care-navigation/campus/',
    '/care-navigation/campus/Nav-Hz-001',     // 大写
    '/care-navigation/campus/nav_hz_001',     // 下划线
    '/care-navigation/campus/-nav-hz-001',    // 开头连字符
    '/care-navigation/campus/nav%20hz',       // 编码
    '/care-navigation/campus/nav-hz-001/extra', // 多一段
  ]) {
    assert.equal(campusDetailId(bad), null, bad)
    assert.equal(isCampusDetailPath(bad), false, bad)
    assert.equal(safeNextPath(bad), '', bad)
  }
})

test('loginHref keeps the readable form and degrades safely', () => {
  assert.equal(loginHref(GROWTH_PATH), `${LOGIN_PATH}?next=${GROWTH_PATH}`)
  assert.equal(loginHref(DOCTOR_PATH), `${LOGIN_PATH}?next=${DOCTOR_PATH}`)
  assert.equal(loginHref(LOCAL_SHEET_PATH), `${LOGIN_PATH}?next=${LOCAL_SHEET_PATH}`)
  // 首页不必带 next。
  assert.equal(loginHref(HOME_PATH), LOGIN_PATH)
  // 不可用来源：退化为不带 next 的登录页，登录后回首页。
  for (const from of [LOGIN_PATH, '//evil.example', 'https://evil.example', '', '/../etc/passwd']) {
    assert.equal(loginHref(from), LOGIN_PATH, String(from))
  }
})

test('loginHref output round-trips through the caller-side parser', () => {
  const parse = (href) => target(new URLSearchParams(href.slice(href.indexOf('?') + 1)).get('next'))
  assert.equal(parse(loginHref(GROWTH_PATH)), GROWTH_PATH)
  assert.equal(parse(loginHref(ACCOUNT_SHEET_PATH)), ACCOUNT_SHEET_PATH)
  assert.equal(parse(`${LOGIN_PATH}?next=${encodeURIComponent('//evil.example')}`), HOME_PATH)
  assert.equal(parse(LOGIN_PATH), HOME_PATH)
})

test('白名单是大小写与斜杠敏感的：近形路径一律降级', () => {
  for (const raw of [
    '/Vision-Growth',        // 大小写不同：Windows 上不区分，站内路径必须区分
    '/AI-DOCTOR',
    '/Login',
    '/login/',               // 去尾斜杠后是 /login 自身，仍然不在白名单
    '//vision-growth',       // 协议相对形式的合法路径同样是外站
    '/visit-prep/saved//local/' + SHEET_ID,
  ]) {
    assert.equal(safeNextPath(raw), '', raw)
    assert.equal(target(raw), HOME_PATH, raw)
  }
  // 白名单内的路径带尾斜杠是「同一条路径」，按 §5.2 去尾斜杠后接受，不算近形。
  assert.equal(safeNextPath(`${LIST_PATH}/`), LIST_PATH)
})

test('loginHref 对带尾斜杠的来源仍产出可回跳的地址', () => {
  // 壳层 getPage() 会去掉尾斜杠，登录入口拿到的来源理论上已归一；
  // 这里保证「万一没归一」也不会产出 next=/visit-prep/ 这种会被拒绝的地址。
  assert.equal(loginHref(`${GROWTH_PATH}/`), `${LOGIN_PATH}?next=${GROWTH_PATH}`)
  assert.equal(loginHref(`${EDIT_PATH}//`), `${LOGIN_PATH}?next=${EDIT_PATH}`)
  assert.equal(loginHref(`${LOCAL_SHEET_PATH}/`), `${LOGIN_PATH}?next=${LOCAL_SHEET_PATH}`)
})

test('isVisitPath covers exactly the visit-prep module', () => {
  assert.equal(isVisitPath(EDIT_PATH), true)
  assert.equal(isVisitPath(LIST_PATH), true)
  assert.equal(isVisitPath(HOME_PATH), false)
  assert.equal(isVisitPath(DOCTOR_PATH), false)
  assert.equal(isVisitPath(GROWTH_PATH), false)
  assert.equal(isVisitPath(LOGIN_PATH), false)
})
