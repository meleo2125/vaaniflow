import { useEffect, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent, PointerEvent } from 'react'
import { Link } from 'react-router-dom'
import DraftCard from '../components/DraftCard'
import type { Approval, PlacedOrder } from '../components/DraftCard'
import { parseDraft } from '../draft'
import { connectTarget } from '../session'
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
  const [order, setOrder] = useState<PlacedOrder | null>(null)

  useEffect(() => () => {
    const ws = connection.current
    connection.current = null
    ws?.close()
    void voice.current?.stop()
    voice.current = null
  }, [])

  async function connect(next: Mode) {
    if (connection.current) return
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
    const target = connectTarget(import.meta.env.VITE_DEMO_TOKEN)
    const url = new URL(target.path, window.location.href)
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
    url.search = new URLSearchParams({ session_id: id, rep_id: REP, pack: PACK }).toString()
    let ws: WebSocket
    try {
      ws = new WebSocket(url, target.protocols)
    } catch {
      void client?.stop()
      setError('Couldn’t open the connection from this page.')
      return
    }
    client?.attach(ws)
    connection.current = ws
    voice.current = client
    setEntries([])
    setSessionId(id)
    setView(null)
    setApproval(null)
    setOrder(null)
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
        setOrder({ id: message.order_id, status: message.status })
        setEntries(current => [...current, {
          speaker: 'Order', text: `${message.order_id} · ${message.status}`,
        }])
      }
    }
    ws.onerror = () => {
      if (connection.current === ws) setError('Couldn’t connect. Check that the API is running and that demo access is set up for this device.')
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

  const chat = useRef<HTMLOListElement | null>(null)
  useEffect(() => { chat.current?.scrollTo({ top: chat.current.scrollHeight }) }, [entries])

  const live = phase !== 'disconnected'
  return (
    <section className="desk" data-live={live} aria-label="Order desk">
      <div className="stage" data-empty={!live && !view}>
        {!live && !view && (
          <div className="welcome">
            <img src="/logo-mark.svg" alt="" width="72" height="72" />
            <h1>Take an order by voice</h1>
            <p>Say what the retailer wants. VaaniFlow builds the voucher, checks credit and stock, and asks the owner only when it has to.</p>
            <button type="button" className="btn primary hero" onClick={() => void connect('voice')}>
              <MicIcon /> Start voice session
            </button>
            <button type="button" className="text-btn" onClick={() => void connect('typed')}>Type instead</button>
            <label className="check">
              <input type="checkbox" checked={holdToTalk} onChange={event => setHoldToTalk(event.target.checked)} />
              Hold-to-talk (for a noisy room)
            </label>
            <p className="hint">Voice works best with a headset.</p>
            {error && <p className="feedback" role="alert">{error}</p>}
          </div>
        )}
        {view && (
          <DraftCard draft={view} approval={approval} order={order} claim={claim} onDismissClaim={() => setClaim('')} />
        )}
        {!view && claim && (
          <p className="claim-flag" role="alert">
            <strong>Not confirmed.</strong> {claim}
            <button type="button" onClick={() => setClaim('')}>Dismiss</button>
          </p>
        )}
        {!view && live && (
          <div className="voucher-empty">
            <strong>Waiting for the first item</strong>
            <p>The voucher fills in as the rep speaks.</p>
          </div>
        )}
      </div>

      {live && (
        <aside className="side" aria-label="Conversation">
          <div className="side-head">
            <h2>Conversation</h2>
            <div className="rep-actions">
              <Link to={`/trace?session=${sessionId}`} target="_blank" rel="noreferrer">Open trace</Link>
            </div>
          </div>
          <ol className="chat" ref={chat} aria-label="Messages" aria-live="polite">
            {entries.length === 0 && <li className="chat-empty">Nothing said yet.</li>}
            {entries.map((entry, index) => (
              <li key={index} data-speaker={entry.speaker}><span>{entry.speaker}</span>{entry.text}</li>
            ))}
          </ol>
          <div className="dock">
            {mode === 'voice' ? (
              <div className="controls">
                <button type="button" className="icon-btn" onClick={disconnect} aria-label="End session" title="End session">
                  <CloseIcon />
                </button>
                {holdToTalk && phase !== 'connecting' ? (
                  <button type="button" className="mic talk" aria-pressed={pressed}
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
                    <MicIcon /> Hold to talk
                  </button>
                ) : (
                  <div className="mic" data-hearing={voiceStatus === 'Hearing you'} aria-hidden="true"><MicIcon /></div>
                )}
                <span aria-hidden="true" />
              </div>
            ) : (
              <form onSubmit={send}>
                <div className="field">
                  <label htmlFor="rep-message">Type an order or a reply</label>
                  <div className="message-form">
                    <button type="button" className="icon-btn" onClick={disconnect} aria-label="End session" title="End session">
                      <CloseIcon />
                    </button>
                    <input id="rep-message" value={draft} placeholder="Sharma ji 5 bag 10 kilo atta"
                      onChange={event => setDraft(event.target.value)} disabled={phase !== 'ready'} />
                    <button type="submit" className="btn primary" disabled={phase !== 'ready' || !draft.trim()}>Send</button>
                  </div>
                </div>
              </form>
            )}
            {mode === 'voice' && <p className="voice-status" role="status">{voiceStatus}</p>}
            {mode === 'voice' && firstAudio !== null && <p className="hint">First audio {firstAudio} ms after you stopped.</p>}
            {phase === 'connecting' && mode === 'typed' && <p className="feedback" role="status">Connecting…</p>}
            {phase === 'thinking' && mode === 'typed' && <p className="feedback" role="status">Waiting for a reply…</p>}
            {error && <p className="feedback" role="alert">{error}</p>}
          </div>
        </aside>
      )}
    </section>
  )
}

function CloseIcon() {
  return (
    <svg className="mic-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <path d="M6 6l12 12M18 6L6 18" />
    </svg>
  )
}

function MicIcon() {
  return (
    <svg className="mic-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="9" y="3" width="6" height="11" rx="3" />
      <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
    </svg>
  )
}
