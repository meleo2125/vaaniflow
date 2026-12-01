import { collection, orderBy, query, where } from 'firebase/firestore'
import { useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { dateTime, money } from '../format'
import { orderStatusLabel, parseOrder } from '../orders'
import { parseApproval, parseCustomer, parseSku } from '../records'
import type { Approval } from '../records'
import { useQuery } from '../useQuery'
import type { Live } from '../useQuery'

const OWNER = 'O-01'

function Panel<T>({ title, live, empty, children }: {
  title: string
  live: Live<T>
  empty: string
  children: (rows: T[]) => ReactNode
}) {
  const id = `${title.toLowerCase()}-title`
  return (
    <section aria-labelledby={id} className="erp-section">
      <div className="page-heading">
        <h2 id={id}>{title}</h2>
        {live.status === 'ready' && (
          <span className="connection" data-live={!live.fromCache}>{live.fromCache ? 'Offline' : 'Live'}</span>
        )}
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

function Approvals() {
  const live = useQuery(
    'approvals:pending',
    (db) => query(collection(db, 'approvals'), where('status', '==', 'pending')),
    parseApproval,
  )
  const [token, setToken] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState('')

  async function resolve(approval: Approval, decision: 'approve' | 'reject') {
    if (!token.trim()) {
      setMessage('Enter the owner token first.')
      return
    }
    setBusy(approval.id)
    setMessage('')
    try {
      const response = await fetch(`/api/approvals/${approval.id}/resolve`, {
        method: 'POST',
        headers: { 'content-type': 'application/json', 'x-owner-token': token.trim() },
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

  const rows = live.status === 'ready' ? [...live.rows].sort((a, b) => b.createdAt.getTime() - a.createdAt.getTime()) : []
  return (
    <>
      <Panel title="Approvals" live={live.status === 'ready' ? { ...live, rows } : live} empty="No approvals waiting.">
        {(items) => (
          <table aria-labelledby="approvals-title">
            <thead>
              <tr>
                <th scope="col">Approval</th><th scope="col">Order</th><th scope="col">Reason</th>
                <th scope="col">Asked (IST)</th><th scope="col">Via</th><th scope="col">Decision</th>
              </tr>
            </thead>
            <tbody>
              {items.map((approval) => (
                <tr key={approval.id} data-pending="true">
                  <th scope="row">{approval.id}</th>
                  <td>{approval.orderId}</td>
                  <td>{approval.reason.replaceAll('_', ' ').toLowerCase()}</td>
                  <td><time dateTime={approval.createdAt.toISOString()}>{dateTime.format(approval.createdAt)}</time></td>
                  <td>{approval.sentVia ?? ''}</td>
                  <td className="decision">
                    <button type="button" disabled={busy === approval.id} onClick={() => resolve(approval, 'approve')}>Approve</button>
                    <button type="button" className="secondary" disabled={busy === approval.id} onClick={() => resolve(approval, 'reject')}>Reject</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>
      <form className="owner-token rep-form" onSubmit={(event: FormEvent) => event.preventDefault()}>
        <label htmlFor="owner-token">Owner token (for the buttons above)</label>
        <input id="owner-token" type="password" autoComplete="off" value={token}
          onChange={(event) => setToken(event.target.value)} />
        {message && <p className="rep-feedback" role="status">{message}</p>}
      </form>
    </>
  )
}

export default function Erp() {
  const orders = useQuery('orders', (db) => query(collection(db, 'orders'), orderBy('created_at', 'desc')), parseOrder)
  const customers = useQuery('customers', (db) => query(collection(db, 'customers')), parseCustomer)
  const skus = useQuery('skus', (db) => query(collection(db, 'skus')), parseSku)

  return (
    <div className="erp">
      <div className="page-heading"><h1>DistroOS</h1></div>
      <Approvals />
      <Panel title="Orders" live={orders} empty="No orders yet.">
        {(rows) => (
          <table aria-labelledby="orders-title">
            <thead>
              <tr>
                <th scope="col">Order</th><th scope="col">Customer</th><th scope="col">Placed (IST)</th>
                <th scope="col">Status</th><th scope="col" className="amount">Total</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((order) => (
                <tr key={`${order.id}:${flash(orders, order.id)}`} data-flash={flash(orders, order.id) > 0}>
                  <th scope="row">{order.id}</th>
                  <td>{order.customerId}</td>
                  <td><time dateTime={order.createdAt.toISOString()}>{dateTime.format(order.createdAt)}</time></td>
                  <td><span className="order-status" data-status={order.status}>{orderStatusLabel(order.status)}</span></td>
                  <td className="amount">{money.format(order.total)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>
      <Panel title="Customers" live={customers} empty="No customers.">
        {(rows) => (
          <table aria-labelledby="customers-title">
            <thead>
              <tr>
                <th scope="col">Retailer</th><th scope="col" className="amount">Outstanding</th>
                <th scope="col" className="amount">Credit limit</th><th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {[...rows].sort((a, b) => a.id.localeCompare(b.id)).map((customer) => (
                <tr key={`${customer.id}:${flash(customers, customer.id)}`} data-flash={flash(customers, customer.id) > 0}>
                  <th scope="row">{customer.name}</th>
                  <td className="amount" data-over={customer.outstanding > customer.creditLimit}>{money.format(customer.outstanding)}</td>
                  <td className="amount">{money.format(customer.creditLimit)}</td>
                  <td>{customer.status.replaceAll('_', ' ')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>
      <Panel title="Inventory" live={skus} empty="No stock records.">
        {(rows) => (
          <table aria-labelledby="inventory-title">
            <thead>
              <tr>
                <th scope="col">Item</th><th scope="col" className="amount">In stock</th>
                <th scope="col" className="amount">Reserved</th><th scope="col" className="amount">Price</th>
              </tr>
            </thead>
            <tbody>
              {[...rows].sort((a, b) => a.id.localeCompare(b.id)).map((sku) => (
                <tr key={`${sku.id}:${flash(skus, sku.id)}`} data-flash={flash(skus, sku.id) > 0}>
                  <th scope="row">{sku.name}</th>
                  <td className="amount">{sku.stock} {sku.unit}</td>
                  <td className="amount">{sku.reserved}</td>
                  <td className="amount">{money.format(sku.price)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>
    </div>
  )
}
