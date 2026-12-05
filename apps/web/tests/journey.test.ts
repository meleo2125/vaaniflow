import assert from 'node:assert/strict'
import { test } from 'node:test'
import { journey } from '../src/journey.ts'
import { pickSession, recentPicks } from '../src/sessions.ts'
import type { TraceEvent } from '../src/trace.ts'

const BASE = Date.UTC(2026, 11, 5, 14, 0, 0)
let n = 0
const at = (
  seconds: number, kind: string, name: string, detail: Record<string, unknown> = {}, status = 'ok',
): TraceEvent => ({
  id: `j${n++}`, ts: new Date(BASE + seconds * 1000), kind, actor: 'rule', name, status, latencyMs: 0, detail,
})

const states = (events: TraceEvent[]) => journey(events).map((stage) => stage.state)
const heard = at(0, 'heard', 'transcript_final', { text: 'x' })
const clean = at(1, 'policy', 'validate_draft', { tier: 'T1', issues: [] })
const credit = at(1, 'policy', 'validate_draft', { tier: 'T2', issues: ['CREDIT_LIMIT_EXCEEDED'] })
const asked = at(2, 'human_gate', 'request_approval', { approval_id: 'AP-1' })
const approved = at(3, 'human_gate', 'approval_resolved', { approval_id: 'AP-1', status: 'approved', via: 'whatsapp' })

test('five stages, always in the same order', () => {
  assert.deepEqual(journey([]).map((s) => s.key), ['heard', 'checked', 'owner', 'booked', 'told'])
  assert.deepEqual(states([]), ['pending', 'pending', 'pending', 'pending', 'pending'])
})

test('a clean order skips the owner and books on the rep’s yes', () => {
  const stages = journey([heard, clean, at(4, 'commit', 'confirm_order', { order_id: 'A-7', status: 'confirmed' })])
  assert.deepEqual(stages.map((s) => s.state), ['done', 'done', 'skipped', 'done', 'pending'])
  assert.equal(stages[2].note, 'Not needed')
  assert.match(stages[3].note, /A-7/)
})

test('a credit breach waits for the owner', () => {
  const stages = journey([heard, credit, asked])
  assert.deepEqual(stages.map((s) => s.state), ['done', 'done', 'waiting', 'pending', 'pending'])
  assert.equal(stages[1].note, 'Needs the owner')
  assert.equal(stages[2].note, 'Waiting for the owner')
})

test('approved, booked and told reads as finished', () => {
  const stages = journey([
    heard, credit, asked, approved,
    at(4, 'commit', 'approval_commit', { order_id: 'A-9', code: 'OK' }),
    at(5, 'notify', 'wa_owner_receipt', { order_id: 'A-9' }),
    at(5, 'notify', 'wa_retailer', { order_id: 'A-9' }),
  ])
  assert.deepEqual(stages.map((s) => s.state), ['done', 'done', 'done', 'done', 'done'])
  assert.match(stages[2].note, /Approved/)
  assert.equal(stages[4].note, 'Owner and retailer')
})

test('a rejection or a timeout stops the journey at the owner', () => {
  const rejected = journey([heard, credit, asked,
    at(3, 'human_gate', 'approval_resolved', { approval_id: 'AP-1', status: 'rejected', via: 'erp' })])
  assert.equal(rejected[2].state, 'stopped')
  assert.equal(rejected[2].note, 'Rejected')
  const timedOut = journey([heard, credit, asked,
    at(3, 'human_gate', 'approval_resolved', { approval_id: 'AP-1', status: 'rejected', via: 'timeout' })])
  assert.equal(timedOut[2].note, 'No answer in time')
})

test('a blocked order stops at the check', () => {
  const stages = journey([heard, at(1, 'policy', 'validate_draft', { tier: 'T3', issues: ['STOCK_SHORT'] })])
  assert.equal(stages[1].state, 'stopped')
  assert.equal(stages[1].note, 'Blocked')
})

test('an order that could not be booked is a stop, and says so', () => {
  const stages = journey([heard, credit, asked, approved,
    at(4, 'commit', 'approval_commit', { order_id: 'A-9', code: 'INSUFFICIENT_STOCK' }, 'error')])
  assert.equal(stages[3].state, 'stopped')
  assert.equal(stages[3].note, 'Could not book')
})

test('an undone order keeps its booking and says it was undone', () => {
  const stages = journey([heard, credit, asked, approved,
    at(4, 'commit', 'approval_commit', { order_id: 'A-9', code: 'OK' }),
    at(9, 'commit', 'undo_order', { order_id: 'A-9', status: 'undone' })])
  assert.equal(stages[3].state, 'done')
  assert.match(stages[3].note, /undone/)
})

test('a failed WhatsApp message stops the last stage, and a half-sent one says who', () => {
  const book = at(4, 'commit', 'confirm_order', { order_id: 'A-1', status: 'confirmed' })
  const failed = journey([heard, clean, book, at(5, 'notify', 'wa_owner_receipt', {}, 'error')])
  assert.equal(failed[4].state, 'stopped')
  const half = journey([heard, clean, book,
    at(5, 'notify', 'wa_owner_receipt', {}), at(5, 'notify', 'wa_retailer', {}, 'error')])
  assert.equal(half[4].state, 'done')
  assert.equal(half[4].note, 'Owner only')
})

const row = (orderId: string, sessionId: unknown, minutes: number, status = 'confirmed') => ({
  id: orderId, sessionId, customerId: 'C-001', total: 100, status, createdAt: new Date(BASE - minutes * 60000),
})

test('the picker lists real orders, newest first, and leaves out seeded history', () => {
  const picks = recentPicks([
    row('A-1', 's-old', 60), row('A-2', 'seed-history', 1), row('A-3', 's-new', 5), row('A-4', undefined, 2),
  ])
  assert.deepEqual(picks.map((p) => p.orderId), ['A-3', 'A-1'])
})

test('the picker is capped', () => {
  const many = Array.from({ length: 20 }, (_, i) => row(`A-${i}`, `s${i}`, i))
  assert.equal(recentPicks(many, 6).length, 6)
})

test('the page opens on the session asked for, else the newest order, else the latest session', () => {
  const picks = recentPicks([row('A-1', 's1', 30), row('A-2', 's2', 5)])
  assert.equal(pickSession('s1', picks, 'latest'), 's1')
  assert.equal(pickSession('', picks, 'latest'), 's2')
  assert.equal(pickSession('', [], 'latest'), 'latest')
})
