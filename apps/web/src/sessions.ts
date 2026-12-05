import type { Order } from './orders.ts'

/** An order a visitor can replay on the trace page. */
export type OrderPick = {
  orderId: string
  sessionId: string
  customerId: string
  total: number
  status: Order['status']
  createdAt: Date
}

type Row = {
  id: string
  sessionId: unknown
  customerId: string
  total: number
  status: Order['status']
  createdAt: Date
}

/** History loaded with the seed is not something a rep did, so it has no story to replay. */
const SEED_SESSION = 'seed-history'

export function recentPicks(rows: Row[], limit = 6): OrderPick[] {
  return rows
    .filter((row): row is Row & { sessionId: string } =>
      typeof row.sessionId === 'string' && row.sessionId !== '' && row.sessionId !== SEED_SESSION)
    .sort((a, b) => b.createdAt.getTime() - a.createdAt.getTime())
    .slice(0, limit)
    .map((row) => ({
      orderId: row.id, sessionId: row.sessionId, customerId: row.customerId,
      total: row.total, status: row.status, createdAt: row.createdAt,
    }))
}

/** The session the page shows: the one asked for, else the newest order's, else the latest one. */
export function pickSession(requested: string, picks: OrderPick[], latest: string): string {
  return requested || picks[0]?.sessionId || latest
}
