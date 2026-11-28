const STATUS_LABELS = {
  pending_approval: 'Pending approval',
  confirmed: 'Confirmed',
  rejected: 'Rejected',
  undone: 'Undone',
  delivered: 'Delivered',
  delivery_failed: 'Delivery failed',
} as const

type OrderStatus = keyof typeof STATUS_LABELS

export type Order = {
  id: string
  customerId: string
  status: OrderStatus
  total: number
  createdAt: Date
}

function isOrderStatus(value: unknown): value is OrderStatus {
  return typeof value === 'string' && Object.hasOwn(STATUS_LABELS, value)
}

export function orderStatusLabel(status: OrderStatus): string {
  return STATUS_LABELS[status]
}

export function parseOrder(id: string, data: Record<string, unknown>): Order | null {
  const { customer_id: customerId, status, total, created_at: timestamp } = data
  if (
    typeof customerId !== 'string' ||
    !isOrderStatus(status) ||
    typeof total !== 'number' ||
    !Number.isSafeInteger(total) ||
    !timestamp ||
    typeof timestamp !== 'object' ||
    !('toDate' in timestamp) ||
    typeof timestamp.toDate !== 'function'
  ) {
    return null
  }
  const createdAt: unknown = timestamp.toDate()
  if (!(createdAt instanceof Date) || !Number.isFinite(createdAt.getTime())) return null
  return { id, customerId, status, total, createdAt }
}
