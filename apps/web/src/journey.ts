import type { TraceEvent } from './trace.ts'

/** Where an order is on its way from the rep's voice to the system of record. */
export type StageKey = 'heard' | 'checked' | 'owner' | 'booked' | 'told'
export type StageState = 'pending' | 'waiting' | 'done' | 'skipped' | 'stopped'
export type Stage = { key: StageKey; label: string; state: StageState; note: string }

const LABELS: Record<StageKey, string> = {
  heard: 'Heard', checked: 'Checked', owner: 'Owner', booked: 'Booked', told: 'Told',
}

const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)

export function journey(events: TraceEvent[]): Stage[] {
  const stage = (key: StageKey, state: StageState, note: string): Stage => ({ key, label: LABELS[key], state, note })

  const heard = events.some((e) => e.name === 'transcript_final')
  const policy = events.filter((e) => e.kind === 'policy' && e.name === 'validate_draft').at(-1)
  const tier = text(policy?.detail.tier)
  const asked = events.some((e) => e.name === 'request_approval' && e.kind === 'human_gate')
  const resolved = events.filter((e) => e.name === 'approval_resolved').at(-1)
  const commit = events.filter((e) => e.kind === 'commit' && e.name === 'approval_commit' || (e.name === 'confirm_order' && e.kind === 'commit')).at(-1)
  const undone = events.find((e) => e.kind === 'commit' && e.name === 'undo_order' && e.detail.status === 'undone')
  const sent = events.filter((e) => e.kind === 'notify')

  const checked: Stage = !policy
    ? stage('checked', 'pending', 'Not yet')
    : tier === 'T3' ? stage('checked', 'stopped', 'Blocked')
    : tier === 'T2' ? stage('checked', 'done', 'Needs the owner')
    : stage('checked', 'done', 'All fine')

  let owner: Stage
  if (resolved && resolved.detail.status === 'approved') owner = stage('owner', 'done', 'Approved')
  else if (resolved) owner = stage('owner', 'stopped', resolved.detail.via === 'timeout' ? 'No answer in time' : 'Rejected')
  else if (asked) owner = stage('owner', 'waiting', 'Waiting for the owner')
  else if (policy && tier !== 'T2' && tier !== 'T3') owner = stage('owner', 'skipped', 'Not needed')
  else owner = stage('owner', 'pending', 'Not yet')

  const committed = commit && commit.status !== 'error'
    && (commit.name === 'confirm_order' ? commit.detail.status === 'confirmed' : ['OK', 'IDEMPOTENT_REPLAY'].includes(String(commit.detail.code)))
  let booked: Stage
  if (commit && !committed) booked = stage('booked', 'stopped', 'Could not book')
  else if (commit) {
    const id = text(commit.detail.order_id) ?? 'Order'
    booked = stage('booked', 'done', undone ? `${id} booked, then undone` : `${id} booked`)
  } else booked = stage('booked', 'pending', 'Not yet')

  const delivered = sent.filter((e) => e.status !== 'error').map((e) => (e.name.includes('retailer') ? 'retailer' : 'owner'))
  const who = new Set(delivered)
  let told: Stage
  if (who.size === 2) told = stage('told', 'done', 'Owner and retailer')
  else if (who.size === 1) told = stage('told', 'done', who.has('owner') ? 'Owner only' : 'Retailer only')
  else if (sent.length > 0) told = stage('told', 'stopped', 'WhatsApp failed')
  else told = stage('told', 'pending', 'Not yet')

  return [heard ? stage('heard', 'done', 'Rep spoke') : stage('heard', 'pending', 'Waiting for the rep'), checked, owner, booked, told]
}
