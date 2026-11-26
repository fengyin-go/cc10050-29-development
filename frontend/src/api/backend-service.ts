import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

async function postJson<T>(path: string, body: unknown = {}): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return (await response.json()) as T
}

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) throw new Error('核对数据读取失败')
  return (await response.json()) as T
}

// ---- 价格基线核对 / 价格依据单 / 补录 ----

export type QuoteEvaluation = {
  sample_id: number
  identity: string
  product: string
  spec: string
  site: string
  status: string
  raw_price: string
  price: number | null
  price_text: string | null
  in_scope: boolean
  scope_mismatches: string[]
  eligible: boolean
  is_true_zero: boolean
  code: string
  reason: string
  batch?: string
}

export type BasisSheet = {
  basis_no: string
  baseline_id: number
  round: number
  trigger: string
  created_at: string
  confirmed: boolean
  confirmed_at: string | null
  result_code: 'empty' | 'unavailable' | 'zero' | 'priced'
  price_type: string
  baseline_price: number | null
  baseline_price_text: string | null
  is_true_zero: boolean
  adopted_samples: Record<string, unknown>[]
  adopted_identities: string[]
  excluded_samples: Record<string, unknown>[]
  considered_identities: string[]
  explanation: string
}

export type ReviewPayload = {
  ok: boolean
  message?: string
  review?: {
    result_code: string
    candidates: QuoteEvaluation[]
    eligible_quotes: QuoteEvaluation[]
    scope_excluded: QuoteEvaluation[]
    candidate_count: number
    eligible_count: number
    price_text: string | null
    is_true_zero: boolean
    scope: Record<string, string>
  }
  basis?: BasisSheet | null
  rounds?: Record<string, unknown>[]
}

export function fetchBaselineReview(id: number): Promise<ReviewPayload> {
  return getJson<ReviewPayload>(`/api/price_baseline/${id}/review`)
}

export function backfillBaselineSample(
  id: number,
  values: Record<string, string>,
): Promise<ActionResult & { qualification?: QuoteEvaluation }> {
  return postJson(`/api/price_baseline/${id}/backfill`, { values })
}

export function claimCompareBaseline(
  id: number,
  baselineId?: number,
): Promise<ActionResult> {
  return postJson(`/api/price_compare/${id}/claim`, { baseline_id: baselineId ?? null })
}

export function seedScenario(): Promise<ActionResult> {
  return postJson('/api/dev/seed-scenario', {})
}

export function fetchCompareCheck(id: number): Promise<{
  ok: boolean
  check: Record<string, unknown>
  entry: EntryRow
}> {
  return getJson(`/api/price_compare/${id}/baseline-check`)
}
