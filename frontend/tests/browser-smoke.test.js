import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

import { createSmokeServer, findBrowser, runSmoke } from '../scripts/browser-smoke.mjs'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const SMOKE_SCRIPT = path.resolve(__dirname, '..', 'scripts', 'browser-smoke.mjs')

test('findBrowser rejects missing explicit browser path with named error', () => {
  assert.throws(
    () => findBrowser('/nonexistent/chrome-binary'),
    /指定的浏览器路径不存在/,
  )
})

test('CLI exits non-zero when browser path is invalid', () => {
  const res = spawnSync(process.execPath, [SMOKE_SCRIPT, '--browser', '/nonexistent/chrome'], {
    encoding: 'utf8',
  })
  assert.notEqual(res.status, 0)
  assert.match(res.stderr, /浏览器冒烟失败/)
})

test('createSmokeServer rejects missing dist/index.html', () => {
  const emptyDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ocupanel-empty-dist-'))
  try {
    assert.throws(
      () => createSmokeServer(emptyDir),
      /未找到生产构建产物/,
    )
  } finally {
    fs.rmSync(emptyDir, { recursive: true, force: true })
  }
})

test('createSmokeServer fails first EyeHealthArchive chunk with 503 and serves 200 on retry', async () => {
  const distDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ocupanel-fake-dist-'))
  fs.mkdirSync(path.join(distDir, 'assets'), { recursive: true })
  fs.writeFileSync(path.join(distDir, 'index.html'), '<!doctype html><html></html>')
  fs.writeFileSync(path.join(distDir, 'assets', 'EyeHealthArchive-TEST.js'), 'export default 1;')

  const { server, state } = createSmokeServer(distDir)
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const port = server.address().port
  try {
    const first = await fetch(`http://127.0.0.1:${port}/assets/EyeHealthArchive-TEST.js`)
    assert.equal(first.status, 503)
    state.allowChunk = true
    const second = await fetch(`http://127.0.0.1:${port}/assets/EyeHealthArchive-TEST.js`)
    assert.equal(second.status, 200)
    assert.equal(await second.text(), 'export default 1;')
    assert.deepEqual(state.chunkAttempts, [503, 200])
    const html = await fetch(`http://127.0.0.1:${port}/`)
    assert.match(html.headers.get('content-security-policy') || '', /connect-src 'self'/)
  } finally {
    await new Promise((resolve) => server.close(resolve))
    fs.rmSync(distDir, { recursive: true, force: true })
  }
})

test('runSmoke keeps browser sandbox, stops child and cleans temp profile on failure', async () => {
  const distDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ocupanel-smoke-dist-'))
  fs.writeFileSync(path.join(distDir, 'index.html'), '<!doctype html><html></html>')

  let capturedArgs = null
  let capturedProfile = null
  let capturedChild = null

  try {
    await assert.rejects(
      () => runSmoke({
        browserPath: process.execPath,
        distDir,
        shutdownMs: 200,
        spawnBrowser: (_exe, args) => {
          capturedArgs = args
          const child = spawn(process.execPath, ['-e', 'setTimeout(() => {}, 30000)'], { stdio: 'ignore' })
          capturedChild = child
          return child
        },
        runScenario: async ({ profileDir }) => {
          capturedProfile = profileDir
          assert.equal(fs.existsSync(profileDir), true)
          throw new Error('simulated smoke failure')
        },
      }),
      /simulated smoke failure/,
    )

    assert.ok(capturedArgs.includes('--headless=new'))
    assert.ok(capturedArgs.includes('--remote-debugging-port=0'))
    assert.ok(capturedArgs.includes('--no-proxy-server'))
    assert.equal(capturedArgs.includes('--no-sandbox'), false)
    assert.equal(capturedChild.exitCode !== null || capturedChild.signalCode !== null, true)
    assert.equal(fs.existsSync(capturedProfile), false)
  } finally {
    fs.rmSync(distDir, { recursive: true, force: true })
  }
})
