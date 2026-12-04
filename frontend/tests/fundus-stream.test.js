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
const { sendMessage, setToken } = await import(`data:text/javascript;base64,${Buffer.from(bundle.outputFiles[0].text).toString('base64')}`)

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
