import assert from 'node:assert/strict'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const bundle = await build({
  entryPoints: [fileURLToPath(new URL('../src/api.js', import.meta.url))],
  bundle: true,
  write: false,
  format: 'esm',
  define: { 'import.meta.env.VITE_API_BASE_URL': 'undefined' },
})
const { fetchFundusSkills, sendMessage, setToken } = await import(`data:text/javascript;base64,${Buffer.from(bundle.outputFiles[0].text).toString('base64')}`)

const payload = { skill: 'fundus_macular', attachment_ids: ['photo'], client_message_id: 'synthetic' }
const queue = { type: 'progress_delta', text: '黄斑分析正在排队。' }

function mockStream(context, events) {
  const bytes = new TextEncoder().encode(events.map((event) => `${JSON.stringify(event)}\n`).join(''))
  const body = new ReadableStream({
    start(controller) {
      for (let offset = 0; offset < bytes.length; offset += 2) {
        controller.enqueue(bytes.subarray(offset, offset + 2))
      }
      controller.close()
    },
  })
  return context.mock.method(globalThis, 'fetch', async () => new Response(body, {
    headers: { 'Content-Type': 'application/x-ndjson' },
  }))
}

test('fundus stream keeps progress separate from the saved reply across byte splits', async (context) => {
  const delta = { type: 'delta', text: 'AI 试用结果。' }
  const done = { type: 'done', data: { assistant_message: { id: 'reply', text: delta.text } } }
  const fetch = mockStream(context, [{ type: 'start' }, queue, delta, done])
  const events = []
  setToken('synthetic-token')
  context.after(() => setToken(''))

  assert.deepEqual(await sendMessage('test-session', payload, (event) => events.push(event)), done.data)
  assert.deepEqual(events, [queue, delta, done])
  const [url, request] = fetch.mock.calls[0].arguments
  assert.equal(url, '/api/patient/sessions/test-session/messages')
  assert.equal(request.headers.Authorization, 'Bearer synthetic-token')
  assert.deepEqual(JSON.parse(request.body), payload)
})

test('fundus stream passes through the terminal error after progress', async (context) => {
  mockStream(context, [{ type: 'start' }, queue, { type: 'error', status: 409, detail: '眼底检查结果已失效，请重新分析' }])
  const events = []
  await assert.rejects(sendMessage('test-session', payload, (event) => events.push(event)), {
    status: 409, message: '眼底检查结果已失效，请重新分析',
  })
  assert.deepEqual(events, [queue])
})

test('fundus stream treats EOF after progress as an interrupted reply', async (context) => {
  mockStream(context, [{ type: 'start' }, queue])
  const events = []
  await assert.rejects(sendMessage('test-session', payload, (event) => events.push(event)))
  assert.deepEqual(events, [queue])
})

test('ordinary chat delivers progress and each body delta before completion', { timeout: 3000 }, async (context) => {
  const stages = [
    { type: 'progress_delta', text: '正在生成回复…\n' },
    { type: 'delta', text: '这段先显示。' },
    { type: 'delta', text: '下一段随后显示。' },
  ]
  const done = { type: 'done', data: { assistant_message: { text: '这段先显示。下一段随后显示。' } } }
  const encoder = new TextEncoder()
  let stream
  const body = new ReadableStream({ start(controller) { stream = controller } })
  context.mock.method(globalThis, 'fetch', async () => new Response(body, {
    headers: { 'Content-Type': 'application/x-ndjson' },
  }))
  setToken('synthetic-token')
  context.after(() => setToken(''))
  const observed = stages.map(() => Promise.withResolvers())
  const events = []
  const result = sendMessage('test-session', { text: '你好', client_message_id: 'ordinary' }, (event) => {
    events.push(event)
    observed[events.length - 1]?.resolve()
  })

  for (const [index, stage] of stages.entries()) {
    stream.enqueue(encoder.encode(`${JSON.stringify(stage)}\n`))
    await observed[index].promise
    assert.deepEqual(events, stages.slice(0, index + 1))
  }
  stream.enqueue(encoder.encode(`${JSON.stringify(done)}\n`))
  stream.close()
  assert.deepEqual(await result, done.data)
  assert.deepEqual(events, [...stages, done])
})

test('fetchFundusSkills queries no-store authenticated skill catalog and disclosure', async (context) => {
  const responseBody = {
    skills: [{ id: 'fundus', name: '眼底分析', description: '检查一张单眼彩色眼底原图的类型、画质与适用影像信号', fundus: true }],
    visibility: 'research_only',
    online_vision_disclosure: '照片类型、画质与解剖区域可见性由平台在线视觉模型辅助核验；放行后的专项影像分析在服务端模型执行。附件按账号留存期（365 天）保管，可随时删除。',
  }
  const fetchMock = context.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify(responseBody), {
    headers: { 'Content-Type': 'application/json' },
  }))
  setToken('skill-token')
  context.after(() => setToken(''))
  const data = await fetchFundusSkills()
  assert.deepEqual(data, responseBody)
  const [url, init] = fetchMock.mock.calls[0].arguments
  assert.equal(url, '/api/patient/fundus-skills')
  assert.equal(init.cache, 'no-store')
  assert.equal(init.headers.Authorization, 'Bearer skill-token')
})
