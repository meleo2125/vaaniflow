import { collection, limit, orderBy, query, where } from 'firebase/firestore'
import { useState } from 'react'
import type { CSSProperties } from 'react'
import { useSearchParams } from 'react-router-dom'
import { clock } from '../format'
import { measureOrder, timeSaved } from '../roi'
import { describeEvent, parseTraceEvent, relativeMs } from '../trace'
import type { TraceEvent } from '../trace'
import { useQuery } from '../useQuery'

const newest = (id: string, data: Record<string, unknown>) =>
  typeof data.session_id === 'string' ? { id, sessionId: data.session_id } : null

const duration = (seconds: number) => (seconds >= 60 ? `${Math.floor(seconds / 60)} min ${seconds % 60} s` : `${seconds} s`)
const offset = (ms: number) => `+${(ms / 1000).toFixed(1)} s`

/** What this session measurably did. The manual time is the viewer's own assumption, not a measurement. */
function RoiMeter({ events }: { events: TraceEvent[] }) {
  const [manual, setManual] = useState(180)
  const measured = measureOrder(events)
  const saved = measured ? timeSaved(manual, measured.seconds) : null
  return (
    <section className="roi" aria-labelledby="roi-title">
      <h2 id="roi-title">Time per order</h2>
      <dl>
        <div>
          <dt>Spoken to confirmed</dt>
          <dd>{measured ? duration(measured.seconds) : 'Not yet'}</dd>
          <small>{measured ? `${measured.orderId}, from the rep’s first line to the engine’s commit.` : 'Measured once an order is confirmed in this session.'}</small>
        </div>
        <div>
          <dt><label htmlFor="manual-seconds">Typed into an ERP by hand (seconds)</label></dt>
          <dd><input id="manual-seconds" type="number" inputMode="numeric" min={0} step={10} value={Number.isNaN(manual) ? '' : manual}
            onChange={(event) => setManual(event.target.valueAsNumber)} /></dd>
          <small>Your assumption, not measured. Change it to match your own team.</small>
        </div>
        <div className="saved">
          <dt>Time saved on this order</dt>
          <dd>{saved === null ? '—' : duration(saved)}</dd>
          <small>Assumed manual time minus the measured time.</small>
        </div>
      </dl>
    </section>
  )
}

function Summary({ events }: { events: TraceEvent[] }) {
  const gates = events.filter((e) => e.kind === 'human_gate').length
  const blocked = events.filter((e) => e.name === 'claim_blocked').length
  const tools = events.filter((e) => e.kind === 'tool_call').length
  const token = events.find((e) => e.name === 'model_first_token')
  const span = events.length > 1 ? relativeMs(events[events.length - 1], events[0]) : 0
  return (
    <ul className="trace-chips" aria-label="Session summary">
      <li>{events.length} events</li>
      <li>{tools} tool calls</li>
      <li data-on={gates > 0}>{gates} human gate{gates === 1 ? '' : 's'}</li>
      <li data-on={blocked > 0} data-bad="true">{blocked} blocked claim{blocked === 1 ? '' : 's'}</li>
      {token && <li>First token {token.latencyMs} ms after speech end</li>}
      <li>{(span / 1000).toFixed(1)} s span</li>
    </ul>
  )
}

export default function Trace() {
  const [params] = useSearchParams()
  const chosen = params.get('session') ?? ''
  const latest = useQuery(
    chosen ? 'skip' : 'latest',
    (db) => query(collection(db, 'trace_events'), orderBy('ts', 'desc'), limit(1)),
    newest,
  )
  const sessionId = chosen || (latest.status === 'ready' ? (latest.rows[0]?.sessionId ?? '') : '')
  const timeline = useQuery(
    `session:${sessionId}`,
    (db) => query(collection(db, 'trace_events'), where('session_id', '==', sessionId || '-'), orderBy('ts', 'asc')),
    parseTraceEvent,
  )
  const events = timeline.status === 'ready' && sessionId ? timeline.rows : []
  const slowest = Math.max(1, ...events.map((event) => event.latencyMs))

  return (
    <section className="trace" aria-labelledby="trace-title">
      <div className="page-heading">
        <div>
          <h1 id="trace-title">Session trace</h1>
          <p className="subtitle">Every step the agent and the engine took. If it is not here, it did not happen.</p>
        </div>
        <div className="rep-actions">
          {sessionId && <code className="session-id" title="Session">{sessionId.slice(0, 8)}</code>}
          {timeline.status === 'ready' && sessionId && (
            <span className="connection" data-live={!timeline.fromCache}>{timeline.fromCache ? 'Offline' : 'Live'}</span>
          )}
        </div>
      </div>
      {!chosen && latest.status === 'loading' && <p className="panel notice" role="status">Connecting to Firestore…</p>}
      {(latest.status === 'error' || timeline.status === 'error') && (
        <p className="panel notice" role="alert">Couldn’t load trace events from Firestore.</p>
      )}
      {!sessionId && latest.status === 'ready' && <p className="panel notice">No sessions yet. Start one on Rep.</p>}
      {sessionId && timeline.status === 'ready' && events.length === 0 && (
        <p className="panel notice">No events for this session yet.</p>
      )}
      {events.length > 0 && (
        <div className="trace-grid">
          <div className="trace-side">
            <RoiMeter events={events} />
            <Summary events={events} />
          </div>
          <ol className="timeline" aria-label="Trace timeline">
            {events.map((event) => (
              <li key={event.id} className="tl" data-kind={event.kind} data-status={event.status} data-actor={event.actor}
                data-claim={event.name === 'claim_blocked'}>
                <time className="tl-time" dateTime={event.ts.toISOString()} title={`${clock.format(event.ts)} IST`}>
                  {offset(relativeMs(event, events[0]))}
                </time>
                <span className="tl-dot" aria-hidden="true" />
                <div className="tl-body">
                  <div className="tl-top">
                    <strong>{event.kind} · {event.name}</strong>
                    <span className="actor" data-actor={event.actor}>{event.actor}</span>
                  </div>
                  {describeEvent(event) && <p>{describeEvent(event)}</p>}
                  {event.latencyMs > 0 && (
                    <div className="tl-latency">
                      <span className="bar" aria-hidden="true"><i style={{ '--w': `${Math.max(4, Math.round((event.latencyMs / slowest) * 100))}%` } as CSSProperties} /></span>
                      <small className="num">{event.latencyMs} ms</small>
                    </div>
                  )}
                </div>
              </li>
            ))}
          </ol>
        </div>
      )}
    </section>
  )
}
