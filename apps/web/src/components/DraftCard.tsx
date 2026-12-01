import { money } from '../format'
import type { Draft } from '../draft'

export type Approval = { id: string; status: string }

const APPROVAL_LABELS: Record<string, string> = {
  pending: 'Waiting for the owner',
  approved: 'Owner approved',
  rejected: 'Owner rejected',
}

type Props = {
  draft: Draft
  approval: Approval | null
  claim: string
  onDismissClaim: () => void
}

export default function DraftCard({ draft, approval, claim, onDismissClaim }: Props) {
  const over = draft.credit !== null && draft.credit.projected > draft.credit.limit
  return (
    <article className="draft-card" aria-label="Current order draft">
      {claim && (
        <div className="claim-flag" role="alert">
          <strong>Not confirmed.</strong> {claim}
          <button type="button" onClick={onDismissClaim}>Dismiss</button>
        </div>
      )}
      <header>
        <h2>{draft.customerName ?? 'Retailer not chosen yet'}</h2>
        <span className="draft-version">Draft v{draft.version}</span>
      </header>
      {draft.lines.length > 0 && (
        <table aria-label="Draft lines">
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
          <tfoot>
            <tr><th scope="row" colSpan={2}>Total</th><td className="amount">{money.format(draft.total)}</td></tr>
          </tfoot>
        </table>
      )}
      {draft.credit && (
        <p className="draft-credit" data-over={over}>
          Credit: {money.format(draft.credit.projected)} of {money.format(draft.credit.limit)} limit
        </p>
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
