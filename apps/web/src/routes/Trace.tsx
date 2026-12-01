import { collection, limit, orderBy, query, where } from 'firebase/firestore'
import { useSearchParams } from 'react-router-dom'
import { clock } from '../format'
import { describeEvent, parseTraceEvent, relativeMs } from '../trace'
import type { TraceEvent } from '../trace'
import { useQuery } from '../useQuery'

const newest = (id: string, data: Record<string, unknown>) =>
  typeof data.session_id === 'string' ? { id, sessionId: data.session_id } : null

function Chips({ events }: { events: TraceEvent[] }) {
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

  return (
    <section aria-labelledby="trace-title">
      <div className="page-heading">
        <h1 id="trace-title">Session trace</h1>
        {sessionId && <code className="session-id" title="Session">{sessionId.slice(0, 8)}</code>}
        {timeline.status === 'ready' && sessionId && (
          <span className="connection" data-live={!timeline.fromCache}>{timeline.fromCache ? 'Offline' : 'Live'}</span>
        )}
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
        <>
          <Chips events={events} />
          <div className="panel table-scroll" tabIndex={0} role="region" aria-label="Trace timeline">
            <table aria-labelledby="trace-title">
              <thead>
                <tr>
                  <th scope="col" className="amount">+ms</th>
                  <th scope="col">Time (IST)</th>
                  <th scope="col">Actor</th>
                  <th scope="col">Step</th>
                  <th scope="col">Detail</th>
                  <th scope="col" className="amount">ms</th>
                </tr>
              </thead>
              <tbody>
                {events.map((event) => (
                  <tr key={event.id} className="trace-row" data-kind={event.kind} data-status={event.status}
                    data-claim={event.name === 'claim_blocked'}>
                    <td className="amount">{relativeMs(event, events[0])}</td>
                    <td><time dateTime={event.ts.toISOString()}>{clock.format(event.ts)}</time></td>
                    <td><span className="actor" data-actor={event.actor}>{event.actor}</span></td>
                    <th scope="row">{event.kind} · {event.name}</th>
                    <td className="trace-detail">{describeEvent(event)}</td>
                    <td className="amount">{event.latencyMs}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  )
}
