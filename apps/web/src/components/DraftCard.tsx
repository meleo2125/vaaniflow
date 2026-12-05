import { money } from '../format'
import JourneyStrip from './JourneyStrip'
import type { Stage } from '../journey'
import type { Draft } from '../draft'
import { useI18n } from '../i18n'
import type { Key } from '../i18n/strings'

export type Approval = { id: string; status: string }
export type PlacedOrder = { id: string; status: string }

const APPROVAL_KEYS: Record<string, Key> = {
  pending: 'ap.pending',
  approved: 'ap.approved',
  rejected: 'ap.rejected',
}

type Tone = 'draft' | 'ok' | 'wait' | 'stop' | 'quiet'
export const STAMPS: Record<string, { key: Key; tone: Tone }> = {
  confirmed: { key: 's.confirmed', tone: 'ok' },
  delivered: { key: 's.delivered', tone: 'ok' },
  pending_approval: { key: 's.pending', tone: 'wait' },
  rejected: { key: 's.rejected', tone: 'stop' },
  delivery_failed: { key: 's.notDelivered', tone: 'stop' },
  undone: { key: 's.undone', tone: 'quiet' },
}

type Props = {
  draft: Draft
  approval: Approval | null
  order: PlacedOrder | null
  claim: string
  stages?: Stage[]
  onDismissClaim: () => void
}

export default function DraftCard({ draft, approval, order, claim, stages, onDismissClaim }: Props) {
  const { t } = useI18n()
  const credit = draft.credit
  const over = credit !== null && credit.projected > credit.limit
  const used = credit && credit.limit > 0 ? Math.min(100, Math.round((credit.projected / credit.limit) * 100)) : 0
  const stamp = order ? (STAMPS[order.status] ?? null) : null
  return (
    <article className="voucher" aria-label={t('v.aria')}>
      {claim && (
        <div className="claim-flag" role="alert">
          <strong>{t('claim.notConfirmed')}</strong> {claim}
          <button type="button" onClick={onDismissClaim}>{t('claim.dismiss')}</button>
        </div>
      )}
      <header className="voucher-head">
        <div>
          <h2>{draft.customerName ?? t('v.noCustomer')}</h2>
          <p className="voucher-meta">{t('v.meta', { n: draft.version })}</p>
        </div>
        <div
          className="stamp"
          key={order ? `${order.id}:${order.status}` : 'draft'}
          data-tone={stamp ? stamp.tone : 'draft'}
          role="status"
        >
          {order ? (stamp ? t(stamp.key) : order.status) : t('s.draft')}
          {order && <small>{order.id}</small>}
        </div>
      </header>
      <hr className="voucher-rule" />
      {draft.lines.length > 0 ? (
        <table aria-label={t('v.lines')}>
          <thead>
            <tr><th scope="col">{t('v.item')}</th><th scope="col" className="amount">{t('v.qty')}</th><th scope="col" className="amount">{t('v.amount')}</th></tr>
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
        <p className="hint">{t('v.noItems')}</p>
      )}
      <hr className="voucher-rule" />
      <p className="voucher-total"><span>{t('v.total')}</span><strong>{money.format(draft.total)}</strong></p>
      {credit && (
        <div className="credit" data-over={over}>
          {t('v.credit', { used: money.format(credit.projected), limit: money.format(credit.limit) })}{over && t('v.over')}
          <div className="credit-bar" aria-hidden="true"><i style={{ '--w': `${used}%` } as React.CSSProperties} /></div>
        </div>
      )}
      {draft.issues.length > 0 && (
        <ul className="draft-issues" aria-label={t('v.checks')}>
          {draft.issues.map((issue) => (
            <li key={issue.code}><span className="tier" data-tier={issue.tier}>{issue.tier}</span> {issue.message}</li>
          ))}
        </ul>
      )}
      {stages && <JourneyStrip stages={stages} />}
      {approval && (
        <p className="draft-approval" data-status={approval.status} role="status">
          {approval.id} · {APPROVAL_KEYS[approval.status] ? t(APPROVAL_KEYS[approval.status]) : approval.status}
        </p>
      )}
    </article>
  )
}
