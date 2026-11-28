import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'

type Phase = 'disconnected' | 'connecting' | 'ready' | 'thinking'
type Entry = { speaker: 'You' | 'VaaniFlow' | 'Order'; text: string }
const PACK = 'distributor_orders'
const REP = 'R-01'

export default function Rep() {
  const connection = useRef<WebSocket | null>(null)
  const [phase, setPhase] = useState<Phase>('disconnected')
  const [token, setToken] = useState('')
  const [draft, setDraft] = useState('')
  const [entries, setEntries] = useState<Entry[]>([])
  const [error, setError] = useState('')

  useEffect(() => () => {
    const ws = connection.current
    connection.current = null
    ws?.close()
  }, [])

  function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (connection.current || !token.trim()) return
    const url = new URL('/ws/rep', window.location.href)
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
    url.search = new URLSearchParams({
      session_id: crypto.randomUUID(), rep_id: REP, pack: PACK,
    }).toString()
    let ws: WebSocket
    try {
      ws = new WebSocket(url, ['vaaniflow', `vaaniflow.${token.trim()}`])
    } catch {
      setError('The demo token contains characters that cannot be sent.')
      return
    }
    connection.current = ws
    setToken('')
    setEntries([])
    setError('')
    setPhase('connecting')
    ws.onopen = () => ws.send(JSON.stringify({ type: 'start', pack: PACK, rep_id: REP, device: 'browser' }))
    ws.onmessage = (event: MessageEvent<string>) => {
      if (connection.current !== ws || typeof event.data !== 'string') return
      const message = JSON.parse(event.data)
      if (message.type === 'session.ready' || (message.type === 'state' && message.value === 'listening')) {
        setPhase('ready')
      } else if (message.type === 'state' && message.value === 'thinking') {
        setPhase('thinking')
      } else if (message.type === 'error') {
        setError(message.message)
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
      if (connection.current === ws) setError('Couldn’t connect. Check the demo token and local API.')
    }
    ws.onclose = () => {
      if (connection.current !== ws) return
      connection.current = null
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
    setPhase('disconnected')
  }

  return (
    <section aria-labelledby="rep-title">
      <div className="page-heading">
        <h1 id="rep-title">Field sales</h1>
        {phase !== 'disconnected' && <button className="rep-stop" onClick={disconnect}>End session</button>}
      </div>
      <div className="panel rep-panel">
        {entries.length > 0 && (
          <ol className="rep-conversation" aria-label="Conversation" aria-live="polite">
            {entries.map((entry, index) => (
              <li key={index}><strong>{entry.speaker}</strong><p>{entry.text}</p></li>
            ))}
          </ol>
        )}
        {phase === 'disconnected' ? (
          <form className="rep-form" onSubmit={connect}>
            <label htmlFor="rep-token">Demo access token</label>
            <div>
              <input id="rep-token" type="password" autoComplete="off" required value={token}
                onChange={event => setToken(event.target.value)} />
              <button type="submit">Start typed session</button>
            </div>
          </form>
        ) : (
          <form className="rep-form" onSubmit={send}>
            <label htmlFor="rep-message">Type an order or a reply</label>
            <div>
              <input id="rep-message" value={draft} placeholder="Sharma ji 5 bag 10 kilo atta"
                onChange={event => setDraft(event.target.value)} disabled={phase !== 'ready'} />
              <button type="submit" disabled={phase !== 'ready' || !draft.trim()}>Send</button>
            </div>
          </form>
        )}
        {phase === 'connecting' && <p className="rep-feedback" role="status">Connecting…</p>}
        {phase === 'thinking' && <p className="rep-feedback" role="status">Waiting for a reply…</p>}
        {error && <p className="rep-feedback" role="alert">{error}</p>}
      </div>
    </section>
  )
}
