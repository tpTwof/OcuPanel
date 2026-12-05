/**
 * 生产构建跨平台浏览器冒烟测试（Node 22 原生 WebSocket + Headless Chrome/Chromium CDP）。
 *
 * 用法：
 *   npm --prefix frontend run smoke
 *   node frontend/scripts/browser-smoke.mjs [--browser <path>] [--dist <dir>] [--timeout <ms>]
 *
 * 特性：
 * - 零新增 npm 依赖，不改动 tools/shot.py。
 * - 仅绑定 127.0.0.1 随机端口，禁用代理，保持正常浏览器沙箱，使用独立临时 profile。
 * - 覆盖受保护深链、合成登录表单回跳、旧 /ai-doctor 归一、390x844 首屏输入与焦点、
 *   工具页前进后退与草稿保留、以及真实异步 chunk 首次 503 → 重试 → 200 与业务页渲染。
 * - 逐次向浏览器流释放聊天进展和正文，在每个阶段检查页面后再继续。
 */

import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const DEFAULT_DIST = path.resolve(__dirname, '..', 'dist')
const DEFAULT_TIMEOUT_MS = 30_000
const DEFAULT_SHUTDOWN_MS = 5_000
const CHAT_SESSION = { session_id: 'smoke-chat', title: '浏览器冒烟问询' }
const ARCHIVED_SESSION = { session_id: 'smoke-archived', title: '冒烟归档记录', archived_at: '2026-01-02T00:00:00Z' }
const CHAT_PROGRESS = '正在检索眼健康科普资料。\n'
const CHAT_DELTAS = ['这是分段回复。', '正文可以继续更新。']

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
}

function isExistingFile(filePath) {
  try {
    return Boolean(filePath) && fs.statSync(filePath).isFile()
  } catch {
    return false
  }
}

export function findBrowser(overridePath = '', platform = process.platform, env = process.env) {
  const explicit = overridePath || env.CHROME_PATH || ''
  if (explicit) {
    if (isExistingFile(explicit)) return explicit
    throw new Error(`指定的浏览器路径不是有效文件：${explicit}`)
  }

  const candidates = platform === 'win32'
    ? [
        path.join(env.PROGRAMFILES || 'C:\\Program Files', 'Google', 'Chrome', 'Application', 'chrome.exe'),
        path.join(env['PROGRAMFILES(X86)'] || 'C:\\Program Files (x86)', 'Google', 'Chrome', 'Application', 'chrome.exe'),
        path.join(env.LOCALAPPDATA || '', 'Google', 'Chrome', 'Application', 'chrome.exe'),
        path.join(env.PROGRAMFILES || 'C:\\Program Files', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
        path.join(env['PROGRAMFILES(X86)'] || 'C:\\Program Files (x86)', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
      ]
    : [
        '/usr/bin/google-chrome',
        '/usr/bin/google-chrome-stable',
        '/usr/bin/chromium',
        '/usr/bin/chromium-browser',
        '/snap/bin/chromium',
      ]

  for (const candidate of candidates) {
    if (isExistingFile(candidate)) return candidate
  }

  if (platform !== 'win32') {
    for (const cmd of ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser']) {
      const res = spawnSync('which', [cmd], { encoding: 'utf8' })
      if (res.status === 0 && isExistingFile(res.stdout.trim())) return res.stdout.trim()
    }
  }

  throw new Error('未找到可用的 Chrome 或 Chromium，请通过 --browser 或 CHROME_PATH 指定路径。')
}

export function createSmokeServer(distDir, { failFirstChunkPattern = /^\/assets\/EyeHealthArchive-.*\.js$/ } = {}) {
  if (!fs.existsSync(path.join(distDir, 'index.html'))) {
    throw new Error(`未找到生产构建产物：${path.join(distDir, 'index.html')}，请先运行 npm --prefix frontend run build。`)
  }

  const state = {
    loginRequests: 0,
    chunkAttempts: [],
    allowChunk: false,
  }

  const server = http.createServer((req, res) => {
    const url = new URL(req.url || '/', 'http://127.0.0.1')
    const pathname = url.pathname

    if (pathname.startsWith('/api/')) {
      const chunks = []
      req.on('data', (chunk) => chunks.push(chunk))
      req.on('end', () => {
        res.setHeader('Content-Type', 'application/json; charset=utf-8')
        res.setHeader('Cache-Control', 'no-store')
        if (pathname === '/api/account/login' && req.method === 'POST') {
          let body = {}
          try { body = JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}') } catch {}
          if (body.username !== 'smoke-user' || body.password !== 'secret123') {
            res.writeHead(401)
            res.end(JSON.stringify({ detail: '用户名或密码错误' }))
            return
          }
          state.loginRequests += 1
          res.writeHead(200)
          res.end(JSON.stringify({
            token: 'smoke-token-1',
            user: { id: 'smoke-u1', username: 'smoke-user', display_name: '冒烟用户' },
          }))
          return
        }
        if (pathname === '/api/account/me' && req.method === 'GET') {
          const auth = req.headers.authorization || ''
          if (auth === 'Bearer smoke-token-1') {
            res.writeHead(200)
            res.end(JSON.stringify({
              user: { id: 'smoke-u1', username: 'smoke-user', display_name: '冒烟用户' },
            }))
          } else {
            res.writeHead(401)
            res.end(JSON.stringify({ detail: '未登录' }))
          }
          return
        }
        if (pathname === '/api/patient/sessions' && req.method === 'GET') {
          res.writeHead(200)
          const items = url.searchParams.get('archived') === 'true' ? [ARCHIVED_SESSION] : []
          res.end(JSON.stringify({ items, input_max_chars: 5000 }))
          return
        }
        if (pathname === '/api/patient/sessions/' + ARCHIVED_SESSION.session_id && req.method === 'GET') {
          res.writeHead(200)
          res.end(JSON.stringify({
            session: ARCHIVED_SESSION,
            messages: [{ id: 'archived-reply', role: 'assistant', text: '归档后的合成回复。' }],
          }))
          return
        }
        if (pathname === '/api/patient/sessions' && req.method === 'POST') {
          if (req.headers.authorization !== 'Bearer smoke-token-1') {
            res.writeHead(401)
            res.end(JSON.stringify({ detail: '未登录' }))
            return
          }
          res.writeHead(201)
          res.end(JSON.stringify({ session: CHAT_SESSION }))
          return
        }
        if (pathname === '/api/patient/fundus-skills' && req.method === 'GET') {
          res.writeHead(200)
          res.end(JSON.stringify({ skills: [], disclosure: '' }))
          return
        }
        if (pathname === '/api/eye-records/archive/availability' && req.method === 'GET') {
          res.writeHead(200)
          res.end(JSON.stringify({ enabled: true, consent_version: '1' }))
          return
        }
        if (pathname === '/api/eye-records/archive/members' && req.method === 'GET') {
          res.writeHead(200)
          res.end(JSON.stringify({
            items: [{ id: 'self', nickname: '冒烟本人', enabled: true, kind: 'self', record_count: 0 }],
          }))
          return
        }
        if (pathname === '/api/eye-records/archive/members/self/records' && req.method === 'GET') {
          res.writeHead(200)
          res.end(JSON.stringify({ items: [], next_cursor: null }))
          return
        }
        res.writeHead(404)
        res.end(JSON.stringify({ detail: `Unmocked API: ${req.method} ${pathname}` }))
      })
      return
    }

    if (failFirstChunkPattern && failFirstChunkPattern.test(pathname)) {
      if (!state.allowChunk) {
        state.chunkAttempts.push(503)
        res.writeHead(503, { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' })
        res.end('Simulated first chunk failure')
        return
      }
      state.chunkAttempts.push(200)
    }

    const safeRel = path.normalize(pathname).replace(/^(\.\.[/\\])+/, '')
    let filePath = path.join(distDir, safeRel === path.sep ? 'index.html' : safeRel)
    if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
      filePath = path.join(distDir, 'index.html')
    }
    const ext = path.extname(filePath).toLowerCase()
    const headers = {
      'Content-Type': MIME_TYPES[ext] || 'application/octet-stream',
      'Cache-Control': 'no-store',
    }
    if (ext === '.html') {
      headers['Content-Security-Policy'] = "default-src 'self'; connect-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:"
    }
    res.writeHead(200, headers)
    fs.createReadStream(filePath).pipe(res)
  })

  return { server, state }
}

async function listenLoopback(server) {
  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => {
      server.off('error', reject)
      resolve()
    })
  })
  const addr = server.address()
  return `http://127.0.0.1:${addr.port}`
}

async function waitForDevToolsPort(profileDir, child, timeoutMs, getSpawnError = () => null) {
  const portFile = path.join(profileDir, 'DevToolsActivePort')
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const spawnErr = getSpawnError()
    if (spawnErr) {
      throw new Error(`启动浏览器失败：${spawnErr.message}`)
    }
    if (fs.existsSync(portFile)) {
      const lines = fs.readFileSync(portFile, 'utf8').trim().split(/\r?\n/)
      if (lines.length >= 2 && /^\d+$/.test(lines[0])) {
        return { port: Number(lines[0]), browserPath: lines[1] }
      }
    }
    if (child.exitCode !== null || child.signalCode !== null) {
      throw new Error(`浏览器提前退出（exitCode=${child.exitCode}, signal=${child.signalCode}）`)
    }
    await new Promise((r) => setTimeout(r, 50))
  }
  throw new Error(`等待浏览器调试端口超时（>${timeoutMs}ms）`)
}

class CDPClient {
  constructor(ws) {
    this.ws = ws
    this.nextId = 1
    this.pending = new Map()
    ws.addEventListener('message', (event) => {
      const msg = JSON.parse(String(event.data))
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id)
        this.pending.delete(msg.id)
        if (msg.error) reject(new Error(`${msg.error.message || 'CDP error'}`))
        else resolve(msg.result || {})
      }
    })
    ws.addEventListener('close', () => {
      for (const { reject } of this.pending.values()) {
        reject(new Error('CDP WebSocket closed'))
      }
      this.pending.clear()
    })
  }

  static async connect(wsUrl, timeoutMs) {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(wsUrl)
      const timer = setTimeout(() => {
        try { ws.close() } catch {}
        reject(new Error(`连接 CDP 超时：${wsUrl}`))
      }, timeoutMs)
      ws.addEventListener('open', () => {
        clearTimeout(timer)
        resolve(new CDPClient(ws))
      })
      ws.addEventListener('error', (err) => {
        clearTimeout(timer)
        try { ws.close() } catch {}
        reject(new Error(`连接 CDP 失败：${err?.message || wsUrl}`))
      })
    })
  }

  call(method, params = {}, sessionId = undefined, timeoutMs = 10_000) {
    const id = this.nextId++
    const payload = sessionId ? { id, method, params, sessionId } : { id, method, params }
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id)
        reject(new Error(`CDP 调用超时：${method}`))
      }, timeoutMs)
      this.pending.set(id, {
        resolve: (val) => { clearTimeout(timer); resolve(val) },
        reject: (err) => { clearTimeout(timer); reject(err) },
      })
      this.ws.send(JSON.stringify(payload))
    })
  }

  close() {
    try { this.ws.close() } catch {}
  }
}

export async function waitUntil(fn, { timeoutMs = 10_000, intervalMs = 50, label = 'condition' } = {}) {
  const deadline = Date.now() + timeoutMs
  let lastError = null
  while (Date.now() < deadline) {
    try {
      const value = await fn()
      if (value) return value
    } catch (err) {
      lastError = err
    }
    await new Promise((r) => setTimeout(r, intervalMs))
  }
  const suffix = lastError ? `（最后错误：${lastError.message}）` : ''
  throw new Error(`等待超时：${label}${suffix}`)
}

export async function stopBrowserAndCleanup(child, profileDir, { shutdownMs = DEFAULT_SHUTDOWN_MS } = {}) {
  const isAlive = () => child && child.exitCode === null && child.signalCode === null
  if (isAlive()) {
    const exited = new Promise((resolve) => child.once('exit', resolve))
    try { child.kill('SIGTERM') } catch {}
    const winner = await Promise.race([
      exited.then(() => 'exited'),
      new Promise((r) => setTimeout(() => r('timeout'), shutdownMs)),
    ])
    if (winner === 'timeout' && isAlive()) {
      if (process.platform === 'win32' && child.pid) {
        spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], { stdio: 'ignore' })
      } else {
        try { child.kill('SIGKILL') } catch {}
      }
      await exited
    }
  }

  if (profileDir && fs.existsSync(profileDir)) {
    let lastErr = null
    for (let i = 0; i < 10; i++) {
      try {
        fs.rmSync(profileDir, { recursive: true, force: true })
        lastErr = null
        break
      } catch (err) {
        lastErr = err
        await new Promise((r) => setTimeout(r, 100))
      }
    }
    if (fs.existsSync(profileDir)) {
      throw new Error(`清理临时浏览器目录失败：${profileDir}${lastErr ? `（${lastErr.message}）` : ''}`)
    }
  }
}

export async function runSmoke({
  browserPath = '',
  distDir = DEFAULT_DIST,
  timeoutMs = DEFAULT_TIMEOUT_MS,
  shutdownMs = DEFAULT_SHUTDOWN_MS,
  spawnBrowser = spawn,
  runScenario = null,
} = {}) {
  const executable = findBrowser(browserPath)
  const { server, state } = createSmokeServer(distDir)
  let baseUrl = ''
  let profileDir = ''
  let child = null
  let cdp = null

  try {
    baseUrl = await listenLoopback(server)
    profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ocupanel-smoke-'))
    const args = [
      '--headless=new',
      '--remote-debugging-port=0',
      `--user-data-dir=${profileDir}`,
      '--no-first-run',
      '--no-default-browser-check',
      '--no-proxy-server',
      '--disable-background-networking',
      'about:blank',
    ]
    child = spawnBrowser(executable, args, { stdio: 'ignore' })
    let spawnError = null
    if (child && typeof child.on === 'function') {
      child.on('error', (err) => { spawnError = err })
    }

    if (runScenario) {
      await runScenario({ baseUrl, state, child, profileDir })
      return { baseUrl, state, profileDir }
    }

    const { port, browserPath: wsPath } = await waitForDevToolsPort(
      profileDir,
      child,
      timeoutMs,
      () => spawnError,
    )
    cdp = await CDPClient.connect(`ws://127.0.0.1:${port}${wsPath}`, timeoutMs)

    const { targetId } = await cdp.call('Target.createTarget', { url: 'about:blank' })
    const { sessionId } = await cdp.call('Target.attachToTarget', { targetId, flatten: true })
    await cdp.call('Page.enable', {}, sessionId)
    await cdp.call('Runtime.enable', {}, sessionId)

    const evalJs = async (expression) => {
      const res = await cdp.call('Runtime.evaluate', {
        expression,
        awaitPromise: true,
        returnByValue: true,
      }, sessionId, timeoutMs)
      if (res.exceptionDetails) {
        throw new Error(`页面脚本异常：${res.exceptionDetails.text || 'unknown'}`)
      }
      return res.result?.value
    }

    const navigate = async (targetPath) => {
      await cdp.call('Page.navigate', { url: `${baseUrl}${targetPath}` }, sessionId, timeoutMs)
    }

    // 1) 未登录访问受保护深链 → 跳 /login?next=/eye-health-archive
    await navigate('/eye-health-archive')
    await waitUntil(async () => {
      const loc = await evalJs('({ path: location.pathname, search: location.search, hasForm: !!document.querySelector("form") })')
      return loc?.path === '/login' && loc?.search === '?next=/eye-health-archive' && loc?.hasForm
    }, { timeoutMs, label: '未登录深链重定向到 /login?next=/eye-health-archive' })
    if (process.env.VITE_PRIVACY_POLICY_URL) {
      const expected = JSON.stringify(process.env.VITE_PRIVACY_POLICY_URL)
      await waitUntil(async () => evalJs(`Array.from(document.querySelectorAll('a')).some(
        (link) => link.getAttribute('href') === ${expected} && link.rel.includes('noopener')
      )`), { timeoutMs, label: '登录前可看到站点隐私政策入口' })
    }
    console.log('  OK   1) 受保护深链重定向带 next 参数')

    // 2) 实际操作合成登录表单并提交 → 回跳 /eye-health-archive
    const submitted = await evalJs(`(() => {
      const form = document.querySelector('form')
      const userInput = form.querySelector('input:not([type="password"])')
      const passInput = form.querySelector('input[type="password"]')
      const submitBtn = form.querySelector('button[type="submit"]')
      if (!userInput || !passInput || !submitBtn) return false
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set
      setter.call(userInput, 'smoke-user')
      userInput.dispatchEvent(new Event('input', { bubbles: true }))
      setter.call(passInput, 'secret123')
      passInput.dispatchEvent(new Event('input', { bubbles: true }))
      submitBtn.click()
      return true
    })()`)
    if (!submitted) throw new Error('未找到登录表单输入或提交按钮')

    await waitUntil(() => state.loginRequests >= 1, { timeoutMs, label: '服务端收到登录请求' })
    await waitUntil(async () => (await evalJs('location.pathname')) === '/eye-health-archive', {
      timeoutMs,
      label: '登录后回跳到 /eye-health-archive',
    })
    console.log('  OK   2) 合成登录表单提交并回跳目标页')

    // 3) 真实异步 chunk 首次 503 → 出现错误提示 → 点击重试 → 服务端收到 200 → 渲染业务内容
    await waitUntil(() => state.chunkAttempts.includes(503), {
      timeoutMs,
      label: '服务端对 EyeHealthArchive chunk 返回首次 503',
    })
    await waitUntil(async () => {
      return await evalJs(`Array.from(document.querySelectorAll('[role="alert"]')).some((el) => /页面加载失败|Could not load/.test(el.textContent || ''))`)
    }, { timeoutMs, label: `页面显示异步路由加载失败提示（chunkAttempts=${JSON.stringify(state.chunkAttempts)}）` })

    // 开放该异步 chunk，点击重试按钮并验证服务端收到 200 且业务页渲染
    state.allowChunk = true
    const clickedRetry = await evalJs(`(() => {
      const box = Array.from(document.querySelectorAll('[role="alert"]')).find((el) => /页面加载失败|Could not load/.test(el.textContent || ''))
      const btn = box?.querySelector('button')
      if (!btn) return false
      btn.click()
      return true
    })()`)
    if (!clickedRetry) throw new Error('未找到失败提示中的重试按钮')

    // 先等服务端确实收到二次请求并返回 200，再等具体业务页渲染
    await waitUntil(() => state.chunkAttempts.includes(200), {
      timeoutMs,
      label: '点击重试后服务端收到 chunk 二次请求并返回 200',
    })
    await waitUntil(async () => {
      const info = await evalJs(`({
        hasHeading: Array.from(document.querySelectorAll('h1')).some((el) => /眼健康档案|Eye health archive/i.test(el.textContent?.trim() || '')),
        hasMemberOption: Array.from(document.querySelectorAll('.archive-members select option')).some((el) => (el.textContent || '').includes('冒烟本人')),
        hasMemberAlert: !!document.querySelector('.archive-members [role="alert"]'),
      })`)
      return info?.hasHeading && info?.hasMemberOption && !info?.hasMemberAlert
    }, { timeoutMs, label: 'EyeHealthArchive 业务页及合成成员完成渲染' })
    console.log('  OK   3) 异步 chunk 首次 503 → 点击重试 → 服务端 200 且业务页渲染')

    // 4) 旧 /ai-doctor 归一到 /
    await navigate('/ai-doctor')
    await waitUntil(async () => (await evalJs('location.pathname')) === '/', {
      timeoutMs,
      label: '旧 /ai-doctor 归一到 /',
    })
    console.log('  OK   4) 旧 /ai-doctor 归一到 /')

    // 5) 390x844 首屏输入框可见（横纵边界均在视口内）且可聚焦
    await cdp.call('Emulation.setDeviceMetricsOverride', {
      width: 390,
      height: 844,
      deviceScaleFactor: 1,
      mobile: true,
    }, sessionId, timeoutMs)
    const mobileOk = await waitUntil(async () => {
      const info = await evalJs(`(() => {
        const el = document.querySelector('textarea.chat-message-input')
        if (!el) return null
        const r = el.getBoundingClientRect()
        el.focus()
        return {
          viewportOk: window.innerWidth === 390 && window.innerHeight === 844,
          inBounds: r.width > 0 && r.height > 0 && r.left >= 0 && r.right <= 390 && r.top >= 0 && r.bottom <= 844,
          focused: document.activeElement === el,
        }
      })()`)
      return info?.viewportOk && info?.inBounds && info?.focused
    }, { timeoutMs, label: '390x844 视口下首屏输入框横纵边界可见且可聚焦' })
    if (!mobileOk) throw new Error('390x844 首屏输入框不可见或无法聚焦')
    console.log('  OK   5) 390×844 首屏输入框可见且可聚焦')

    // 6) 恢复稳定桌面视口，输入草稿 → 点击可见菜单与「就医工具」→ 浏览器后退/前进并验证合成成员与草稿保留
    await cdp.call('Emulation.setDeviceMetricsOverride', {
      width: 1280,
      height: 800,
      deviceScaleFactor: 1,
      mobile: false,
    }, sessionId, timeoutMs)
    await waitUntil(async () => {
      return await evalJs('window.innerWidth === 1280 && window.innerHeight === 800')
    }, { timeoutMs, label: '切换到 1280x800 桌面视口' })

    const draft = '右眼干涩三天，想整理就诊问题'
    const typed = await evalJs(`(() => {
      const el = document.querySelector('textarea.chat-message-input')
      if (!el) return false
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set
      setter.call(el, ${JSON.stringify(draft)})
      el.dispatchEvent(new Event('input', { bubbles: true }))
      return el.value === ${JSON.stringify(draft)}
    })()`)
    if (!typed) throw new Error('无法写入聊天草稿')

    const clickVisibleButton = async (predicateJs, label) => {
      await waitUntil(async () => {
        return await evalJs(`(() => {
          const isVisible = (el) => {
            if (!el || el.disabled) return false
            const style = getComputedStyle(el)
            if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return false
            const r = el.getBoundingClientRect()
            return r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0 && r.left < window.innerWidth && r.top < window.innerHeight
          }
          const el = (${predicateJs})
          if (!isVisible(el)) return false
          el.click()
          return true
        })()`)
      }, { timeoutMs, label })
    }

    await clickVisibleButton(
      `document.querySelector('button[aria-label="更多工作区操作"]') || Array.from(document.querySelectorAll('button')).find((el) => /更多工作区操作|More workspace/.test(el.getAttribute('aria-label') || el.textContent || ''))`,
      '点击可见的「更多工作区操作」按钮',
    )
    await clickVisibleButton(
      `Array.from(document.querySelectorAll('button, a')).find((el) => /就医工具|Care tools/.test(el.textContent || ''))`,
      '点击可见的「就医工具」入口',
    )

    const waitArchiveRendered = async (label) => {
      await waitUntil(async () => {
        const info = await evalJs(`({
          path: location.pathname,
          hasMemberOption: Array.from(document.querySelectorAll('.archive-members select option')).some((el) => (el.textContent || '').includes('冒烟本人')),
          hasMemberAlert: !!document.querySelector('.archive-members [role="alert"]'),
        })`)
        return info?.path === '/eye-health-archive' && info?.hasMemberOption && !info?.hasMemberAlert
      }, { timeoutMs, label })
    }

    await waitArchiveRendered('切换到 /eye-health-archive 且合成成员完成渲染')
    await evalJs('history.back()')
    await waitUntil(async () => {
      const info = await evalJs(`({
        path: location.pathname,
        draft: document.querySelector('textarea.chat-message-input')?.value || '',
      })`)
      return info?.path === '/' && info?.draft === draft
    }, { timeoutMs, label: '浏览器后退回 / 且保留草稿' })

    await evalJs('history.forward()')
    await waitArchiveRendered('浏览器前进回 /eye-health-archive 且合成成员完成渲染')
    await evalJs('history.back()')
    await waitUntil(async () => {
      const info = await evalJs(`({
        path: location.pathname,
        draft: document.querySelector('textarea.chat-message-input')?.value || '',
      })`)
      return info?.path === '/' && info?.draft === draft
    }, { timeoutMs, label: '再次后退回 / 且草稿仍保留' })
    console.log('  OK   6) 工具页前进后退并返回聊天后草稿保留')

    await evalJs(`(() => {
      const originalFetch = window.fetch
      window.fetch = async (url, options) => {
        if (url !== '/api/patient/sessions/${CHAT_SESSION.session_id}/messages' || options?.method !== 'POST') {
          return originalFetch(url, options)
        }
        const encoder = new TextEncoder()
        const body = new ReadableStream({ start(controller) {
          window.sendSmokeChatEvent = (event) => {
            controller.enqueue(encoder.encode(JSON.stringify(event) + '\\n'))
            if (event.type === 'done') controller.close()
          }
          window.sendSmokeChatEvent({ type: 'start' })
        } })
        return new Response(body, { headers: { 'Content-Type': 'application/x-ndjson' } })
      }
    })()`)
    await clickVisibleButton(`document.querySelector('button.chat-send')`, '发送普通聊天草稿')
    await waitUntil(async () => evalJs(`typeof window.sendSmokeChatEvent === 'function'
      && document.querySelector('.chat-analysis-text:not([hidden])')?.textContent === '正在提交消息，等待服务响应。'
      && !document.querySelector('.chat-streaming')`), { timeoutMs, label: '收到服务端进展前先显示提交状态' })
    await evalJs(`window.sendSmokeChatEvent(${JSON.stringify({ type: 'progress_delta', text: CHAT_PROGRESS })})`)
    await waitUntil(async () => evalJs(`(() => {
      const toggle = document.querySelector('.chat-analysis-toggle')
      return toggle?.textContent.includes('处理中…') && toggle.getAttribute('aria-expanded') === 'true'
        && document.querySelector('.chat-analysis-text')?.textContent === ${JSON.stringify(CHAT_PROGRESS.trimEnd())}
        && !document.querySelector('.chat-pending, .chat-streaming')
    })()`), { timeoutMs, label: '正文到达前显示实时进展' })
    for (const [index, text] of CHAT_DELTAS.entries()) {
      await evalJs(`window.sendSmokeChatEvent(${JSON.stringify({ type: 'delta', text })})`)
      const shown = CHAT_DELTAS.slice(0, index + 1).join('')
      await waitUntil(async () => evalJs(`document.querySelector('.chat-streaming')?.textContent
        === ${JSON.stringify(shown)} && document.querySelector('.chat-analysis-toggle')?.getAttribute('aria-expanded')
        === 'false'`), { timeoutMs, label: `完成前渲染正文分片 ${index + 1}` })
    }
    const assistant = {
      id: 'smoke-assistant', role: 'assistant', kind: 'conversation', text: CHAT_DELTAS.join(''),
      meta: { analysis_progress: CHAT_PROGRESS },
    }
    const done = { type: 'done', data: { session: CHAT_SESSION, assistant_message: assistant, messages: [assistant] } }
    await evalJs(`window.sendSmokeChatEvent(${JSON.stringify(done)})`)
    await waitUntil(async () => evalJs(`!document.querySelector('.chat-streaming')
      && document.querySelector('.message-assistant .message-text')?.textContent === ${JSON.stringify(assistant.text)}
      && document.querySelector('.chat-analysis-toggle')?.getAttribute('aria-expanded') === 'false'`),
    { timeoutMs, label: '完成后正文一致，已保存进展默认收起' })
    await clickVisibleButton(`document.querySelector('.chat-analysis-toggle')`, '展开已保存的处理进展')
    await waitUntil(async () => evalJs(`document.querySelector('.chat-analysis-text:not([hidden])')?.textContent
      === ${JSON.stringify(CHAT_PROGRESS.trimEnd())}`), { timeoutMs, label: '展开后可阅读已保存进展' })
    console.log('  OK   7) 普通聊天先显示进展，随后分段显示正文，完成后保留资料处理进展')

    await evalJs(`(() => {
      const originalFetch = window.fetch
      const attachments = [
        { attachment_id: 'old-draft', file_name: 'other-draft.txt', size_bytes: 12 },
        { attachment_id: 'new-scan', file_name: 'clipboard.tiff', size_bytes: 20 },
      ]
      window.smokeUploadCount = 0
      window.smokePreviewCount = 0
      window.fetch = async (url, options) => {
        if (url === '/api/patient/sessions/${CHAT_SESSION.session_id}/attachments' && options?.method === 'POST') {
          window.smokeUploadCount += 1
          const files = options.body.getAll('files')
          window.smokeUploadNames = files.map((file) => file.name)
          await new Promise((resolve) => { window.finishSmokeUpload = resolve })
          return Response.json({ attachments, uploaded_attachment_ids: ['new-scan'] }, { status: 201 })
        }
        if (url === '/api/files/attachments/new-scan/content?preview=1') {
          window.smokePreviewCount += 1
          const preview = new OffscreenCanvas(1, 1)
          preview.getContext('2d').fillRect(0, 0, 1, 1)
          return new Response(await preview.convertToBlob({ type: 'image/png' }))
        }
        return originalFetch(url, options)
      }
      window.pasteSmokeFile = (name) => {
        const clipboardData = new DataTransfer()
        clipboardData.items.add(new File(['synthetic upload'], name, { type: 'image/tiff' }))
        document.querySelector('textarea.chat-message-input').dispatchEvent(new ClipboardEvent('paste', {
          bubbles: true, cancelable: true, clipboardData,
        }))
      }
      window.pasteSmokeFile('clipboard.tiff')
    })()`)
    await waitUntil(async () => evalJs(`window.smokeUploadCount === 1
      && window.smokeUploadNames.join() === 'clipboard.tiff'
      && document.querySelector('.chat-upload-status')?.textContent === '正在上传…'
      && document.querySelector('button.chat-send')?.disabled`),
    { timeoutMs, label: '粘贴 TIFF 发起上传并暂时禁用发送' })
    await evalJs(`window.pasteSmokeFile('duplicate.tiff'); window.finishSmokeUpload()`)
    let uploadResult
    await waitUntil(async () => {
      uploadResult = await evalJs(`(() => {
        const image = document.querySelector('.chat-drafts img')
        return {
          uploads: window.smokeUploadCount, previews: window.smokePreviewCount,
          image: image?.alt, width: image?.naturalWidth, draft: document.querySelector('.chat-drafts')?.textContent,
          uploading: !!document.querySelector('.chat-upload-status'), disabled: document.querySelector('button.chat-send')?.disabled,
          error: document.querySelector('.chat-error')?.textContent,
        }
      })()`)
      return uploadResult?.uploads === 1 && uploadResult.previews === 1
        && uploadResult.image === 'clipboard.tiff' && uploadResult.width === 1
        && !uploadResult.uploading && !uploadResult.draft?.includes('other-draft.txt') && !uploadResult.disabled
    }, { timeoutMs, label: '仅本次上传进入草稿，TIFF 通过 PNG 预览显示' }).catch((error) => {
      throw new Error(`${error.message} (${JSON.stringify(uploadResult)})`)
    })
    console.log('  OK   8) 粘贴 TIFF、上传状态、防重复、草稿隔离和图片预览')

    await clickVisibleButton(`document.querySelector('button[aria-label="新建对话"]')`, '新建空对话')
    await evalJs(`document.querySelector('textarea.chat-message-input').focus()`)
    await cdp.call('Input.insertText', { text: '测'.repeat(4500) }, sessionId, timeoutMs)
    await waitUntil(async () => evalJs(`document.querySelector('textarea.chat-message-input')?.value.length === 4500
      && !document.querySelector('button.chat-send')?.disabled`), { timeoutMs, label: '超过旧上限 4000 字仍可发送' })
    await cdp.call('Input.insertText', { text: '尾'.repeat(501) }, sessionId, timeoutMs)
    await waitUntil(async () => evalJs(`document.querySelector('textarea.chat-message-input')?.value.length === 5001
      && document.querySelector('#chat-input-limit')?.textContent.includes('5000')
      && document.querySelector('button.chat-send')?.disabled`), { timeoutMs, label: '按服务端字数上限拒绝发送并保留全文' })
    console.log('  OK   9) 长文本保留全文并按服务端上限校验')

    await evalJs(`(() => {
      const input = document.querySelector('textarea.chat-message-input')
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(input, '合成停止测试')
      input.dispatchEvent(new Event('input', { bubbles: true }))
      const session = ${JSON.stringify(CHAT_SESSION)}
      const endpoint = '/api/patient/sessions/' + session.session_id
      const originalFetch = window.fetch
      const partial = '保留的回复断点。'
      const encoder = new TextEncoder()
      let clientMessageId, finish, resumeAttempts = 0
      window.fetch = async (url, options) => {
        if (url === endpoint) {
          return Response.json({ session, messages: [], pending: [
            { client_message_id: clientMessageId, flow: 'chat', status: 'cancelled', stale: true },
          ] })
        }
        if (url === endpoint + '/messages/' + clientMessageId + '/cancel') {
          finish()
          return Response.json({ status: 'cancelling', cancelled: true })
        }
        if (url !== endpoint + '/messages') return originalFetch(url, options)
        const payload = JSON.parse(options.body)
        clientMessageId ??= payload.client_message_id
        const body = new ReadableStream({ start(controller) {
          const emit = (event) => controller.enqueue(encoder.encode(JSON.stringify(event) + '\\n'))
          emit({ type: 'start', session_id: session.session_id, client_message_id: clientMessageId })
          emit({ type: 'delta', text: partial })
          if (!payload.resume) {
            finish = () => {
              emit({ type: 'cancelled', text: partial })
              controller.close()
            }
            return
          }
          const user = { id: 'smoke-user-message', role: 'user', text: '合成停止测试', client_message_id: clientMessageId }
          const assistant = { id: 'smoke-resumed', role: 'assistant', text: partial + '续跑完成。' }
          resumeAttempts += 1
          if (payload.client_message_id !== clientMessageId || resumeAttempts === 1) {
            emit({ type: 'error', status: 503, detail: '模拟续跑超时' })
          } else {
            emit({ type: 'delta', text: '续跑完成。' })
            emit({ type: 'done', data: { session, user_message: user, assistant_message: assistant, messages: [user, assistant] } })
          }
          controller.close()
        } })
        return new Response(body, { headers: { 'Content-Type': 'application/x-ndjson' } })
      }
    })()`)
    await clickVisibleButton(`document.querySelector('button.chat-send')`, '发送新会话第一轮')
    await clickVisibleButton(`document.querySelector('button[aria-label="停止生成"]')`, '停止新会话第一轮')
    const stopped = `!document.querySelector('.chat-start') && !document.querySelector('.chat-stop')
      && document.querySelector('.message-assistant .message-text')?.textContent === '保留的回复断点。'`
    const continueButton = `Array.from(document.querySelectorAll('.chat-save-feedback button')).find((button) => button.textContent === '继续')`
    await waitUntil(async () => evalJs(stopped), { timeoutMs, label: '停止后留在当前会话并显示原断点' })
    await clickVisibleButton(continueButton, '第一次继续')
    await waitUntil(async () => evalJs(`(${stopped}) && document.querySelector('.chat-error')?.textContent.includes('模拟续跑超时')`),
      { timeoutMs, label: '续跑超时仍保留原断点及继续入口' })
    await clickVisibleButton(continueButton, '按原消息 ID 再次继续')
    await waitUntil(async () => evalJs(`!document.querySelector('.chat-save-feedback')
      && document.querySelector('.message-assistant .message-text')?.textContent === '保留的回复断点。续跑完成。'`),
    { timeoutMs, label: '续跑成功后清除中断入口并显示完整回复' })
    console.log('  OK   10) 新会话停止、续跑失败保留断点、再次续跑')

    await clickVisibleButton(`document.querySelector('button[aria-label="更多工作区操作"]')`, '打开工作区菜单')
    await clickVisibleButton(`Array.from(document.querySelectorAll('button')).find(
      (button) => button.textContent.trim() === '设置与隐私')`, '打开设置与隐私')
    await clickVisibleButton(`Array.from(document.querySelectorAll('.section-rail-list button')).find(
      (button) => button.textContent === '已归档对话')`, '打开归档列表')
    await clickVisibleButton(`document.querySelector('.settings-archive-row button')`, '查看已归档问询')
    await waitUntil(async () => evalJs(`document.querySelector('.message-assistant .message-text')?.textContent
      === '归档后的合成回复。' && document.querySelector('.chat-heading')?.textContent.includes('已归档，仅供查看')
      && !document.querySelector('textarea.chat-message-input')`),
    { timeoutMs, label: '归档问询可以阅读且没有编辑入口' })
    console.log('  OK   11) 归档问询只读查看')

    try { await cdp.call('Browser.close', {}, undefined, 2000) } catch {}
    return { baseUrl, state, profileDir }
  } finally {
    if (cdp) cdp.close()
    try {
      await stopBrowserAndCleanup(child, profileDir, { shutdownMs })
    } finally {
      if (server.listening) {
        await new Promise((resolve) => server.close(() => resolve()))
      }
    }
  }
}

export function parseArgs(argv) {
  const opts = { browserPath: '', distDir: DEFAULT_DIST, timeoutMs: DEFAULT_TIMEOUT_MS }
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i]
    if (arg === '--browser') {
      if (i + 1 >= argv.length || argv[i + 1].startsWith('--')) throw new Error('--browser 缺少路径参数')
      opts.browserPath = argv[++i]
    } else if (arg === '--dist') {
      if (i + 1 >= argv.length || argv[i + 1].startsWith('--')) throw new Error('--dist 缺少目录参数')
      opts.distDir = path.resolve(argv[++i])
    } else if (arg === '--timeout') {
      if (i + 1 >= argv.length || argv[i + 1].startsWith('--')) throw new Error('--timeout 缺少毫秒数参数')
      const parsed = Number(argv[++i])
      if (!Number.isFinite(parsed) || parsed <= 0) {
        throw new Error(`--timeout 必须为正有限毫秒数，收到：${argv[i]}`)
      }
      opts.timeoutMs = parsed
    } else {
      throw new Error(`未知参数：${arg}`)
    }
  }
  return opts
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  Promise.resolve()
    .then(() => runSmoke(parseArgs(process.argv.slice(2))))
    .then(() => {
      console.log('\n浏览器冒烟全部通过（11/11）')
      process.exit(0)
    })
    .catch((err) => {
      console.error(`\n浏览器冒烟失败：${err.message}`)
      process.exit(1)
    })
}
