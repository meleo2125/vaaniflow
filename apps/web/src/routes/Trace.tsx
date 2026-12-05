import { collection, limit, orderBy, query, where } from 'firebase/firestore'
import { useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { clock } from '../format'
import { measureOrder, timeSaved } from '../roi'
import { buildStory } from '../story'
import type { Facts, Step, StepKind } from '../story'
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
          <dt>Spoken to booked</dt>
          <dd>{measured ? duration(measured.seconds) : 'Not yet'}</dd>
          <small>{measured ? `${measured.orderId}, from the rep’s first line to the engine booking it.` : 'Measured once an order is booked in this session.'}</small>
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

function Glance({ facts, events }: { facts: Facts; events: TraceEvent[] }) {
  const token = events.find((e) => e.name === 'model_first_token')
  const span = events.length > 1 ? relativeMs(events[events.length - 1], events[0]) : 0
  const figures: [number, string][] = [
    [facts.proposed, 'actions the AI proposed'],
    [facts.checks, 'rule checks by the engine'],
    [facts.approvals, 'owner approvals'],
    [facts.blocked, 'untrue claims stopped'],
  ]
  return (
    <section className="glance" aria-labelledby="glance-title">
      <h2 id="glance-title">How it went</h2>
      <p className="outcome">{facts.outcome ?? 'No order has been booked in this session yet.'}</p>
      <dl>
        {figures.map(([value, label]) => (
          <div key={label} data-on={value > 0 && label.startsWith('untrue')}>
            <dd className="num">{value}</dd>
            <dt>{label}</dt>
          </div>
        ))}
      </dl>
      <small>
        {token ? `Reply started ${(token.latencyMs / 1000).toFixed(1)} s after the rep stopped talking. ` : ''}
        {(span / 1000).toFixed(0)} s from first event to last.
      </small>
    </section>
  )
}

const GLYPHS: Record<StepKind, ReactNode> = {
  rep: <><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></>,
  agent: <path d="M4 5h16v10H9l-5 4z" />,
  check: <><path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z" /><path d="M8.5 12l2.5 2.5L16 9.5" /></>,
  lookup: <><circle cx="11" cy="11" r="6" /><path d="M20 20l-4.5-4.5" /></>,
  owner: <><circle cx="12" cy="8" r="4" /><path d="M4 21c0-4.5 3.5-7 8-7s8 2.5 8 7" /></>,
  booked: <><circle cx="12" cy="12" r="9" /><path d="M8 12.5l3 3 5-6" /></>,
  undo: <path d="M9 7L4 12l5 5M4 12h10a6 6 0 0 1 0 8h-3" />,
  notice: <><path d="M4 20l1.5-4A8 8 0 1 1 9 19z" /></>,
  alert: <><path d="M12 3l10 18H2z" /><path d="M12 10v5M12 18v.5" /></>,
}

function StoryFeed({ steps }: { steps: Step[] }) {
  return (
    <ol className="story" aria-label="What happened, in order">
      {steps.map((step) => (
        <li key={step.id} className="st" data-kind={step.kind} data-tone={step.tone}>
          <time className="st-time" dateTime={step.at.toISOString()} title={`${clock.format(step.at)} IST`}>
            {offset(step.offsetMs)}
          </time>
          <span className="st-mark" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
              {GLYPHS[step.kind]}
            </svg>
          </span>
          <div className="st-body">
            <strong>{step.title}</strong>
            {step.text && (step.quote ? <blockquote>{step.text}</blockquote> : <p>{step.text}</p>)}
            {step.ms !== undefined && step.ms >= 100 && <small className="num">took {step.ms} ms</small>}
          </div>
        </li>
      ))}
    </ol>
  )
}

function TechnicalLog({ events }: { events: TraceEvent[] }) {
  const slowest = Math.max(1, ...events.map((event) => event.latencyMs))
  return (
    <ol className="timeline" aria-label="Technical log">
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
  )
}

export default function Trace() {
  const [params] = useSearchParams()
  const [view, setView] = useState<'story' | 'log'>(params.get('view') === 'log' ? 'log' : 'story')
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
  const { steps, facts } = buildStory(events)

  return (
    <section className="trace" aria-labelledby="trace-title">
      <div className="page-heading">
        <div>
          <h1 id="trace-title">What happened</h1>
          <p className="subtitle">
            VaaniFlow hears the rep and proposes. The engine checks and books. The owner decides anything out of policy.
            Every step is recorded here.
          </p>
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
        <>
          <div className="seg" role="group" aria-label="View">
            <button type="button" aria-pressed={view === 'story'} onClick={() => setView('story')}>Story</button>
            <button type="button" aria-pressed={view === 'log'} onClick={() => setView('log')}>Technical log</button>
          </div>
          <div className="trace-grid">
            <div className="trace-side">
              <Glance facts={facts} events={events} />
              <RoiMeter events={events} />
            </div>
            <div>
              {view === 'story' ? (
                <>
                  <StoryFeed steps={steps} />
                  <p className="story-note">
                    The AI’s tool calls and the engine’s internal results are left out here. They are all in the Technical log.
                  </p>
                </>
              ) : (
                <TechnicalLog events={events} />
              )}
            </div>
          </div>
        </>
      )}
    </section>
  )
}
