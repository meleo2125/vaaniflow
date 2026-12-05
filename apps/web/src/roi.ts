import type { TraceEvent } from './trace.ts'

export type Measured = { orderId: string; seconds: number }

/**
 * Seconds from the rep's first finished line to the first order the engine confirmed, read from
 * the trace. Null when the session has no rep line or no confirmed order: nothing is estimated.
 */
export function measureOrder(events: TraceEvent[]): Measured | null {
  const spoke = events.find((event) => event.name === 'transcript_final')
  // A rep-confirmed order commits as `confirmed`; an approved one commits with code OK.
  const done = events.find(
    (event) => event.kind === 'commit' && typeof event.detail.order_id === 'string'
      && (event.detail.status === 'confirmed'
        || (event.name === 'approval_commit' && event.status !== 'error'
          && (event.detail.code === 'OK' || event.detail.code === 'IDEMPOTENT_REPLAY'))),
  )
  if (!spoke || !done) return null
  const seconds = Math.max(0, Math.round((done.ts.getTime() - spoke.ts.getTime()) / 1000))
  return { orderId: done.detail.order_id as string, seconds }
}

/** Seconds saved against an assumed manual time. Null when the assumption is not a usable number. */
export function timeSaved(assumedSeconds: number, measuredSeconds: number): number | null {
  if (!Number.isFinite(assumedSeconds) || assumedSeconds < 0) return null
  return Math.max(0, Math.round(assumedSeconds - measuredSeconds))
}
