type Fields = Record<string, unknown>

export function toDate(value: unknown): Date | null {
  if (!value || typeof value !== 'object' || !('toDate' in value)) return null
  if (typeof value.toDate !== 'function') return null
  const date: unknown = value.toDate()
  return date instanceof Date && Number.isFinite(date.getTime()) ? date : null
}

const isText = (value: unknown): value is string => typeof value === 'string' && value !== ''
const isInt = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value)

export type Approval = {
  id: string
  orderId: string
  customerId: string
  reason: string
  status: string
  sentVia: string | null
  createdAt: Date
}

export function parseApproval(id: string, data: Fields): Approval | null {
  const createdAt = toDate(data.created_at)
  if (!isText(data.order_id) || !isText(data.status) || !createdAt) return null
  return {
    id,
    orderId: data.order_id,
    customerId: isText(data.customer_id) ? data.customer_id : '',
    reason: isText(data.reason_code) ? data.reason_code : '',
    status: data.status,
    sentVia: isText(data.sent_via) ? data.sent_via : null,
    createdAt,
  }
}

export type Customer = {
  id: string
  name: string
  creditLimit: number
  outstanding: number
  status: string
}

export function parseCustomer(id: string, data: Fields): Customer | null {
  if (!isText(data.name) || !isInt(data.credit_limit) || !isInt(data.outstanding)) return null
  return {
    id,
    name: data.name,
    creditLimit: data.credit_limit,
    outstanding: data.outstanding,
    status: isText(data.status) ? data.status : 'active',
  }
}

export type Sku = { id: string; name: string; unit: string; stock: number; reserved: number; price: number }

export function parseSku(id: string, data: Fields): Sku | null {
  if (
    !isText(data.name) || !isText(data.unit) ||
    !isInt(data.stock) || !isInt(data.reserved) || !isInt(data.price)
  ) return null
  return { id, name: data.name, unit: data.unit, stock: data.stock, reserved: data.reserved, price: data.price }
}
