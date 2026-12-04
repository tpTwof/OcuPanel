// Markdown 展示口径的回归：解析小块、行内标记，以及渲染时不认 HTML。
//
// 纯函数部分直接 import；渲染部分与 summary-page.test.js 一样，用 esbuild 把 .jsx
// 编译到 node_modules/.cache 再服务端渲染（仓库不引入 jsdom）。

import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { fileURLToPath, pathToFileURL } from 'node:url'
import test from 'node:test'

import * as esbuild from 'esbuild'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { parseInline, parseMarkdown } from '../src/markdown.js'

const SOURCE = fileURLToPath(new URL('../src/components/Markdown.jsx', import.meta.url))
const OUT_DIR = fileURLToPath(new URL('../node_modules/.cache/ocupanel-qa/', import.meta.url))
const OUT_FILE = `${OUT_DIR}markdown.mjs`

let loading = null

function loadComponent() {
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
    })
    await writeFile(OUT_FILE, built.outputFiles[0].text, 'utf8')
    return import(pathToFileURL(OUT_FILE).href)
  })()
  return loading
}

function textOf(tokens) {
  return tokens.map((token) => (token.type === 'text' ? token.text : token.type)).join('|')
}

function typesOf(tokens) {
  return tokens.map((token) => token.type)
}

test('单换行保留换行，空行才分段', () => {
  const blocks = parseMarkdown('眼睛有点干\n还有点痒')
  assert.equal(blocks.length, 1)
  assert.equal(blocks[0].type, 'paragraph')
  assert.equal(blocks[0].lines.length, 2)
  assert.equal(textOf(blocks[0].lines[0]), '眼睛有点干')

  assert.deepEqual(parseMarkdown('第一段\n\n第二段').map((block) => block.type), ['paragraph', 'paragraph'])
})

test('无序与有序列表各自成块，续行归到上一条', () => {
  const bullets = parseMarkdown('- 少盯屏幕\n- 多眨眼\n  每小时一次')
  assert.equal(bullets.length, 1)
  assert.equal(bullets[0].type, 'list')
  assert.equal(bullets[0].ordered, false)
  assert.equal(bullets[0].items.length, 2)
  assert.equal(bullets[0].items[1].lines.length, 2)

  const ordered = parseMarkdown('1. 先挂号\n2. 再验光')
  assert.equal(ordered[0].ordered, true)
  assert.equal(ordered[0].items.length, 2)
  assert.equal(textOf(ordered[0].items[0].lines[0]), '先挂号')
})

test('标题、引用、代码块按块解析', () => {
  assert.deepEqual(parseMarkdown('## 现在做什么').map((block) => [block.type, block.level]), [['heading', 2]])
  assert.deepEqual(parseMarkdown('> 仅供就医准备').map((block) => block.type), ['quote'])
  const code = parseMarkdown('```python\nprint(1)\n```')
  assert.equal(code[0].type, 'code')
  assert.equal(code[0].text, 'print(1)')
})

test('流式片段缺收尾标记也不会吞掉后面的话', () => {
  // 代码块没写收尾，剩下的都算代码；列表只写了半行也照常解析。
  assert.equal(parseMarkdown('```\n还没写完').at(-1).type, 'code')
  const list = parseMarkdown('- 第一条\n\n后面的段落')
  assert.deepEqual(list.map((block) => block.type), ['list', 'paragraph'])
})

test('行内只认粗体、斜体和行内代码，未闭合的标记原样保留', () => {
  assert.deepEqual(typesOf(parseInline('**粗** 和 *斜* 和 `code`')),
    ['strong', 'text', 'em', 'text', 'code'])
  assert.deepEqual(parseInline('**未闭合'), [{ type: 'text', text: '**未闭合' }])
  // 单个星号不构成斜体，避免把算式或脚注吃掉。
  assert.deepEqual(parseInline('2 * 3 * 4'), [{ type: 'text', text: '2 * 3 * 4' }])
})

test('渲染出结构元素，换行变成 <br>，粗体变成 <strong>', async () => {
  const Markdown = (await loadComponent()).default
  const html = renderToStaticMarkup(createElement(Markdown, {
    text: '**紧急程度**\n尽快就医\n\n- 少盯屏幕\n- 多眨眼',
  }))
  assert.ok(html.includes('<strong>紧急程度</strong>'), html)
  assert.ok(html.includes('<br/>'), html)
  assert.ok(html.includes('<ul>'), html)
  assert.equal(html.split('<li>').length - 1, 2, html)
})

test('标签只当文字，不会被当成 HTML 渲染', async () => {
  const Markdown = (await loadComponent()).default
  const html = renderToStaticMarkup(createElement(Markdown, {
    text: '<img src=x onerror=alert(1)>\n\n<script>alert(2)</script>',
  }))
  assert.equal(html.includes('<img'), false, html)
  assert.equal(html.includes('<script'), false, html)
  assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'), html)
  assert.ok(html.includes('&lt;script&gt;'), html)
})

test('眼底回复逐项渲染原始评分、阈值状态及说明', async () => {
  const Markdown = (await loadComponent()).default
  const html = renderToStaticMarkup(createElement(Markdown, {
    text: [
      '**AI 试用结果 · 年龄相关黄斑变性影像信号**',
      '',
      '- 原始影像评分：`-0.363629`',
      '- 复核状态：复核阈值待定，本次仅提供评分。',
      '- 分数说明：FLAIR 用目标分减去对照分。',
    ].join('\n'),
  }))
  assert.ok(html.includes('<strong>AI 试用结果 · 年龄相关黄斑变性影像信号</strong>'), html)
  assert.ok(html.includes('<code>-0.363629</code>'), html)
  assert.match(html, /<li>复核状态：复核阈值待定/)
  assert.match(html, /<li>分数说明：FLAIR/)
})

test('空文本不渲染任何块', async () => {
  const Markdown = (await loadComponent()).default
  assert.equal(renderToStaticMarkup(createElement(Markdown, { text: '' })), '<div class="markdown"></div>')
  assert.deepEqual(parseMarkdown('  \n\n'), [])
})
