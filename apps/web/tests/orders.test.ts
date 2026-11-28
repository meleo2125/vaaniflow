import assert from 'node:assert/strict'
import { test } from 'node:test'
import { parseOrder, orderStatusLabel } from '../src/orders.ts'

const createdAt = new Date('2026-11-27T13:45:00Z')
const fixture = {
  customer_id: 'C-001',
  status: 'confirmed',
  total: 8220,
  created_at: { toDate: () => createdAt },
}

test('reads the Firestore document ID and integer INR total', () => {
  assert.deepEqual(parseOrder('A-1000', fixture), {
    id: 'A-1000',
    customerId: 'C-001',
    status: 'confirmed',
    total: 8220,
    createdAt,
  })
})

test('skips malformed records without losing valid records in the same snapshot', () => {
  assert.equal(parseOrder('bad', { ...fixture, total: 10.25 }), null)
  assert.equal(parseOrder('bad', { ...fixture, total: '8220' }), null)
  assert.equal(parseOrder('bad', { ...fixture, created_at: null }), null)
  assert.equal(parseOrder('bad', { ...fixture, status: 'unknown' }), null)
})

test('formats workflow statuses for the Orders view', () => {
  assert.equal(orderStatusLabel('pending_approval'), 'Pending approval')
  assert.equal(orderStatusLabel('delivery_failed'), 'Delivery failed')
})
