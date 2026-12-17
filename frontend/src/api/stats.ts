import { getJson } from './client'

export type DailySnapshot = {
  direction_source_id: string
  direction_name?: string
  snapshot_date: string
  captured_at: string
  total_applications: number
  priority_1_count: number
  priority_2_count: number
  consent_count: number
  consent_priority_1_count: number
  consent_priority_2_count: number
  original_priority_1_count: number
  original_priority_2_count: number
  plan?: number | null
  target_plan?: number | null
  target_applications: number
  verification_status?: string
}

export type FinalPeriodStats = {
  from: string | null
  to: string | null
  items: DailySnapshot[]
}

export async function getLatestDailyStats(): Promise<{ snapshot: DailySnapshot | null }> {
  return getJson('/api/priem/stats/daily/latest')
}

export async function getDailyRange(from?: string, to?: string, eduLevel?: number): Promise<{ items: DailySnapshot[] }> {
  const params = new URLSearchParams()
  if (from) params.set('from', from)
  if (to) params.set('to', to)
  if (eduLevel !== undefined) params.set('edu_level', String(eduLevel))
  const suffix = params.toString() ? `?${params.toString()}` : ''
  return getJson(`/api/priem/stats/daily/range${suffix}`)
}

export async function getFinalPeriodDailyStats(eduLevel?: number): Promise<FinalPeriodStats> {
  const suffix = eduLevel === undefined ? '' : `?edu_level=${encodeURIComponent(eduLevel)}`
  return getJson(`/api/priem/stats/daily/final-period${suffix}`)
}

export async function getPaidLatestDailyStats(): Promise<{ snapshot: DailySnapshot | null }> {
  return getJson('/api/priem/stats/paid/daily/latest')
}

export async function getPaidDailyRange(from?: string, to?: string, eduLevel?: number): Promise<{ items: DailySnapshot[] }> {
  const params = new URLSearchParams()
  if (from) params.set('from', from)
  if (to) params.set('to', to)
  if (eduLevel !== undefined) params.set('edu_level', String(eduLevel))
  const suffix = params.toString() ? `?${params.toString()}` : ''
  return getJson(`/api/priem/stats/paid/daily/range${suffix}`)
}

export async function getPaidFinalPeriodDailyStats(eduLevel?: number): Promise<FinalPeriodStats> {
  const suffix = eduLevel === undefined ? '' : `?edu_level=${encodeURIComponent(eduLevel)}`
  return getJson(`/api/priem/stats/paid/daily/final-period${suffix}`)
}

export type ComparisonCell = { current: number; baseline: number; delta: number }
export type ComparisonDirection = {
  direction_source_id: string
  direction_name: string
  values: Record<string, ComparisonCell>
}
export type ComparisonResult = {
  snapshot: { snapshot_date: string; source_count: number; baseline_year: number; baseline_date: string } | null
  metrics: string[]
  directions: ComparisonDirection[]
  total: { direction_name: string; values: Record<string, ComparisonCell> } | null
}

export async function getComparison(date?: string, baselineYear?: number): Promise<ComparisonResult> {
  const params = new URLSearchParams()
  if (date) params.set('date_value', date)
  if (baselineYear !== undefined) params.set('baseline_year', String(baselineYear))
  const suffix = params.toString() ? `?${params.toString()}` : ''
  return getJson(`/api/priem/stats/comparison${suffix}`)
}

export async function getPaidComparison(date?: string, baselineYear?: number): Promise<ComparisonResult> {
  const params = new URLSearchParams()
  if (date) params.set('date_value', date)
  if (baselineYear !== undefined) params.set('baseline_year', String(baselineYear))
  const suffix = params.toString() ? `?${params.toString()}` : ''
  return getJson(`/api/priem/stats/paid/comparison${suffix}`)
}

export async function getDirectionDetail(sourceId: string): Promise<{
  source_id: string
  latest: DailySnapshot | null
  items: DailySnapshot[]
}> {
  return getJson(`/api/priem/stats/directions/${encodeURIComponent(sourceId)}`)
}
