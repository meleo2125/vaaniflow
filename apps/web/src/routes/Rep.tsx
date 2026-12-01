import { useEffect, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent, PointerEvent } from 'react'
import { Link } from 'react-router-dom'
import DraftCard from '../components/DraftCard'
import type { Approval } from '../components/DraftCard'
import { parseDraft } from '../draft'
import type { Draft } from '../draft'
import { VoiceClient } from '../voice/client'

type Phase = 'disconnected' | 'connecting' | 'ready' | 'thinking'
type Mode = 'typed' | 'voice'
type Entry = { speaker: 'You' | 'VaaniFlow' | 'Order'; text: string }
const PACK = 'distributor_orders'
const REP = 'R-01'

export default function Rep() {
  const connection = useRef<WebSocket | null>(null)
  const voice = useRef<VoiceClient | null>(null)
  const [phase, setPhase] = useState<Phase>('disconnected')
  const [mode, setMode] = useState<Mode>('typed')
  const [token, setToken] = useState('')
  const [holdToTalk, setHoldToTalk] = useState(false)
  const [voiceStatus, setVoiceStatus] = useState('')
  const [pressed, setPressed] = useState(false)
  const [firstAudio, setFirstAudio] = useState<number | null>(null)
  const [draft, setDraft] = useState('')
  const [entries, setEntries] = useState<Entry[]>([])
  const [error, setError] = useState('')
  const [sessionId, setSessionId] = useState('')
  const [view, setView] = useState<Draft | null>(null)
  const [approval, setApproval] = useState<Approval | null>(null)
  const [claim, setClaim] = useState('')

  useEffect(() => () => {
    const ws = connection.current
    connection.current = null
    ws?.close()
    void voice.current?.stop()
    voice.current = null
  }, [])

  async function connect(next: Mode) {
    if (connection.current || !token.trim()) return
    setError('')
    let client: VoiceClient | null = null
    if (next === 'voice') {
      try {
        client = await VoiceClient.open({ pushToTalk: holdToTalk, onStatus: setVoiceStatus })
      } catch {
        setError('Couldn’t start the microphone. Allow microphone access for this page and try again.')
        return
      }
    }
    const id = crypto.randomUUID()
    const url = new URL('/ws/rep', window.location.href)
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
    url.search = new URLSearchParams({ session_id: id, rep_id: REP, pack: PACK }).toString()
    let ws: WebSocket
    try {
      ws = new WebSocket(url, ['vaaniflow', `vaaniflow.${token.trim()}`])
    } catch {
      void client?.stop()
      setError('The demo token contains characters that cannot be sent.')
      return
    }
    client?.attach(ws)
    connection.current = ws
    voice.current = client
    setToken('')
    setEntries([])
    setSessionId(id)
    setView(null)
    setApproval(null)
    setClaim('')
    setFirstAudio(null)
    setPressed(false)
    setMode(next)
    setVoiceStatus('Connecting')
    setPhase('connecting')
    // The gateway keys voice on this device name (see gateway.py).
    ws.onopen = () => ws.send(JSON.stringify({
      type: 'start', pack: PACK, rep_id: REP, device: next === 'voice' ? 'voice-preview' : 'browser',
    }))
    ws.onmessage = (event: MessageEvent<string | ArrayBuffer>) => {
      if (connection.current !== ws) return
      if (typeof event.data !== 'string') {
        voice.current?.handleAudio(event.data)
        return
      }
      const message = JSON.parse(event.data)
      voice.current?.handleEvent(message)
      if (message.type === 'session.ready' || (message.type === 'state' && message.value === 'listening')) {
        setPhase('ready')
      } else if (message.type === 'state' && message.value === 'thinking') {
        setPhase('thinking')
      } else if (message.type === 'draft.update') {
        setView(parseDraft(message.draft))
      } else if (message.type === 'approval.update') {
        setApproval({ id: message.approval_id, status: message.status })
      } else if (message.type === 'latency') {
        setFirstAudio(message.first_audio_ms)
      } else if (message.type === 'error') {
        // A false "order placed" claim stays on the draft card until the rep dismisses it.
        if (message.code === 'FALSE_COMPLETION_CLAIM') setClaim(message.message)
        else setError(message.message)
        setPhase(current => current === 'thinking' ? 'ready' : current)
      } else if ((message.type === 'transcript.user' || message.type === 'transcript.agent') && message.final) {
        const speaker = message.type === 'transcript.user' ? 'You' : 'VaaniFlow'
        setEntries(current => [...current, { speaker, text: message.text }])
      } else if (message.type === 'order.update') {
        setEntries(current => [...current, {
          speaker: 'Order', text: `${message.order_id} · ${message.status}`,
        }])
      }
    }
    ws.onerror = () => {
      if (connection.current === ws) setError('Couldn’t connect. Check the demo token and the API.')
    }
    ws.onclose = () => {
      if (connection.current !== ws) return
      connection.current = null
      void voice.current?.stop()
      voice.current = null
      setPhase('disconnected')
    }
  }

  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = draft.trim()
    const ws = connection.current
    if (!text || phase !== 'ready' || ws?.readyState !== WebSocket.OPEN) return
    ws.send(JSON.stringify({ type: 'text', text }))
    setDraft('')
    setError('')
    setPhase('thinking')
  }

  function disconnect() {
    const ws = connection.current
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'stop' }))
    connection.current = null
    ws?.close()
    void voice.current?.stop()
    voice.current = null
    setPhase('disconnected')
  }

  function hold(down: boolean) {
    voice.current?.setPressed(down)
    setPressed(down)
  }

  function holdKey(event: KeyboardEvent<HTMLButtonElement>, down: boolean) {
    if (![' ', 'Enter'].includes(event.key)) return
    event.preventDefault()
    if (!event.repeat) hold(down)
  }

  const live = phase !== 'disconnected'
  return (
    <section aria-labelledby="rep-title">
      <div className="page-heading">
        <h1 id="rep-title">Field sales</h1>
        {live && (
          <div className="rep-actions">
            <Link to={`/trace?session=${sessionId}`} target="_blank" rel="noreferrer">Open trace</Link>
            <button className="rep-stop" onClick={disconnect}>End session</button>
          </div>
        )}
      </div>
      <div className="panel rep-panel">
        {view && (
          <DraftCard draft={view} approval={approval} claim={claim} onDismissClaim={() => setClaim('')} />
        )}
        {!view && claim && (
          <p className="claim-flag" role="alert">
            <strong>Not confirmed.</strong> {claim}
            <button type="button" onClick={() => setClaim('')}>Dismiss</button>
          </p>
        )}
        {entries.length > 0 && (
          <ol className="rep-conversation" aria-label="Conversation" aria-live="polite">
            {entries.map((entry, index) => (
              <li key={index}><strong>{entry.speaker}</strong><p>{entry.text}</p></li>
            ))}
          </ol>
        )}
        {!live && (
          <form className="rep-form" onSubmit={(event) => { event.preventDefault(); void connect('typed') }}>
            <label htmlFor="rep-token">Demo access token</label>
            <div>
              <input id="rep-token" type="password" autoComplete="off" required value={token}
                onChange={event => setToken(event.target.value)} />
              <button type="button" className="rep-voice" disabled={!token.trim()} onClick={() => void connect('voice')}>
                Start voice session
              </button>
              <button type="submit" className="rep-typed">Start typed session</button>
            </div>
            <label className="rep-option">
              <input type="checkbox" checked={holdToTalk} onChange={event => setHoldToTalk(event.target.checked)} />
              Hold-to-talk (for a noisy room)
            </label>
            <p className="rep-hint">Voice works best with a headset.</p>
          </form>
        )}
        {live && mode === 'typed' && (
          <form className="rep-form" onSubmit={send}>
            <label htmlFor="rep-message">Type an order or a reply</label>
            <div>
              <input id="rep-message" value={draft} placeholder="Sharma ji 5 bag 10 kilo atta"
                onChange={event => setDraft(event.target.value)} disabled={phase !== 'ready'} />
              <button type="submit" disabled={phase !== 'ready' || !draft.trim()}>Send</button>
            </div>
          </form>
        )}
        {live && mode === 'voice' && (
          <div className="rep-voice-panel">
            <p className="voice-status" role="status" data-hearing={voiceStatus === 'Hearing you'}>{voiceStatus}</p>
            {holdToTalk && phase !== 'connecting' && (
              <button type="button" className="rep-talk" aria-pressed={pressed}
                onPointerDown={(event: PointerEvent<HTMLButtonElement>) => {
                  if (event.button !== 0) return
                  event.currentTarget.setPointerCapture(event.pointerId)
                  hold(true)
                }}
                onPointerUp={() => hold(false)}
                onPointerCancel={() => hold(false)}
                onLostPointerCapture={() => hold(false)}
                onBlur={() => hold(false)}
                onKeyDown={(event) => holdKey(event, true)}
                onKeyUp={(event) => holdKey(event, false)}>
                Hold to talk
              </button>
            )}
            {firstAudio !== null && <p className="rep-hint">Last reply: first audio {firstAudio} ms after you stopped.</p>}
          </div>
        )}
        {phase === 'connecting' && <p className="rep-feedback" role="status">Connecting…</p>}
        {phase === 'thinking' && mode === 'typed' && <p className="rep-feedback" role="status">Waiting for a reply…</p>}
        {error && <p className="rep-feedback" role="alert">{error}</p>}
      </div>
    </section>
  )
}
