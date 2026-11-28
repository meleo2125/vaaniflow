import { useEffect, useState } from 'react'
import { collection, onSnapshot, orderBy, query } from 'firebase/firestore'
import { getDemoFirestore } from '../firestore'
import { orderStatusLabel, parseOrder } from '../orders'
import type { Order } from '../orders'

const money = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  maximumFractionDigits: 0,
})
const dateTime = new Intl.DateTimeFormat('en-IN', {
  dateStyle: 'medium',
  timeStyle: 'short',
  timeZone: 'Asia/Kolkata',
})

type OrdersState =
  | { status: 'loading' | 'error' }
  | { status: 'ready'; orders: Order[]; fromCache: boolean }

export default function Erp() {
  const [state, setState] = useState<OrdersState>({ status: 'loading' })

  useEffect(() => {
    const orders = query(collection(getDemoFirestore(), 'orders'), orderBy('created_at', 'desc'))
    return onSnapshot(
      orders,
      { includeMetadataChanges: true },
      (snapshot) => {
        if (snapshot.empty && snapshot.metadata.fromCache) {
          setState({ status: 'loading' })
          return
        }
        const rows = snapshot.docs
          .map((document) => parseOrder(document.id, document.data()))
          .filter((row) => row !== null)
        setState({ status: 'ready', orders: rows, fromCache: snapshot.metadata.fromCache })
      },
      () => setState({ status: 'error' }),
    )
  }, [])

  return (
    <section aria-labelledby="orders-title">
      <div className="page-heading">
        <h1 id="orders-title">Orders</h1>
        {state.status === 'ready' && (
          <span className="connection" data-live={!state.fromCache}>
            {state.fromCache ? 'Offline' : 'Live'}
          </span>
        )}
      </div>
      {state.status === 'loading' && <p className="panel notice" role="status">Connecting to Firestore…</p>}
      {state.status === 'error' && <p className="panel notice" role="alert">Couldn’t load orders from Firestore.</p>}
      {state.status === 'ready' && (
        state.orders.length === 0
          ? <p className="panel notice">No orders yet.</p>
          : <div className="panel table-scroll" tabIndex={0} role="region" aria-label="Orders table">
              <table aria-labelledby="orders-title">
                <thead>
                  <tr>
                    <th scope="col">Order</th>
                    <th scope="col">Customer</th>
                    <th scope="col">Placed (IST)</th>
                    <th scope="col">Status</th>
                    <th scope="col" className="amount">Total</th>
                  </tr>
                </thead>
                <tbody>
                  {state.orders.map((order) => (
                    <tr key={order.id}>
                      <th scope="row">{order.id}</th>
                      <td>{order.customerId}</td>
                      <td><time dateTime={order.createdAt.toISOString()}>{dateTime.format(order.createdAt)}</time></td>
                      <td><span className="order-status" data-status={order.status}>{orderStatusLabel(order.status)}</span></td>
                      <td className="amount">{money.format(order.total)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
      )}
    </section>
  )
}
