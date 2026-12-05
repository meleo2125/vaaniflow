import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import type { IncomingMessage } from 'node:http'
import test from 'node:test'
import { createContext, runInContext } from 'node:vm'
import configure from '../vite.config.ts'

test('voice preview adds authentication only to same-origin loopback WebSockets', async () => {
  const previous = process.env.DEMO_TOKEN
  process.env.DEMO_TOKEN = 'synthetic-test'
  try {
    const config = configure({ command: 'serve', mode: 'development', isPreview: false })
    const proxy = config.server?.proxy?.['^/__voice-preview/ws(?:\\?|$)']
    assert.ok(proxy && typeof proxy !== 'string' && proxy.bypass)
    assert.equal(proxy.headers?.['x-demo-token'], 'synthetic-test')
    assert.equal(proxy.rewrite?.('/__voice-preview/ws?session_id=demo'), '/ws/rep?session_id=demo')

    const req = {
      headers: { origin: 'http://localhost:5173', host: 'localhost:5173', upgrade: 'websocket' },
      socket: { remoteAddress: '127.0.0.1', localAddress: '127.0.0.1', localPort: 5173 },
    }
    const bypass = (input: unknown) => proxy.bypass!(input as IncomingMessage, undefined, proxy)
    assert.equal(await bypass(req), undefined)
    assert.equal(await bypass({ ...req, headers: { ...req.headers, origin: 'https://example.com' } }), false)
    assert.equal(await bypass({ ...req, headers: { ...req.headers, upgrade: undefined } }), false)
    assert.equal(await bypass({ ...req, socket: { ...req.socket, remoteAddress: '192.0.2.1' } }), false)
    assert.equal(await bypass({ ...req, headers: { ...req.headers, 'x-forwarded-for': '192.0.2.1' } }), false)
    const preview = configure({ command: 'serve', mode: 'production', isPreview: true })
    assert.deepEqual(Object.keys(preview.server?.proxy ?? {}), ['/ws', '/api'])
  } finally {
    if (previous === undefined) delete process.env.DEMO_TOKEN
    else process.env.DEMO_TOKEN = previous
  }
})

test('hold-to-talk sends silence outside the press and ends the held turn on release', () => {
  const sent: Array<string | ArrayBuffer> = []
  const elements = new Map<string, { textContent: string; addEventListener: () => void; setAttribute: () => void }>()
  const context = createContext({
    document: {
      getElementById: (id: string) => {
        if (!elements.has(id)) elements.set(id, { textContent: '', addEventListener() {}, setAttribute() {} })
        return elements.get(id)
      },
    },
    window: { addEventListener() {} },
    WebSocket: { OPEN: 1 },
    ArrayBuffer,
    session: {
      pushToTalk: true, ready: true, pressed: false, sources: new Set(),
      floor: .005, peak: 0, noiseAt: 0,
      socket: { readyState: 1, send: (frame: string | ArrayBuffer) => sent.push(frame) },
    },
  })
  runInContext(readFileSync(new URL('../public/voice-check.js', import.meta.url), 'utf8'), context)
  runInContext(`
    const pcm = new ArrayBuffer(640)
    new DataView(pcm).setInt16(0, 4000, true)
    capture(session, { pcm, rms: .1 })
    setPressed(session, true)
    capture(session, { pcm, rms: .1 })
    setPressed(session, false)
    capture(session, { pcm, rms: .1 })
  `, context)
  const frames = sent.filter((frame) => typeof frame !== 'string')
  assert.deepEqual(frames.map((frame) => new DataView(frame).getInt16(0, true)), [0, 4000, 0])
  const events = sent.filter((frame) => typeof frame === 'string').map((frame) => JSON.parse(frame))
  assert.equal(events.filter((event) => event.type === 'speech_end').length, 1)
})

test('the first scheduled reply audio reports audible start on the browser clock', () => {
  const sent: string[] = []
  const element = () => ({ textContent: '', addEventListener() {}, setAttribute() {}, append() {} })
  const context = createContext({
    document: { getElementById: () => element(), createElement: () => element() },
    window: { addEventListener() {} },
    WebSocket: { OPEN: 1 },
    ArrayBuffer,
    DataView,
    session: {
      pushToTalk: false, pressed: false, sources: new Set(), playAt: 0, replyFrom: 0,
      socket: { readyState: 1, send: (frame: string) => sent.push(frame) },
      playback: {
        currentTime: 2, outputLatency: 0.024, destination: {},
        createBuffer: (_channels: number, length: number) => ({
          duration: length / 24000, getChannelData: () => new Float32Array(length),
        }),
        createBufferSource: () => ({ connect() {}, start() {} }),
      },
    },
  })
  runInContext(readFileSync(new URL('../public/voice-check.js', import.meta.url), 'utf8'), context)
  runInContext(`
    session.replyFrom = Date.now() - 900
    play(session, new ArrayBuffer(480))
    play(session, new ArrayBuffer(480))
  `, context)
  const started = sent.map((frame) => JSON.parse(frame)).filter((event) => event.type === 'audio.started')
  assert.equal(started.length, 1)
  assert.equal(typeof started[0].client_ts, 'number')
  assert.ok(started[0].client_ts - started[0].last_voiced_ts >= 900)
  assert.equal(started[0].output_latency_ms, 24)
})
