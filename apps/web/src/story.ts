import type { TraceEvent } from './trace.ts'

/** The trace read as a story: what the rep said, what VaaniFlow and the engine did, who decided. */
export type StepKind = 'rep' | 'agent' | 'check' | 'lookup' | 'owner' | 'booked' | 'undo' | 'notice' | 'alert'
export type Tone = 'neutral' | 'ok' | 'wait' | 'stop'

export type Step = {
  id: string
  at: Date
  offsetMs: number
  kind: StepKind
  tone: Tone
  title: string
  text?: string
  quote?: boolean
  ms?: number
}

export type Facts = {
  /** Actions the model proposed to the engine (reads of the catalogue are not counted). */
  proposed: number
  /** Times the engine checked a draft against the policy rules. */
  checks: number
  approvals: number
  blocked: number
  outcome: string | null
}

const REASONS: Record<string, string> = {
  CREDIT_LIMIT_EXCEEDED: 'the credit limit would be exceeded',
  ORDER_VALUE_HIGH: 'the order value is unusually high',
  QTY_ANOMALY: 'a quantity is far above this retailer’s usual',
  DUPLICATE_ORDER: 'the same order was placed a short while ago',
  STOCK_SHORT: 'there is not enough stock',
  INSUFFICIENT_STOCK: 'there is not enough stock',
  CUSTOMER_ON_HOLD: 'the retailer’s account is on hold',
  SKU_DISCONTINUED: 'a product is discontinued',
}
const reason = (code: unknown) => REASONS[String(code)] ?? String(code).toLowerCase().replaceAll('_', ' ')
const list = (items: string[]) => (items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items.at(-1)}`)

const LOOKUPS: Record<string, string> = {
  find_customer: 'Looked up the retailer',
  find_sku: 'Looked up the product',
  list_customers: 'Listed the retailers',
  stock_check: 'Checked stock',
  recent_orders: 'Looked up recent orders',
  area_pending: 'Looked up who is left in the area',
}

const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)
const argOf = (event: TraceEvent, key: string) => {
  const args = event.detail.args
  return args && typeof args === 'object' ? text((args as Record<string, unknown>)[key]) : undefined
}

const VIA: Record<string, string> = { whatsapp: 'on WhatsApp', erp: 'in the back-office screen' }

function describe(event: TraceEvent): Omit<Step, 'id' | 'at' | 'offsetMs' | 'ms'> | null {
  const { kind, name, detail, status } = event
  const failed = status === 'error'

  if (kind === 'heard' && name === 'transcript_final') {
    return { kind: 'rep', tone: 'neutral', title: 'Rep spoke', text: text(detail.text), quote: true }
  }
  if (kind === 'speak' && name === 'agent_text') {
    return { kind: 'agent', tone: 'neutral', title: 'VaaniFlow replied', text: text(detail.text), quote: true }
  }
  if (kind === 'policy' && name === 'validate_draft') {
    const issues = Array.isArray(detail.issues) ? detail.issues.map(reason) : []
    switch (detail.tier) {
      case 'T2':
        return {
          kind: 'check', tone: 'wait', title: 'Engine checked the order',
          text: `Needs the owner’s approval: ${list(issues) || 'outside the usual limits'}.`,
        }
      case 'T3':
        return {
          kind: 'check', tone: 'stop', title: 'Engine blocked the order',
          text: `It cannot go ahead: ${list(issues) || 'a rule stops it'}.`,
        }
      default:
        return {
          kind: 'check', tone: 'ok', title: 'Engine checked the order',
          text: 'Stock, price and credit are all fine. No approval needed.',
        }
    }
  }
  if (kind === 'policy' && name === 'claim_blocked') {
    return {
      kind: 'alert', tone: 'stop', title: 'Stopped a claim that was not true yet',
      text: `The agent was about to say “${text(detail.phrase) ?? '…'}” before the engine had done it.`,
    }
  }
  if (kind === 'policy' && name === 'transcript_mismatch') {
    return {
      kind: 'check', tone: 'wait', title: 'Engine double-checked a name',
      text: 'What the rep said and what the draft holds did not fully agree, so the read-back names it.',
    }
  }
  if (kind === 'tool_call' && LOOKUPS[name]) {
    const what = argOf(event, 'area') ?? argOf(event, 'query')
    return { kind: 'lookup', tone: 'neutral', title: LOOKUPS[name], text: what ? `“${what}”` : undefined }
  }
  if (kind === 'human_gate' && name === 'request_approval') {
    const id = text(detail.approval_id)
    return {
      kind: 'owner', tone: 'wait', title: 'Owner asked to approve',
      text: `${id ? `Approval ${id}` : 'The approval request'} was sent to the owner on WhatsApp.`,
    }
  }
  if (kind === 'human_gate' && name === 'approval_resolved') {
    const id = text(detail.approval_id)
    const via = VIA[String(detail.via)]
    if (detail.status === 'approved') {
      return {
        kind: 'owner', tone: 'ok', title: 'Owner approved',
        text: `${['Approved', via, id && `(${id})`].filter(Boolean).join(' ')}.`,
      }
    }
    if (detail.via === 'timeout') {
      return { kind: 'owner', tone: 'stop', title: 'Owner did not answer in time', text: 'The request expired and the stock was released.' }
    }
    return {
      kind: 'owner', tone: 'stop', title: 'Owner rejected',
      text: `${['Rejected', via].filter(Boolean).join(' ')}. The held stock was released.`,
    }
  }
  if (kind === 'commit' && name === 'approval_commit') {
    const id = text(detail.order_id)
    if (failed || (detail.code !== 'OK' && detail.code !== 'IDEMPOTENT_REPLAY')) {
      return {
        kind: 'alert', tone: 'stop', title: 'Order could not be booked',
        text: `${id ?? 'The order'} stays held: ${reason(detail.code)}.`,
      }
    }
    return { kind: 'booked', tone: 'ok', title: 'Order booked', text: `${id}: stock reduced and the retailer’s balance updated.` }
  }
  if (kind === 'commit' && name === 'confirm_order' && detail.status === 'confirmed') {
    return {
      kind: 'booked', tone: 'ok', title: 'Order booked',
      text: `${text(detail.order_id)}: stock reduced and the retailer’s balance updated.`,
    }
  }
  if (kind === 'commit' && name === 'undo_order' && detail.status === 'undone') {
    return { kind: 'undo', tone: 'neutral', title: 'Order undone', text: `${text(detail.order_id)}: stock and balance put back.` }
  }
  if (kind === 'notify') {
    const sent: Record<string, [string, string]> = {
      wa_owner_receipt: ['Owner got a WhatsApp receipt', 'Owner could not be sent a WhatsApp receipt'],
      wa_retailer: ['Retailer got a WhatsApp confirmation', 'Retailer could not be sent a WhatsApp confirmation'],
      wa_owner_undo: ['Owner told about the undo', 'Owner could not be told about the undo'],
      wa_retailer_undo: ['Retailer told the order is cancelled', 'Retailer could not be told the order is cancelled'],
    }
    const [done, notDone] = sent[name] ?? ['Sent a WhatsApp message', 'A WhatsApp message could not be sent']
    return failed
      ? { kind: 'notice', tone: 'stop', title: notDone, text: 'The order itself is not affected.' }
      : { kind: 'notice', tone: 'neutral', title: done, text: text(detail.order_id) }
  }
  return null
}

function outcome(events: TraceEvent[]): string | null {
  let orderId: string | null = null
  let how: 'approval' | 'rep' | null = null
  let undone = false
  let declined = false
  for (const event of events) {
    const id = text(event.detail.order_id)
    if (event.kind === 'commit' && event.name === 'approval_commit' && id && event.status !== 'error'
      && (event.detail.code === 'OK' || event.detail.code === 'IDEMPOTENT_REPLAY')) {
      orderId = id; how = 'approval'; undone = false
    } else if (event.kind === 'commit' && event.name === 'confirm_order' && event.detail.status === 'confirmed' && id) {
      orderId = id; how = 'rep'; undone = false
    } else if (event.kind === 'commit' && event.name === 'undo_order' && event.detail.status === 'undone' && id === orderId) {
      undone = true
    } else if (event.name === 'approval_resolved' && event.detail.status !== 'approved') {
      declined = true
    }
  }
  if (orderId) {
    const booked = how === 'approval' ? `Order ${orderId} was booked after the owner approved` : `Order ${orderId} was booked`
    return undone ? `${booked}, then undone.` : `${booked}.`
  }
  return declined ? 'The owner did not approve, so nothing was booked.' : null
}

export function buildStory(events: TraceEvent[]): { steps: Step[]; facts: Facts } {
  const first = events[0]
  const steps: Step[] = []
  for (const event of events) {
    const step = describe(event)
    if (step) {
      steps.push({
        id: event.id, at: event.ts, offsetMs: first ? event.ts.getTime() - first.ts.getTime() : 0,
        ms: event.latencyMs > 0 ? event.latencyMs : undefined, ...step,
      })
    }
  }
  const facts: Facts = {
    proposed: events.filter((e) => e.kind === 'tool_call' && !LOOKUPS[e.name]).length,
    checks: events.filter((e) => e.kind === 'policy' && e.name === 'validate_draft').length,
    approvals: events.filter((e) => e.name === 'approval_resolved' && e.detail.status === 'approved').length,
    blocked: events.filter((e) => e.name === 'claim_blocked').length,
    outcome: outcome(events),
  }
  return { steps, facts }
}
