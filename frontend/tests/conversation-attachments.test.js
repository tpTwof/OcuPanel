// 消息附件的位置与形态：独立在气泡外、与气泡同边、不重复列清单。
//
// 渲染方式与 summary-page.test.js 一致：esbuild 把 .jsx 编译到 node_modules/.cache
// 再服务端渲染，仓库不引入 jsdom。图片字节要登录后才取，服务端渲染阶段只验证缩略图槽存在。

import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { fileURLToPath, pathToFileURL } from 'node:url'
import test from 'node:test'

import * as esbuild from 'esbuild'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

const SOURCE = fileURLToPath(new URL('../src/components/patient/ConversationView.jsx', import.meta.url))
const OUT_DIR = fileURLToPath(new URL('../node_modules/.cache/ocupanel-qa/', import.meta.url))
const OUT_FILE = `${OUT_DIR}conversation-attachments.mjs`

let loading = null

function loadView() {
  loading ??= (async () => {
    await mkdir(OUT_DIR, { recursive: true })
    const built = await esbuild.build({
      entryPoints: [SOURCE],
      bundle: true,
      write: false,
      format: 'esm',
      platform: 'node',
      jsx: 'automatic',
      external: ['react', 'react-dom', 'react-dom/server'],
      // ConversationView 会 import api.js，那里在模块顶层读 import.meta.env。
      define: { 'import.meta.env.VITE_API_BASE_URL': 'undefined' },
    })
    await writeFile(OUT_FILE, built.outputFiles[0].text, 'utf8')
    return import(pathToFileURL(OUT_FILE).href)
  })()
  return loading
}

function render(View, messages, attachments) {
  return renderToStaticMarkup(createElement(View, {
    current: {
      session: { session_id: 's'.repeat(32), title: '新的眼部问询' },
      messages,
      attachments,
    },
    onMessage: async () => false,
    onUpload: async () => null,
    onRemoveAttachment: async () => false,
    onSummary: async () => false,
    onReminder: async () => false,
    onDelete: async () => false,
    onPersonal: () => {},
    error: '', busy: false, hidden: false,
  }))
}

const ATTACHMENTS = [
  { attachment_id: 'img-1', file_name: 'photo.png', size_bytes: 2048 },
  { attachment_id: 'doc-1', file_name: 'visit-note.pdf', size_bytes: 4096 },
]

function conversation() {
  return [
    {
      id: 'user-1', role: 'user', text: '看看这些资料', meta: {
        attachment_ids: ['img-1', 'doc-1'],
      },
    },
    { id: 'assistant-1', role: 'assistant', kind: 'conversation', text: '收到。', meta: {} },
  ]
}

test('附件排在气泡外面，正文仍在气泡里', async () => {
  const view = await loadView()
  const html = render(view.default, conversation(), ATTACHMENTS)

  const attachmentsAt = html.indexOf('message-attachments')
  const bubbleAt = html.indexOf('chat-bubble')
  assert.notEqual(attachmentsAt, -1, html.slice(0, 600))
  assert.notEqual(bubbleAt, -1, html.slice(0, 600))
  assert.ok(attachmentsAt < bubbleAt, '附件节点应在气泡之前（气泡外）')

  // 图片在服务端渲染阶段只有缩略图槽（字节要登录后才能取）；文档显示文件名与角标。
  assert.ok(html.includes('chat-attachment-placeholder'), '图片应占一个缩略图槽')
  assert.ok(html.includes('visit-note.pdf'), '文档应显示文件名')
  assert.ok(html.includes('chat-attachment-kind'), '文档应有类型角标')
})

test('不再渲染「已上传附件」清单', async () => {
  const view = await loadView()
  const html = render(view.default, conversation(), ATTACHMENTS)
  assert.equal(html.includes('已上传附件'), false)
  assert.equal(html.includes('chat-attachments'), false)
})

test('没有附件的消息照旧只显示正文', async () => {
  const view = await loadView()
  const html = render(view.default, [
    { id: 'user-1', role: 'user', text: '眼睛有点干', meta: {} },
  ], [])
  assert.ok(html.includes('眼睛有点干'), html.slice(0, 400))
  assert.equal(html.includes('message-attachments'), false)
})
