import { useEffect, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent, PointerEvent } from 'react'
import { Link } from 'react-router-dom'
import DraftCard, { STAMPS } from '../components/DraftCard'
import JourneyStrip from '../components/JourneyStrip'
import type { Approval, PlacedOrder } from '../components/DraftCard'
import { parseDraft } from '../draft'
import { LanguageSelect, useI18n } from '../i18n'
import type { Key } from '../i18n/strings'
import { connectTarget } from '../session'
import { useDemoApproval, useJourney } from '../useSession'
import type { Draft } from '../draft'
import { VoiceClient } from '../voice/client'
import type { VoiceStatus } from '../voice/client'

type Phase = 'disconnected' | 'connecting' | 'ready' | 'thinking'
type Mode = 'typed' | 'voice'
type Entry = { who: 'you' | 'agent' | 'order'; text: string; orderId?: string; status?: string }
type Problem = { key: Key } | { text: string }
const PACK = 'distributor_orders'
const REP = 'R-01'

export default function Rep() {
  const connection = useRef<WebSocket | null>(null)
  const voice = useRef<VoiceClient | null>(null)
  const starting = useRef(false)
  const [phase, setPhase] = useState<Phase>('disconnected')
  const [mode, setMode] = useState<Mode>('typed')
  const [holdToTalk, setHoldToTalk] = useState(false)
  const { t, locale } = useI18n()
  // Once the owner holds an order, the rep's next draft is a new order. Late answers about the
  // old one must not change the voucher on screen.
  const handedOver = useRef(false)
  const currentApproval = useRef<string | null>(null)
  const retired = useRef(new Set<string>())
  const [voiceStatus, setVoiceStatus] = useState<VoiceStatus>('connecting')
  const [pressed, setPressed] = useState(false)
  const [firstAudio, setFirstAudio] = useState<number | null>(null)
  const [draft, setDraft] = useState('')
  const [entries, setEntries] = useState<Entry[]>([])
  const [error, setError] = useState<Problem | null>(null)
  const [sessionId, setSessionId] = useState('')
  const progress = useJourney(sessionId)
  const demoApproval = useDemoApproval()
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
    if (connection.current || starting.current) return
    starting.current = true
    try {
      await open(next)
    } finally {
      starting.current = false
    }
  }

  async function open(next: Mode) {
    setError(null)
    let client: VoiceClient | null = null
    if (next === 'voice') {
      try {
        client = await VoiceClient.open({ pushToTalk: holdToTalk, onStatus: setVoiceStatus })
      } catch {
        setError({ key: 'err.mic' })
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
      setError({ key: 'err.open' })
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
    handedOver.current = false
    currentApproval.current = null
    retired.current.clear()
    setFirstAudio(null)
    setPressed(false)
    setMode(next)
    setVoiceStatus('connecting')
    setPhase('connecting')
    // The gateway keys voice on this device name (see gateway.py).
    ws.onopen = () => ws.send(JSON.stringify({
      type: 'start', pack: PACK, rep_id: REP, device: next === 'voice' ? 'voice-preview' : 'browser', language: locale,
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
        if (handedOver.current) {
          if (currentApproval.current) retired.current.add(currentApproval.current)
          handedOver.current = false
          currentApproval.current = null
          setApproval(null)
          setOrder(null)
        }
        setView(parseDraft(message.draft))
      } else if (message.type === 'approval.update') {
        if (retired.current.has(message.approval_id)) return
        currentApproval.current = message.approval_id
        if (message.status === 'pending') handedOver.current = true
        setApproval({ id: message.approval_id, status: message.status })
      } else if (message.type === 'latency') {
        setFirstAudio(message.first_audio_ms)
      } else if (message.type === 'error') {
        // A false "order placed" claim stays on the draft card until the rep dismisses it.
        if (message.code === 'FALSE_COMPLETION_CLAIM') setClaim(message.message)
        else setError({ text: message.message })
        setPhase(current => current === 'thinking' ? 'ready' : current)
      } else if ((message.type === 'transcript.user' || message.type === 'transcript.agent') && message.final) {
        const who = message.type === 'transcript.user' ? 'you' : 'agent'
        setEntries(current => [...current, { who, text: message.text }])
      } else if (message.type === 'order.update') {
        // `earlier`: an answer about an order the rep has already moved on from.
        if (!message.earlier) setOrder({ id: message.order_id, status: message.status })
        setEntries(current => [...current, {
          who: 'order', text: '', orderId: message.order_id, status: message.status,
        }])
      }
    }
    ws.onerror = () => {
      if (connection.current === ws) setError({ key: 'err.connect' })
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
    setError(null)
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
  const statusText = (status: string) => (STAMPS[status] ? t(STAMPS[status].key) : status)
  const problem = error ? ('key' in error ? t(error.key) : error.text) : ''
  return (
    <section className="desk" data-live={live} aria-label="Order desk">
      <div className="stage" data-empty={!live && !view}>
        {!live && (
          <div className="welcome" data-after-order={view !== null}>
            <img src="/logo-mark.svg" alt="" width="72" height="72" />
            <h1>{t('welcome.title')}</h1>
            <p>{t('welcome.what')}</p>
            <p>{t('welcome.body')}</p>
            <div className="front-door">
              <strong>{t('welcome.try')}</strong>
              <ul>
                <li>“{t('welcome.ex1')}”</li>
                <li>“{t('welcome.ex2')}”</li>
                <li>“{t('welcome.ex3')}”</li>
              </ul>
            </div>
            <button type="button" className="btn primary hero" onClick={() => void connect('voice')}>
              <MicIcon /> {t('welcome.start')}
            </button>
            <button type="button" className="text-btn" onClick={() => void connect('typed')}>{t('welcome.type')}</button>
            <label className="check">
              <input type="checkbox" checked={holdToTalk} onChange={event => setHoldToTalk(event.target.checked)} />
              {t('welcome.hold')}
            </label>
            <p className="hint">{t('welcome.headset')}</p>
            <LanguageSelect />
            <p className="lang-note">{t('welcome.langNote')}</p>
            {problem && <p className="feedback" role="alert">{problem}</p>}
          </div>
        )}
        {view && (
          <DraftCard draft={view} approval={approval} order={order} claim={claim} onDismissClaim={() => setClaim('')} />
        )}
        {view && approval?.status === 'pending' && demoApproval && (
          <p className="hint">{t('approval.hint')} <Link to="/erp" target="_blank" rel="noreferrer">{t('approval.hintLink')}</Link>.</p>
        )}
        {!view && claim && (
          <p className="claim-flag" role="alert">
            <strong>{t('claim.notConfirmed')}</strong> {claim}
            <button type="button" onClick={() => setClaim('')}>{t('claim.dismiss')}</button>
          </p>
        )}
        {!view && live && (
          <div className="voucher-empty">
            <strong>{t('stage.waitingTitle')}</strong>
            <p>{t('stage.waitingBody')}</p>
          </div>
        )}
      </div>

      {live && (
        <aside className="side" aria-label={t('side.title')}>
          <div className="side-head">
            <h2>{t('side.title')}</h2>
            <div className="rep-actions">
              <Link to={`/trace?session=${sessionId}`} target="_blank" rel="noreferrer">{t('side.trace')}</Link>
            </div>
          </div>
          <JourneyStrip stages={progress.stages} title={t('journey.title')} compact />
          <ol className="chat" ref={chat} aria-label={t('side.messages')} aria-live="polite">
            {entries.length === 0 && <li className="chat-empty">{t('side.nothing')}</li>}
            {entries.map((entry, index) => (
              <li key={index} data-speaker={entry.who}><span>{t(`who.${entry.who}`)}</span>{entry.who === 'order' ? `${entry.orderId} · ${statusText(entry.status ?? '')}` : entry.text}</li>
            ))}
          </ol>
          <div className="dock">
            {mode === 'voice' ? (
              <div className="controls">
                <button type="button" className="icon-btn" onClick={disconnect} aria-label={t('side.end')} title={t('side.end')}>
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
                    <MicIcon /> {t('voice.hold')}
                  </button>
                ) : (
                  <div className="mic" data-hearing={voiceStatus === 'hearing'} aria-hidden="true"><MicIcon /></div>
                )}
                <span aria-hidden="true" />
              </div>
            ) : (
              <form onSubmit={send}>
                <div className="field">
                  <label htmlFor="rep-message">{t('typed.label')}</label>
                  <div className="message-form">
                    <button type="button" className="icon-btn" onClick={disconnect} aria-label={t('side.end')} title={t('side.end')}>
                      <CloseIcon />
                    </button>
                    <input id="rep-message" value={draft} placeholder={t('typed.placeholder')}
                      onChange={event => setDraft(event.target.value)} disabled={phase !== 'ready'} />
                    <button type="submit" className="btn primary" disabled={phase !== 'ready' || !draft.trim()}>{t('typed.send')}</button>
                  </div>
                </div>
              </form>
            )}
            {mode === 'voice' && <p className="voice-status" role="status">{t(`voice.${voiceStatus}`)}</p>}
            {mode === 'voice' && firstAudio !== null && <p className="hint">{t('voice.firstAudio', { ms: firstAudio })}</p>}
            {phase === 'connecting' && mode === 'typed' && <p className="feedback" role="status">{t('typed.connecting')}</p>}
            {phase === 'thinking' && mode === 'typed' && <p className="feedback" role="status">{t('typed.waiting')}</p>}
            {problem && <p className="feedback" role="alert">{problem}</p>}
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
