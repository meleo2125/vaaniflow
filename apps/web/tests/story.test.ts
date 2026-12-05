import assert from 'node:assert/strict'
import { test } from 'node:test'
import { measureOrder } from '../src/roi.ts'
import { buildStory } from '../src/story.ts'
import type { TraceEvent } from '../src/trace.ts'

const BASE = Date.UTC(2026, 11, 5, 14, 17, 39)
let n = 0
const at = (
  seconds: number,
  kind: string,
  name: string,
  detail: Record<string, unknown> = {},
  actor = 'agent',
  status = 'ok',
): TraceEvent => ({
  id: `e${n++}`, ts: new Date(BASE + seconds * 1000), kind, actor, name, status, latencyMs: 0, detail,
})

// The order in which a real approval session emits events (cloud trace, 5 Dec).
const approvalSession = (): TraceEvent[] => [
  at(0, 'heard', 'transcript_final', { text: 'Sharma ji 25 bag atta' }, 'system'),
  at(0.5, 'tool_call', 'update_order', { args: { customer: { query: 'Sharma ji' } } }),
  at(0.6, 'tool_call', 'validate_draft'),
  at(0.7, 'policy', 'validate_draft', { tier: 'T2', issues: ['CREDIT_LIMIT_EXCEEDED'] }, 'rule', 'gate'),
  at(0.8, 'tool_result', 'validate_draft', { code: 'OK' }, 'rule'),
  at(7, 'speak', 'agent_text', { text: 'Owner approval chahiye. Owner se approval maangu?' }),
  at(8, 'heard', 'transcript_final', { text: 'Haan, maang lo.' }, 'system'),
  at(9, 'human_gate', 'request_approval', { approval_id: 'AP-0007' }, 'human', 'gate'),
  at(16, 'human_gate', 'approval_resolved', { approval_id: 'AP-0007', status: 'approved', via: 'whatsapp' }, 'human', 'gate'),
  at(16.2, 'commit', 'approval_commit', { order_id: 'A-1042', approval_id: 'AP-0007', code: 'OK' }, 'rule'),
  at(17, 'notify', 'wa_owner_receipt', { order_id: 'A-1042' }, 'system'),
  at(17.5, 'notify', 'wa_retailer', { order_id: 'A-1042' }, 'system'),
  at(20, 'commit', 'undo_order', { order_id: 'A-1042', status: 'undone' }, 'rule'),
  at(20.5, 'notify', 'wa_owner_undo', { order_id: 'A-1042' }, 'system'),
  at(20.6, 'notify', 'wa_retailer_undo', { order_id: 'A-1042' }, 'system'),
]

test('the story says what happened in plain words, in order', () => {
  const { steps } = buildStory(approvalSession())
  assert.deepEqual(steps.map((step) => step.title), [
    'Rep spoke',
    'Engine checked the order',
    'VaaniFlow replied',
    'Rep spoke',
    'Owner asked to approve',
    'Owner approved',
    'Order booked',
    'Owner got a WhatsApp receipt',
    'Retailer got a WhatsApp confirmation',
    'Order undone',
    'Owner told about the undo',
    'Retailer told the order is cancelled',
  ])
  assert.equal(steps[0].text, 'Sharma ji 25 bag atta')
  assert.equal(steps[0].kind, 'rep')
  assert.equal(steps[2].kind, 'agent')
})

test('tool plumbing is not in the story, but it is counted', () => {
  const { steps, facts } = buildStory(approvalSession())
  assert.ok(!steps.some((step) => /update_order|validate_draft|tool_/.test(`${step.title} ${step.text}`)))
  assert.equal(facts.proposed, 2)
  assert.equal(facts.checks, 1)
})

test('a credit breach is explained without codes', () => {
  const check = buildStory(approvalSession()).steps[1]
  assert.equal(check.tone, 'wait')
  assert.match(check.text ?? '', /credit limit/i)
  assert.doesNotMatch(check.text ?? '', /CREDIT_LIMIT_EXCEEDED/)
})

test('a clean order says it needed no approval', () => {
  const [, check] = buildStory([
    at(0, 'heard', 'transcript_final', { text: 'x' }, 'system'),
    at(1, 'policy', 'validate_draft', { tier: 'T1', issues: [] }, 'rule'),
  ]).steps
  assert.equal(check.tone, 'ok')
  assert.match(check.text ?? '', /no approval/i)
})

test('a blocked order says why', () => {
  const [step] = buildStory([
    at(1, 'policy', 'validate_draft', { tier: 'T3', issues: ['STOCK_SHORT'] }, 'rule', 'warn'),
  ]).steps
  assert.equal(step.tone, 'stop')
  assert.match(step.title, /blocked/i)
})

test('who answered and how is shown on the approval step', () => {
  const steps = buildStory(approvalSession()).steps
  const approved = steps.find((step) => step.title === 'Owner approved')
  assert.equal(approved?.tone, 'ok')
  assert.match(approved?.text ?? '', /WhatsApp/)
  assert.match(approved?.text ?? '', /AP-0007/)
})

test('a rejection and a timeout read differently', () => {
  const rejected = buildStory([
    at(1, 'human_gate', 'approval_resolved', { approval_id: 'AP-1', status: 'rejected', via: 'erp' }, 'human', 'warn'),
  ]).steps[0]
  assert.equal(rejected.title, 'Owner rejected')
  assert.equal(rejected.tone, 'stop')
  const expired = buildStory([
    at(1, 'human_gate', 'approval_resolved', { approval_id: 'AP-1', status: 'rejected', via: 'timeout' }, 'human', 'warn'),
  ]).steps[0]
  assert.equal(expired.title, 'Owner did not answer in time')
})

test('a failed booking is a stop, not a success', () => {
  const [step] = buildStory([
    at(1, 'commit', 'approval_commit', { order_id: 'A-9', approval_id: 'AP-9', code: 'INSUFFICIENT_STOCK' }, 'rule', 'error'),
  ]).steps
  assert.equal(step.tone, 'stop')
  assert.equal(step.title, 'Order could not be booked')
})

test('a rep-confirmed order is booked too', () => {
  const [step] = buildStory([
    at(1, 'commit', 'confirm_order', { order_id: 'A-5', status: 'confirmed' }, 'rule'),
  ]).steps
  assert.equal(step.title, 'Order booked')
  assert.match(step.text ?? '', /A-5/)
})

test('a failed WhatsApp message is shown as a failure', () => {
  const [step] = buildStory([
    at(1, 'notify', 'wa_retailer', { order_id: 'A-1' }, 'system', 'error'),
  ]).steps
  assert.equal(step.tone, 'stop')
  assert.match(step.title, /could not/i)
})

test('area lookups are shown with the area the rep named', () => {
  const [step] = buildStory([
    at(1, 'tool_call', 'area_pending', { args: { area: 'SV Road' } }),
  ]).steps
  assert.equal(step.kind, 'lookup')
  assert.match(step.text ?? '', /SV Road/)
})

test('a blocked claim is called out', () => {
  const [step] = buildStory([
    at(1, 'policy', 'claim_blocked', { kind: 'confirmed', phrase: 'order ho gaya' }, 'rule', 'warn'),
  ]).steps
  assert.equal(step.kind, 'alert')
  assert.match(step.text ?? '', /order ho gaya/)
})

test('the facts summarise the session', () => {
  const { facts } = buildStory(approvalSession())
  assert.equal(facts.approvals, 1)
  assert.equal(facts.blocked, 0)
  assert.equal(facts.outcome, 'Order A-1042 was booked after the owner approved, then undone.')
})

test('the outcome is honest when nothing was booked', () => {
  assert.equal(buildStory([at(0, 'heard', 'transcript_final', { text: 'hi' }, 'system')]).facts.outcome, null)
})

test('times are counted from the first event', () => {
  const { steps } = buildStory(approvalSession())
  assert.equal(steps[0].offsetMs, 0)
  assert.equal(steps[2].offsetMs, 7000)
})

test('an order booked through the owner counts for the time meter', () => {
  const measured = measureOrder(approvalSession())
  assert.deepEqual(measured, { orderId: 'A-1042', seconds: 16 })
})

test('an order that failed to book does not count for the time meter', () => {
  assert.equal(measureOrder([
    at(0, 'heard', 'transcript_final', { text: 'x' }, 'system'),
    at(5, 'commit', 'approval_commit', { order_id: 'A-9', code: 'INTERNAL_ERROR' }, 'rule', 'error'),
  ]), null)
})
