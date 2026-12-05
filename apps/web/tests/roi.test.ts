import assert from 'node:assert/strict'
import { test } from 'node:test'
import { measureOrder, timeSaved } from '../src/roi.ts'
import type { TraceEvent } from '../src/trace.ts'

const at = (seconds: number, kind: string, name: string, detail: Record<string, unknown> = {}): TraceEvent => ({
  id: `${seconds}:${name}`,
  ts: new Date(Date.UTC(2026, 11, 5, 10, 0, 0) + seconds * 1000),
  kind, actor: 'agent', name, status: 'ok', latencyMs: 0, detail,
})

test('measures from the first rep line to the confirmed commit', () => {
  const events = [
    at(0, 'session', 'start'),
    at(2, 'voice', 'transcript_final', { text: 'Sharma ji 5 bag atta' }),
    at(9, 'commit', 'confirm_order', { order_id: 'A-1043', status: 'confirmed' }),
  ]
  assert.deepEqual(measureOrder(events), { orderId: 'A-1043', seconds: 7 })
})

test('a held order is not a finished one', () => {
  const events = [
    at(1, 'voice', 'transcript_final', { text: 'order' }),
    at(5, 'commit', 'confirm_order', { order_id: 'A-1044', status: 'pending_approval' }),
  ]
  assert.equal(measureOrder(events), null)
})

test('an undone order does not count, and no rep line means no measurement', () => {
  assert.equal(measureOrder([at(5, 'commit', 'undo_order', { order_id: 'A-1', status: 'undone' })]), null)
  assert.equal(measureOrder([]), null)
})

test('time saved is the assumed manual time minus the measured time, never negative', () => {
  assert.equal(timeSaved(180, 7), 173)
  assert.equal(timeSaved(5, 7), 0)
  assert.equal(timeSaved(Number.NaN, 7), null)
  assert.equal(timeSaved(-4, 7), null)
})
