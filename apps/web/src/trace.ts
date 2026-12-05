import { toDate } from './records.ts'

export type TraceEvent = {
  id: string
  ts: Date
  kind: string
  actor: string
  name: string
  status: string
  latencyMs: number
  detail: Record<string, unknown>
}

const isText = (value: unknown): value is string => typeof value === 'string' && value !== ''

export function parseTraceEvent(id: string, data: Record<string, unknown>): TraceEvent | null {
  const ts = toDate(data.ts)
  if (!ts || !isText(data.kind) || !isText(data.actor) || !isText(data.name) || !isText(data.status)) {
    return null
  }
  const detail = data.detail && typeof data.detail === 'object' && !Array.isArray(data.detail)
    ? (data.detail as Record<string, unknown>)
    : {}
  const latency = typeof data.latency_ms === 'number' && Number.isFinite(data.latency_ms) ? data.latency_ms : 0
  return {
    id, ts, kind: data.kind, actor: data.actor, name: data.name, status: data.status,
    latencyMs: Math.round(latency), detail,
  }
}

export function relativeMs(event: TraceEvent, first: TraceEvent): number {
  return event.ts.getTime() - first.ts.getTime()
}

const FACTS = ['code', 'tier', 'order_id', 'approval_id', 'decision', 'via', 'status'] as const

/** One short line of what matters in an event, without the raw JSON. */
export function describeEvent(event: TraceEvent): string {
  const { detail } = event
  if (typeof detail.text === 'string') {
    if (event.name === 'transcript_final') return `Rep: "${detail.text}"`
    if (event.name === 'agent_text') return `Agent: "${detail.text}"`
  }
  if (event.name === 'claim_blocked') return `${detail.kind} claim blocked: "${detail.phrase}"`
  if (event.kind === 'tool_call' && detail.args && typeof detail.args === 'object') {
    const args = JSON.stringify(detail.args)
    return args.length > 90 ? `${args.slice(0, 87)}...` : args
  }
  return FACTS
    .map((key) => detail[key])
    .filter((value): value is string | number => typeof value === 'string' || typeof value === 'number')
    .join(' · ')
}
