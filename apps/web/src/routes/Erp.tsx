import { collection, orderBy, query, where } from 'firebase/firestore'
import { useEffect, useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { Link } from 'react-router-dom'
import '../erp.css'
import JourneyStrip from '../components/JourneyStrip'
import { dateTime, money } from '../format'
import { orderStatusLabel, parseOrder } from '../orders'
import { parseApproval, parseCustomer, parseSku } from '../records'
import type { Approval } from '../records'
import { useQuery } from '../useQuery'
import { useDemoApproval, useJourney, usePicks } from '../useSession'
import type { Live } from '../useQuery'

const OWNER = 'O-01'

function LiveBadge({ live }: { live: Live<unknown> }) {
  if (live.status !== 'ready') return null
  return <span className="connection" data-live={!live.fromCache}>{live.fromCache ? 'Offline' : 'Live'}</span>
}

function Panel<T>({ title, anchor, live, empty, children }: {
  title: string
  anchor: string
  live: Live<T>
  empty: string
  children: (rows: T[]) => ReactNode
}) {
  const id = `${anchor}-title`
  return (
    <section aria-labelledby={id} className="erp-section" id={anchor}>
      <div className="page-heading">
        <h2 id={id}>{title}</h2>
        <LiveBadge live={live} />
      </div>
      {live.status === 'loading' && <p className="panel notice" role="status">Connecting to Firestore…</p>}
      {live.status === 'error' && <p className="panel notice" role="alert">Couldn’t load {title.toLowerCase()} from Firestore.</p>}
      {live.status === 'ready' && (live.rows.length === 0
        ? <p className="panel notice">{empty}</p>
        : <div className="panel table-scroll" tabIndex={0} role="region" aria-label={`${title} table`}>{children(live.rows)}</div>)}
    </section>
  )
}

const flash = (live: Live<unknown>, id: string) =>
  live.status === 'ready' ? (live.changes.get(id) ?? 0) : 0

const share = (part: number, whole: number) =>
  whole > 0 ? `${Math.max(0, Math.min(100, Math.round((part / whole) * 100)))}%` : '0%'

function Kpi({ label, value, note, tone }: { label: string; value: string; note?: string; tone?: 'wait' | 'alert' }) {
  return (
    <div className="kpi" data-wait={tone === 'wait'} data-alert={tone === 'alert'}>
      <dt>{label}</dt>
      <dd>{value}</dd>
      {note && <small>{note}</small>}
    </div>
  )
}

export default function Erp() {
  const orders = useQuery('orders', (db) => query(collection(db, 'orders'), orderBy('created_at', 'desc')), parseOrder)
  const customers = useQuery('customers', (db) => query(collection(db, 'customers')), parseCustomer)
  const skus = useQuery('skus', (db) => query(collection(db, 'skus')), parseSku)
  const approvals = useQuery(
    'approvals:pending',
    (db) => query(collection(db, 'approvals'), where('status', '==', 'pending')),
    parseApproval,
  )
  const [token, setToken] = useState('')
  const demoApproval = useDemoApproval()
  useEffect(() => { document.title = 'Back office · DistroOS' }, [])
  const { picks } = usePicks()
  const latest = picks[0]
  const progress = useJourney(latest?.sessionId ?? '')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState('')

  const names = new Map(customers.status === 'ready' ? customers.rows.map((c) => [c.id, c.name]) : [])
  const nameOf = (id: string) => names.get(id) ?? id

  async function resolve(approval: Approval, decision: 'approve' | 'reject') {
    if (!demoApproval && !token.trim()) {
      setMessage('Enter the owner token first.')
      return
    }
    setBusy(approval.id)
    setMessage('')
    try {
      const response = await fetch(`/api/approvals/${approval.id}/resolve`, {
        method: 'POST',
        headers: { 'content-type': 'application/json', ...(demoApproval ? {} : { 'x-owner-token': token.trim() }) },
        body: JSON.stringify({ decision, by: OWNER }),
      })
      setMessage(
        response.ok ? `${approval.id}: ${decision === 'approve' ? 'approved' : 'rejected'}.`
          : response.status === 401 ? 'The owner token was not accepted, or owner approval is turned off on the server.'
          : response.status === 409 ? `${approval.id} was already resolved or has expired.`
          : response.status === 404 ? `${approval.id} was not found.`
          : `The server answered ${response.status}.`,
      )
    } catch {
      setMessage('Couldn’t reach the API.')
    } finally {
      setBusy('')
    }
  }

  const waiting = approvals.status === 'ready'
    ? [...approvals.rows].sort((a, b) => b.createdAt.getTime() - a.createdAt.getTime())
    : []
  const sold = orders.status === 'ready' ? orders.rows.filter((o) => o.status === 'confirmed' || o.status === 'delivered') : []
  const overLimit = customers.status === 'ready' ? customers.rows.filter((c) => c.outstanding > c.creditLimit).length : 0
  const maxStock = skus.status === 'ready' ? Math.max(1, ...skus.rows.map((s) => s.stock)) : 1

  return (
    <div className="erp-app">
      <aside className="erp-side">
        <div className="erp-logo">
          <img src="/distroos-mark.svg" alt="" width="32" height="32" />
          <div><strong>DistroOS</strong><small>Distribution ERP</small></div>
        </div>
        <nav className="erp-nav" aria-label="DistroOS sections">
          <a href="#overview">Overview</a>
          <a href="#approvals">Approvals{waiting.length > 0 && <b className="erp-count">{waiting.length}</b>}</a>
          <a href="#orders">Sales orders</a>
          <a href="#retailers">Retailers</a>
          <a href="#stock">Stock</a>
        </nav>
        <div className="erp-connected">
          <small>Connected app</small>
          <strong>VaaniFlow</strong>
          <p>Voice orders arrive through an audited connector. Nothing writes here without the engine.</p>
          <Link to="/rep">Open VaaniFlow</Link>
        </div>
      </aside>

      <div className="erp-body">
        <header className="erp-top">
          <p className="erp-crumb">Distribution <span aria-hidden="true">/</span> Overview</p>
          <LiveBadge live={orders} />
        </header>

        <main className="erp-content">
          <p className="erp-intro">
            This is the back office the voice agent books into. When a rep’s order needs the owner, it waits in
            Approvals below. Nothing is written here until the engine has checked it.
          </p>
          <section id="overview" aria-label="Overview">
            {latest && (
              <div className="erp-latest">
                <p><strong>Latest voice order: {latest.orderId} · {nameOf(latest.customerId)}</strong> · {money.format(latest.total)} · {orderStatusLabel(latest.status)}</p>
                <JourneyStrip stages={progress.stages} />
              </div>
            )}
            <dl className="kpis" aria-label="At a glance">
              <Kpi label="Confirmed sales" value={orders.status === 'ready' ? money.format(sold.reduce((sum, o) => sum + o.total, 0)) : '…'}
                note={orders.status === 'ready' ? `${sold.length} order${sold.length === 1 ? '' : 's'}` : undefined} />
              <Kpi label="All orders" value={orders.status === 'ready' ? String(orders.rows.length) : '…'} />
              <Kpi label="Waiting for the owner" value={approvals.status === 'ready' ? String(waiting.length) : '…'}
                tone={waiting.length > 0 ? 'wait' : undefined} />
              <Kpi label="Over credit limit" value={customers.status === 'ready' ? String(overLimit) : '…'}
                note="retailers" tone={overLimit > 0 ? 'alert' : undefined} />
            </dl>
          </section>

          <section aria-labelledby="approvals-title" className="erp-section" id="approvals">
            <div className="page-heading">
              <h2 id="approvals-title">Approvals</h2>
              <LiveBadge live={approvals} />
            </div>
            {approvals.status === 'loading' && <p className="panel notice" role="status">Connecting to Firestore…</p>}
            {approvals.status === 'error' && <p className="panel notice" role="alert">Couldn’t load approvals from Firestore.</p>}
            {approvals.status === 'ready' && waiting.length === 0 && <p className="panel notice">Nothing is waiting for you.</p>}
            {waiting.length > 0 && (
              <ul className="queue" aria-label="Orders waiting for approval">
                {waiting.map((approval) => (
                  <li key={approval.id} className="approval">
                    <div>
                      <strong>{approval.orderId} · {nameOf(approval.customerId)}</strong>
                      <p>
                        {approval.reason.replaceAll('_', ' ').toLowerCase()} · asked{' '}
                        <time dateTime={approval.createdAt.toISOString()}>{dateTime.format(approval.createdAt)}</time>
                        {approval.sentVia && ` · sent by ${approval.sentVia}`}
                      </p>
                    </div>
                    <div className="decision">
                      <button type="button" className="btn primary" disabled={busy === approval.id} onClick={() => resolve(approval, 'approve')}>Approve</button>
                      <button type="button" className="btn danger" disabled={busy === approval.id} onClick={() => resolve(approval, 'reject')}>Reject</button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {waiting.length > 0 && !demoApproval && (
              <form className="owner-token field" onSubmit={(event) => event.preventDefault()}>
                <label htmlFor="owner-token">Owner token (for the buttons above)</label>
                <input id="owner-token" type="password" autoComplete="off" value={token}
                  onChange={(event) => setToken(event.target.value)} />
                {message && <p className="feedback" role="status">{message}</p>}
              </form>
            )}
            {demoApproval && (
              <div className="owner-token">
                <p className="hint">Demo: you are approving as the owner. In real use the owner approves on WhatsApp or with a token.</p>
                {message && <p className="feedback" role="status">{message}</p>}
              </div>
            )}
          </section>

          <Panel title="Sales orders" anchor="orders" live={orders} empty="No orders yet.">
            {(rows) => (
              <table aria-labelledby="orders-title">
                <thead>
                  <tr>
                    <th scope="col">Order</th><th scope="col">Retailer</th><th scope="col">Placed (IST)</th>
                    <th scope="col">Status</th><th scope="col" className="amount">Total</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((order) => (
                    <tr key={`${order.id}:${flash(orders, order.id)}`} data-flash={flash(orders, order.id) > 0}>
                      <th scope="row">{order.id}</th>
                      <td>{nameOf(order.customerId)}</td>
                      <td><time dateTime={order.createdAt.toISOString()}>{dateTime.format(order.createdAt)}</time></td>
                      <td><span className="order-status" data-status={order.status}>{orderStatusLabel(order.status)}</span></td>
                      <td className="amount">{money.format(order.total)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Panel>

          <div className="erp-cols">
            <Panel title="Retailers" anchor="retailers" live={customers} empty="No retailers.">
              {(rows) => (
                <table aria-labelledby="retailers-title">
                  <thead>
                    <tr><th scope="col">Retailer</th><th scope="col">Credit used</th><th scope="col">Status</th></tr>
                  </thead>
                  <tbody>
                    {[...rows].sort((a, b) => a.id.localeCompare(b.id)).map((customer) => {
                      const over = customer.outstanding > customer.creditLimit
                      return (
                        <tr key={`${customer.id}:${flash(customers, customer.id)}`} data-flash={flash(customers, customer.id) > 0}>
                          <th scope="row">{customer.name}</th>
                          <td>
                            <span className="amount" data-over={over}>{money.format(customer.outstanding)}</span>
                            <span className="subtitle"> of {money.format(customer.creditLimit)}</span>
                            <span className="bar" data-over={over} aria-hidden="true">
                              <i style={{ '--w': share(customer.outstanding, customer.creditLimit) } as CSSProperties} />
                            </span>
                          </td>
                          <td>{customer.status.replaceAll('_', ' ')}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              )}
            </Panel>
            <Panel title="Stock" anchor="stock" live={skus} empty="No stock records.">
              {(rows) => (
                <table aria-labelledby="stock-title">
                  <thead>
                    <tr><th scope="col">Item</th><th scope="col">In stock</th><th scope="col" className="amount">Price</th></tr>
                  </thead>
                  <tbody>
                    {[...rows].sort((a, b) => a.id.localeCompare(b.id)).map((sku) => (
                      <tr key={`${sku.id}:${flash(skus, sku.id)}`} data-flash={flash(skus, sku.id) > 0}>
                        <th scope="row">{sku.name}</th>
                        <td>
                          <span className="num">{sku.stock} {sku.unit}</span>
                          <span className="subtitle"> · {sku.reserved} reserved</span>
                          <span className="bar" aria-hidden="true">
                            <i style={{ '--w': share(sku.stock, maxStock) } as CSSProperties} />
                          </span>
                        </td>
                        <td className="amount">{money.format(sku.price)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Panel>
          </div>
        </main>
      </div>
    </div>
  )
}
