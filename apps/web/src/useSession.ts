import { collection, limit, orderBy, query, where } from 'firebase/firestore'
import { useEffect, useState } from 'react'
import { webConfig } from './firestore'
import { journey } from './journey'
import { recentPicks } from './sessions'
import type { OrderPick } from './sessions'
import { toDate } from './records'
import { parseTraceEvent } from './trace'
import type { TraceEvent } from './trace'
import { useQuery } from './useQuery'

const ORDER_STATUSES = new Set(['pending_approval', 'confirmed', 'rejected', 'undone', 'delivered', 'delivery_failed'])

function parseRow(id: string, data: Record<string, unknown>) {
  const createdAt = toDate(data.created_at)
  if (!createdAt || typeof data.customer_id !== 'string' || typeof data.total !== 'number'
    || typeof data.status !== 'string' || !ORDER_STATUSES.has(data.status)) return null
  return {
    id, sessionId: data.session_id, customerId: data.customer_id, total: data.total,
    status: data.status as OrderPick['status'], createdAt,
  }
}

/** The newest orders a rep placed, ready to replay. */
export function usePicks(): { ready: boolean; picks: OrderPick[] } {
  const rows = useQuery('picks', (db) => query(collection(db, 'orders'), orderBy('created_at', 'desc'), limit(30)), parseRow)
  return rows.status === 'ready' ? { ready: true, picks: recentPicks(rows.rows) } : { ready: false, picks: [] }
}

/** The session of the newest event, whatever it was. */
export function useLatestSession(): string {
  const latest = useQuery(
    'latest',
    (db) => query(collection(db, 'trace_events'), orderBy('ts', 'desc'), limit(1)),
    (id, data) => (typeof data.session_id === 'string' ? { id, sessionId: data.session_id } : null),
  )
  return latest.status === 'ready' ? (latest.rows[0]?.sessionId ?? '') : ''
}

/** Every event of one session, live. */
export function useSessionEvents(sessionId: string): { events: TraceEvent[]; status: 'loading' | 'ready' | 'error'; fromCache: boolean } {
  const timeline = useQuery(
    `session:${sessionId}`,
    (db) => query(collection(db, 'trace_events'), where('session_id', '==', sessionId || '-'), orderBy('ts', 'asc')),
    parseTraceEvent,
  )
  if (timeline.status !== 'ready') return { events: [], status: timeline.status, fromCache: false }
  return { events: sessionId ? timeline.rows : [], status: 'ready', fromCache: timeline.fromCache }
}

export function useJourney(sessionId: string) {
  const { events, status } = useSessionEvents(sessionId)
  return { stages: journey(events), events, status }
}

/** True on a demo deployment, where a visitor may approve on the DistroOS screen. */
export function useDemoApproval(): boolean {
  const [demo, setDemo] = useState(false)
  useEffect(() => {
    let alive = true
    void webConfig().then((config) => {
      const flag = config && typeof config === 'object' ? (config as Record<string, unknown>).demoApproval : undefined
      if (alive) setDemo(flag === 'true')
    })
    return () => { alive = false }
  }, [])
  return demo
}
