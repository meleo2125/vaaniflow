import { collection, query } from 'firebase/firestore'
import { useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import JourneyStrip from '../components/JourneyStrip'
import { clock, money } from '../format'
import { journey } from '../journey'
import { parseCustomer } from '../records'
import { measureOrder, timeSaved } from '../roi'
import { orderStatusLabel } from '../orders'
import type { OrderPick } from '../sessions'
import { pickSession } from '../sessions'
import { buildStory } from '../story'
import type { Facts, Step, StepKind } from '../story'
import { describeEvent, relativeMs } from '../trace'
import type { TraceEvent } from '../trace'
import { useQuery } from '../useQuery'
import { useLatestSession, usePicks, useSessionEvents } from '../useSession'

const duration = (seconds: number) => (seconds >= 60 ? `${Math.floor(seconds / 60)} min ${seconds % 60} s` : `${seconds} s`)
const offset = (ms: number) => `+${(ms / 1000).toFixed(1)} s`

/** Which order to replay. Real orders only, newest first, named the way a rep would say them. */
function OrderPicker({ picks, current, names }: { picks: OrderPick[]; current: string; names: Map<string, string> }) {
  if (picks.length === 0) return null
  return (
    <nav className="picker" aria-label="Pick an order to replay">
      {picks.map((pick) => (
        <Link key={pick.orderId} to={`/trace?session=${pick.sessionId}`} aria-current={pick.sessionId === current ? 'true' : undefined}>
          <strong>{pick.orderId} · {names.get(pick.customerId) ?? pick.customerId}</strong>
          <span>{money.format(pick.total)} · {orderStatusLabel(pick.status)}</span>
        </Link>
      ))}
    </nav>
  )
}

function Roles() {
  return (
    <section className="roles" aria-labelledby="roles-title">
      <h2 id="roles-title">Who does what</h2>
      <dl>
        <div><dt>VaaniFlow (the AI)</dt><dd>Hears the rep and proposes the order. It never writes to the records.</dd></div>
        <div><dt>The engine (our rules)</dt><dd>Checks stock, price and credit, and is the only thing that books.</dd></div>
        <div><dt>The owner (a person)</dt><dd>Decides anything outside the rules, on WhatsApp or in the back office.</dd></div>
      </dl>
    </section>
  )
}

/** What this session measurably did. The manual time is the viewer's own assumption, not a measurement. */
function TimeCompare({ events }: { events: TraceEvent[] }) {
  const [manual, setManual] = useState(180)
  const measured = measureOrder(events)
  if (!measured) return null
  const saved = timeSaved(manual, measured.seconds)
  return (
    <section className="timecmp" aria-labelledby="time-title">
      <h2 id="time-title">Time</h2>
      <p className="timecmp-big">{duration(measured.seconds)}</p>
      <p>from the rep’s first word to {measured.orderId} booked.
        {saved !== null && <> Typing it into an ERP by hand takes about {duration(manual)}, so this saved {duration(saved)}.</>}</p>
      <details>
        <summary>Change the by-hand time</summary>
        <label htmlFor="manual-seconds">Seconds to type one order by hand (your assumption, not measured)</label>
        <input id="manual-seconds" type="number" inputMode="numeric" min={0} step={10} value={Number.isNaN(manual) ? '' : manual}
          onChange={(event) => setManual(event.target.valueAsNumber)} />
      </details>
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

function Counts({ facts, events }: { facts: Facts; events: TraceEvent[] }) {
  const token = events.find((e) => e.name === 'model_first_token')
  const span = events.length > 1 ? relativeMs(events[events.length - 1], events[0]) : 0
  return (
    <ul className="trace-chips" aria-label="Session counts">
      <li>{events.length} events</li>
      <li>{facts.proposed} actions proposed by the AI</li>
      <li>{facts.checks} rule checks</li>
      <li data-on={facts.approvals > 0}>{facts.approvals} owner approval{facts.approvals === 1 ? '' : 's'}</li>
      <li data-on={facts.blocked > 0} data-bad="true">{facts.blocked} untrue claim{facts.blocked === 1 ? '' : 's'} stopped</li>
      {token && <li>First token {token.latencyMs} ms after speech end</li>}
      <li>{(span / 1000).toFixed(1)} s span</li>
    </ul>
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
  const { ready, picks } = usePicks()
  const latest = useLatestSession()
  const customers = useQuery('customers', (db) => query(collection(db, 'customers')), parseCustomer)
  const names = new Map(customers.status === 'ready' ? customers.rows.map((c) => [c.id, c.name]) : [])

  const sessionId = chosen || (ready ? pickSession('', picks, latest) : '')
  const timeline = useSessionEvents(sessionId)
  const { events } = timeline
  const { steps, facts } = buildStory(events)
  const spoke = events.some((event) => event.name === 'transcript_final')

  return (
    <section className="trace" aria-labelledby="trace-title">
      <div className="page-heading">
        <div>
          <h1 id="trace-title">What happened</h1>
          <p className="subtitle">
            A rep says an order out loud. Here is everything that happened to it, step by step, until it was booked and
            everyone was told.
          </p>
        </div>
        <div className="rep-actions">
          {timeline.status === 'ready' && sessionId && (
            <span className="connection" data-live={!timeline.fromCache}>{timeline.fromCache ? 'Offline' : 'Live'}</span>
          )}
        </div>
      </div>

      <OrderPicker picks={picks} current={sessionId} names={names} />

      {timeline.status === 'error' && <p className="panel notice" role="alert">Couldn’t load the trace from Firestore.</p>}
      {(!ready || (sessionId && timeline.status === 'loading')) && <p className="panel notice" role="status">Connecting to Firestore…</p>}

      {ready && timeline.status === 'ready' && !spoke && (
        <div className="empty-state">
          <h2>{sessionId ? 'Nothing to replay in this session yet' : 'No orders yet'}</h2>
          <p>Say an order on the Rep screen and every step shows up here within a second.</p>
          <div className="empty-actions">
            <Link className="btn primary" to="/rep">Open the Rep app</Link>
            {picks.length > 0 && <Link className="btn" to={`/trace?session=${picks[0].sessionId}`}>See the last order</Link>}
          </div>
        </div>
      )}

      {spoke && (
        <>
          <section className="outcome-card" aria-labelledby="hero-title">
            <h2 id="hero-title">{facts.outcome ?? 'This order is still in progress.'}</h2>
            <JourneyStrip stages={journey(events)} />
          </section>
          <div className="seg" role="group" aria-label="View">
            <button type="button" aria-pressed={view === 'story'} onClick={() => setView('story')}>Story</button>
            <button type="button" aria-pressed={view === 'log'} onClick={() => setView('log')}>Technical log</button>
          </div>
          <div className="trace-grid">
            <div className="trace-side">
              <Roles />
              <TimeCompare events={events} />
            </div>
            <div>
              {view === 'story' ? (
                <>
                  <StoryFeed steps={steps} />
                  <p className="story-note">The AI’s tool calls and the engine’s internal results are left out here. They are all in the Technical log.</p>
                </>
              ) : (
                <>
                  <Counts facts={facts} events={events} />
                  <TechnicalLog events={events} />
                </>
              )}
            </div>
          </div>
        </>
      )}
    </section>
  )
}
