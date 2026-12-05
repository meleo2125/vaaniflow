import assert from 'node:assert/strict'
import { test } from 'node:test'
import { parseApproval, parseCustomer, parseSku } from '../src/records.ts'
import { parseDraft } from '../src/draft.ts'
import { describeEvent, parseTraceEvent, relativeMs } from '../src/trace.ts'

const at = (iso: string) => ({ toDate: () => new Date(iso) })

test('an approval keeps its id, reason, status and time', () => {
  const approval = parseApproval('AP-0007', {
    order_id: 'A-1043', customer_id: 'C-001', reason_code: 'CREDIT_LIMIT',
    status: 'pending', sent_via: 'whatsapp', created_at: at('2026-12-01T12:00:00Z'),
  })
  assert.equal(approval?.id, 'AP-0007')
  assert.equal(approval?.orderId, 'A-1043')
  assert.equal(approval?.status, 'pending')
  assert.equal(approval?.sentVia, 'whatsapp')
  assert.equal(parseApproval('x', { order_id: 'A-1', status: 'pending' }), null)
})

test('a customer shows its limit and what is outstanding', () => {
  const customer = parseCustomer('C-001', {
    name: 'Sharma General Store', credit_limit: 40000, outstanding: 33600, status: 'active',
  })
  assert.deepEqual(customer, {
    id: 'C-001', name: 'Sharma General Store', creditLimit: 40000, outstanding: 33600, status: 'active',
  })
  assert.equal(parseCustomer('x', { name: 'A', credit_limit: 1.5, outstanding: 0 }), null)
})

test('a SKU shows stock and what is reserved for pending orders', () => {
  assert.deepEqual(
    parseSku('SKU-ATTA-10', { name: 'Atta 10 kg bag', unit: 'bag', stock: 175, reserved: 0, price: 420 }),
    { id: 'SKU-ATTA-10', name: 'Atta 10 kg bag', unit: 'bag', stock: 175, reserved: 0, price: 420 },
  )
  assert.equal(parseSku('x', { name: 'A', unit: 'bag', stock: '5', reserved: 0, price: 1 }), null)
})

const draftEvent = {
  draft_id: 'DR-1', version: 2, state: 'validated', total: 12900, readback_done: false,
  customer: { customer_id: 'C-001', name: 'Sharma General Store' },
  lines: [{ sku_id: 'SKU-ATTA-10', name: 'Atta 10 kg bag', qty: 25, unit: 'bag', price: 420, line_total: 10500 }],
  credit: { limit: 40000, outstanding: 33600, projected: 46500 },
  issues: [{ code: 'CREDIT_LIMIT_EXCEEDED', tier: 'T2', message: 'Projected outstanding Rs 46,500 exceeds limit Rs 40,000' }],
}

test('a draft carries its customer, lines, credit and issues', () => {
  const draft = parseDraft(draftEvent)
  assert.equal(draft?.customerName, 'Sharma General Store')
  assert.equal(draft?.version, 2)
  assert.equal(draft?.total, 12900)
  assert.equal(draft?.lines[0].qty, 25)
  assert.deepEqual(draft?.credit, { limit: 40000, outstanding: 33600, projected: 46500 })
  assert.equal(draft?.issues[0].tier, 'T2')
})

test('a draft without a customer or credit still shows its lines', () => {
  const { customer: _c, credit: _k, ...bare } = draftEvent
  const draft = parseDraft(bare)
  assert.equal(draft?.customerName, null)
  assert.equal(draft?.credit, null)
  assert.equal(draft?.lines.length, 1)
})

test('a calculated line keeps how it was worked out, an ordinary line has none', () => {
  const calculated = { ...draftEvent.lines[0], basis: '25 kg / 5 kg bag' }
  assert.equal(parseDraft({ ...draftEvent, lines: [calculated] })?.lines[0].basis, '25 kg / 5 kg bag')
  assert.equal(parseDraft(draftEvent)?.lines[0].basis, undefined)
  assert.equal(parseDraft({ ...draftEvent, lines: [{ ...calculated, basis: 5 }] })?.lines[0].basis, undefined)
})

test('a malformed draft is dropped whole, never half shown', () => {
  assert.equal(parseDraft(null), null)
  assert.equal(parseDraft({ ...draftEvent, total: '12900' }), null)
  assert.equal(parseDraft({ ...draftEvent, lines: [{ sku_id: 'x' }] }), null)
})

const traceData = (over: Record<string, unknown> = {}) => ({
  session_id: 's1', ts: at('2026-12-01T12:00:01.500Z'), kind: 'policy', actor: 'rule',
  name: 'validate_draft', status: 'gate', latency_ms: 12,
  detail: { tier: 'T2', code: 'CREDIT_LIMIT_EXCEEDED' }, ...over,
})

test('a trace event keeps actor, status, latency and detail', () => {
  const event = parseTraceEvent('e1', traceData())
  assert.equal(event?.kind, 'policy')
  assert.equal(event?.latencyMs, 12)
  assert.deepEqual(event?.detail, { tier: 'T2', code: 'CREDIT_LIMIT_EXCEEDED' })
  assert.equal(parseTraceEvent('e2', traceData({ kind: 'nonsense' }))?.kind, 'nonsense')
  assert.equal(parseTraceEvent('e3', traceData({ ts: null })), null)
  assert.equal(parseTraceEvent('e4', traceData({ name: 7 })), null)
})

test('time is shown from the first event, in milliseconds', () => {
  const first = parseTraceEvent('a', traceData({ ts: at('2026-12-01T12:00:00.000Z') }))!
  const later = parseTraceEvent('b', traceData({ ts: at('2026-12-01T12:00:01.500Z') }))!
  assert.equal(relativeMs(first, first), 0)
  assert.equal(relativeMs(later, first), 1500)
})

test('the one line summary names the facts a judge looks for', () => {
  assert.equal(
    describeEvent(parseTraceEvent('a', traceData())!),
    'CREDIT_LIMIT_EXCEEDED · T2',
  )
  assert.equal(
    describeEvent(parseTraceEvent('b', traceData({
      kind: 'error', actor: 'rule', name: 'claim_blocked', status: 'error',
      detail: { kind: 'placed', phrase: 'order ho gaya', turn_id: 't' },
    }))!),
    'placed claim blocked: "order ho gaya"',
  )
  assert.equal(
    describeEvent(parseTraceEvent('c', traceData({
      kind: 'tool_result', actor: 'rule', name: 'confirm_order', status: 'ok', detail: { code: 'OK' },
    }))!),
    'OK',
  )
  assert.equal(describeEvent(parseTraceEvent('d', traceData({ detail: {} }))!), '')
  assert.equal(
    describeEvent(parseTraceEvent('e', traceData({
      kind: 'tool_call', actor: 'agent', name: 'update_order', status: 'ok',
      detail: { args: { customer: 'Sharma ji', items: [{ heard: 'atta', qty: 25 }] } },
    }))!),
    '{"customer":"Sharma ji","items":[{"heard":"atta","qty":25}]}',
  )
  const long = describeEvent(parseTraceEvent('f', traceData({
    kind: 'tool_call', detail: { args: { text: 'x'.repeat(200) } },
  }))!)
  assert.equal(long.length, 90)
  assert.ok(long.endsWith('...'))
})

test('the conversation reads as quoted words, the rep first and then the agent', () => {
  const heard = traceData({ kind: 'heard', actor: 'system', name: 'transcript_final', detail: { chars: 12, text: 'Sharma ji 5 bag' } })
  const spoken = traceData({ kind: 'speak', actor: 'agent', name: 'agent_text', detail: { text: 'Confirm karun?' } })
  assert.equal(describeEvent(parseTraceEvent('h', heard)!), 'Rep: "Sharma ji 5 bag"')
  assert.equal(describeEvent(parseTraceEvent('s', spoken)!), 'Agent: "Confirm karun?"')
})
