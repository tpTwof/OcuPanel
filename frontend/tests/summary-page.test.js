// 摘要页的组件级回归：Q3 裁决要求的「离开页面后问题不再保存」提示。
//
// 为什么这个文件比 trend.test.js 复杂：仓库的前端测试基座是「纯函数 + node:test」，
// 没有 jsdom / React 渲染环境，而 US-3 第 12 条明确不新增前端依赖。这里用已有依赖
// （vite 传递提供的 esbuild + react-dom/server）把 .jsx 在内存里编译到 node_modules/.cache
// 再 import，从而做真正的服务端渲染断言，而不是去 grep 源码文本。
//
// 关键是别写成假绿：只断言「不含提示句」在整页渲染挂掉时也会通过，
// 所以无问题时必须同时断言性质声明与 AI 声明仍在。

import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { fileURLToPath, pathToFileURL } from 'node:url'
import test from 'node:test'

import * as esbuild from 'esbuild'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

const SOURCE = fileURLToPath(new URL('../src/components/eyeRecords/SummaryPage.jsx', import.meta.url))
// 产物落在 frontend/node_modules/.cache 下（注意是 ../ 跳到 frontend 根，不是 tests 目录）：
// node_modules 本身已被 git 忽略，不污染工作区；放在这里还能让 `import 'react'`
// 从本目录向上解析到与 react-dom/server 同一份 react，避免两份 React 实例。
const OUT_DIR = fileURLToPath(new URL('../node_modules/.cache/ocupanel-qa/', import.meta.url))
const OUT_FILE = `${OUT_DIR}summary-page.mjs`

const NATURE = '不是医疗机构出具的诊断、病历或医学报告'
const AI = '本业务不包含 AI 生成内容'
const NOTICE_SENTENCE = '离开页面后问题不再保存。'

let loading = null

function loadPage() {
  loading ??= (async () => {
    await mkdir(OUT_DIR, { recursive: true })
    const built = await esbuild.build({
      entryPoints: [SOURCE],
      bundle: true,
      write: false,
      format: 'esm',
      platform: 'node',
      jsx: 'automatic',
      // react 系列保持外部引用：若各打各的，会出现两份 React，useEffect 直接抛 Invalid hook call。
      external: ['react', 'react-dom', 'react-dom/server'],
    })
    await writeFile(OUT_FILE, built.outputFiles[0].text, 'utf8')
    return import(pathToFileURL(OUT_FILE).href)
  })()
  return loading
}

function summary(question) {
  return {
    child: { id: 'a'.repeat(32), nickname: '小禾', consent_version: 'growth-book-1', consent_at: 1_780_000_000 },
    generated_at: 1_780_000_500,
    records: [],
    missing: [],
    question,
  }
}

function render(Page, question) {
  return renderToStaticMarkup(createElement(Page, { summary: summary(question), busy: false, error: '' }))
}

/** 取出包含给定文本的那个段落元素的「开始标签」，用来证明 class 与文本在同一元素上。 */
function openingTagOf(html, text) {
  const index = html.indexOf(text)
  assert.notEqual(index, -1, `渲染结果里找不到「${text}」`)
  const start = html.lastIndexOf('<p', index)
  assert.notEqual(start, -1, `「${text}」不在任何 <p> 元素内`)
  const end = html.indexOf('>', start)
  return html.slice(start, end + 1)
}

test('QUESTION_NOTICE 与 Q3 裁决原句逐字一致', async () => {
  const page = await loadPage()
  assert.equal(typeof page.QUESTION_NOTICE, 'string')
  assert.equal(page.QUESTION_NOTICE, NOTICE_SENTENCE)
})

test('带问题时渲染出提示句，且 tool-no-print 与提示句在同一个 <p> 上', async () => {
  const page = await loadPage()
  const html = render(page.default, '这次散瞳后多久复查比较合适？')

  // 提示句确实出现，且以裁决原句开头。
  assert.ok(html.includes(NOTICE_SENTENCE), html.slice(0, 400))
  // 家长自填的问题本身也在（避免「提示出现但问题没渲染」这种半残状态）。
  assert.ok(html.includes('想问医生（家长自填）'))
  assert.ok(html.includes('这次散瞳后多久复查比较合适？'))

  // 关键：不是整段 HTML 里各出现一次，而是同一个 <p> 同时带 tool-no-print 和提示句。
  const tag = openingTagOf(html, NOTICE_SENTENCE)
  const classes = (tag.match(/class="([^"]*)"/)?.[1] || '').split(/\s+/)
  assert.ok(classes.includes('tool-note'), `缺 tool-note：${tag}`)
  assert.ok(classes.includes('tool-no-print'), `缺 tool-no-print（会误印到纸上）：${tag}`)
  // 这条提示不该带任何「需要打印」的反向 class。
  assert.equal(classes.some((name) => /print-only|print-block/.test(name)), false, tag)
})

test('问题为空时不出提示句，但页面本身必须照常渲染', async () => {
  const page = await loadPage()
  const html = render(page.default, null)

  // 反面断言：没有提示句，也没有问题区标题。
  assert.equal(html.includes('离开页面后问题不再保存'), false)
  assert.equal(html.includes('想问医生（家长自填）'), false)

  // 正面锚点：整页确实渲染了——只断否定的用例在整页挂掉时也会绿，是假绿。
  assert.ok(html.includes('小禾的复诊资料'), html.slice(0, 400))
  assert.ok(html.includes(NATURE), '性质声明必须仍在')
  assert.ok(html.includes(AI), 'AI 声明必须仍在')
  assert.ok(html.includes('生成于'), '摘要抬头必须仍在')
})
