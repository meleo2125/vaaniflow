export type DraftLine = {
  skuId: string
  name: string
  qty: number
  unit: string
  price: number
  lineTotal: number
  basis?: string
}
export type Credit = { limit: number; outstanding: number; projected: number }
export type Issue = { code: string; tier: string; message: string }
export type Draft = {
  id: string
  version: number
  state: string
  customerName: string | null
  lines: DraftLine[]
  total: number
  credit: Credit | null
  issues: Issue[]
}

type Fields = Record<string, unknown>
const isRecord = (value: unknown): value is Fields => !!value && typeof value === 'object' && !Array.isArray(value)
const isText = (value: unknown): value is string => typeof value === 'string' && value !== ''
const isInt = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value)

function parseLine(raw: unknown): DraftLine | null {
  if (!isRecord(raw)) return null
  const { sku_id: skuId, name, qty, unit, price, line_total: lineTotal } = raw
  if (!isText(skuId) || !isText(name) || !isText(unit) || !isInt(qty) || !isInt(price) || !isInt(lineTotal)) {
    return null
  }
  return { skuId, name, qty, unit, price, lineTotal, ...(isText(raw.basis) ? { basis: raw.basis } : {}) }
}

function parseIssue(raw: unknown): Issue | null {
  if (!isRecord(raw) || !isText(raw.code) || !isText(raw.tier) || !isText(raw.message)) return null
  return { code: raw.code, tier: raw.tier, message: raw.message }
}

/** The `draft.update` payload, or null when any part of it is malformed. */
export function parseDraft(raw: unknown): Draft | null {
  if (!isRecord(raw)) return null
  const lines = Array.isArray(raw.lines) ? raw.lines.map(parseLine) : null
  const issues = Array.isArray(raw.issues) ? raw.issues.map(parseIssue) : []
  if (
    !isText(raw.draft_id) || !isInt(raw.version) || !isInt(raw.total) ||
    !lines || lines.includes(null) || issues.includes(null)
  ) return null
  const credit = isRecord(raw.credit) &&
    isInt(raw.credit.limit) && isInt(raw.credit.outstanding) && isInt(raw.credit.projected)
    ? { limit: raw.credit.limit, outstanding: raw.credit.outstanding, projected: raw.credit.projected }
    : null
  return {
    id: raw.draft_id,
    version: raw.version,
    state: isText(raw.state) ? raw.state : '',
    customerName: isRecord(raw.customer) && isText(raw.customer.name) ? raw.customer.name : null,
    lines: lines as DraftLine[],
    total: raw.total,
    credit,
    issues: issues as Issue[],
  }
}
