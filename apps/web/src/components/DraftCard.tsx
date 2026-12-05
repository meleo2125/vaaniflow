import { money } from '../format'
import type { Draft } from '../draft'

export type Approval = { id: string; status: string }
export type PlacedOrder = { id: string; status: string }

const APPROVAL_LABELS: Record<string, string> = {
  pending: 'Waiting for the owner',
  approved: 'Owner approved',
  rejected: 'Owner rejected',
}

type Tone = 'draft' | 'ok' | 'wait' | 'stop' | 'quiet'
const STAMPS: Record<string, { label: string; tone: Tone }> = {
  confirmed: { label: 'Confirmed', tone: 'ok' },
  delivered: { label: 'Delivered', tone: 'ok' },
  pending_approval: { label: 'Awaiting owner', tone: 'wait' },
  rejected: { label: 'Rejected', tone: 'stop' },
  delivery_failed: { label: 'Not delivered', tone: 'stop' },
  undone: { label: 'Undone', tone: 'quiet' },
}

type Props = {
  draft: Draft
  approval: Approval | null
  order: PlacedOrder | null
  claim: string
  onDismissClaim: () => void
}

export default function DraftCard({ draft, approval, order, claim, onDismissClaim }: Props) {
  const credit = draft.credit
  const over = credit !== null && credit.projected > credit.limit
  const used = credit && credit.limit > 0 ? Math.min(100, Math.round((credit.projected / credit.limit) * 100)) : 0
  const stamp = order ? (STAMPS[order.status] ?? { label: order.status, tone: 'quiet' as Tone }) : null
  return (
    <article className="voucher" aria-label="Current order voucher">
      {claim && (
        <div className="claim-flag" role="alert">
          <strong>Not confirmed.</strong> {claim}
          <button type="button" onClick={onDismissClaim}>Dismiss</button>
        </div>
      )}
      <header className="voucher-head">
        <div>
          <h2>{draft.customerName ?? 'Retailer not chosen yet'}</h2>
          <p className="voucher-meta">Order voucher · draft v{draft.version}</p>
        </div>
        <div
          className="stamp"
          key={order ? `${order.id}:${order.status}` : 'draft'}
          data-tone={stamp ? stamp.tone : 'draft'}
          role="status"
        >
          {stamp ? stamp.label : 'Draft'}
          {order && <small>{order.id}</small>}
        </div>
      </header>
      <hr className="voucher-rule" />
      {draft.lines.length > 0 ? (
        <table aria-label="Order lines">
          <thead>
            <tr><th scope="col">Item</th><th scope="col" className="amount">Qty</th><th scope="col" className="amount">Amount</th></tr>
          </thead>
          <tbody>
            {draft.lines.map((line) => (
              <tr key={line.skuId}>
                <th scope="row">{line.name}{line.basis && <small className="line-basis"> calculated: {line.basis}</small>}</th>
                <td className="amount">{line.qty} {line.unit}</td>
                <td className="amount">{money.format(line.lineTotal)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="hint">No items yet. Say what the retailer wants.</p>
      )}
      <hr className="voucher-rule" />
      <p className="voucher-total"><span>Total</span><strong>{money.format(draft.total)}</strong></p>
      {credit && (
        <div className="credit" data-over={over}>
          Credit: {money.format(credit.projected)} of {money.format(credit.limit)} limit{over && ' (over the limit)'}
          <div className="credit-bar" aria-hidden="true"><i style={{ '--w': `${used}%` } as React.CSSProperties} /></div>
        </div>
      )}
      {draft.issues.length > 0 && (
        <ul className="draft-issues" aria-label="Checks">
          {draft.issues.map((issue) => (
            <li key={issue.code}><span className="tier" data-tier={issue.tier}>{issue.tier}</span> {issue.message}</li>
          ))}
        </ul>
      )}
      {approval && (
        <p className="draft-approval" data-status={approval.status} role="status">
          {approval.id} · {APPROVAL_LABELS[approval.status] ?? approval.status}
        </p>
      )}
    </article>
  )
}
