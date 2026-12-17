import type { DailySnapshot } from '../api/stats'

export type TrendPoint = {
  label: string
  value: number
}

export type DeltaRow = {
  direction_source_id: string
  direction_name?: string
  total_applications: number
  plan: number
  priority_1_count: number
  priority_2_count: number
  consent_priority_1_count: number
  consent_priority_2_count: number
  target_plan: number
  target_applications: number
  delta_total: number | null
  delta_plan: number | null
  delta_p1: number | null
  delta_p2: number | null
  delta_consent_p1: number | null
  delta_consent_p2: number | null
  delta_target_plan: number | null
  delta_target_applications: number | null
}

export function aggregateByDate(items: DailySnapshot[], key: keyof DailySnapshot, dateKey: keyof DailySnapshot = 'snapshot_date'): TrendPoint[] {
  const map = new Map<string, number>()
  for (const item of items) {
    const date = String(item[dateKey] ?? '')
    const value = Number(item[key] ?? 0)
    map.set(date, (map.get(date) ?? 0) + value)
  }
  return Array.from(map.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([label, value]) => ({ label: label.slice(5), value }))
}

export function aggregateOriginalsByDate(items: DailySnapshot[]): TrendPoint[] {
  const map = new Map<string, number>()
  for (const item of items) {
    const date = item.snapshot_date
    const value = Number(item.original_priority_1_count ?? 0) + Number(item.original_priority_2_count ?? 0)
    map.set(date, (map.get(date) ?? 0) + value)
  }
  return Array.from(map.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([label, value]) => ({ label: label.slice(5), value }))
}

export function aggregateConsentPrioritiesByDate(items: DailySnapshot[]): TrendPoint[] {
  const map = new Map<string, number>()
  for (const item of items) {
    const date = item.snapshot_date
    const value = Number(item.consent_priority_1_count ?? 0) + Number(item.consent_priority_2_count ?? 0)
    map.set(date, (map.get(date) ?? 0) + value)
  }
  return Array.from(map.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([label, value]) => ({ label: label.slice(5), value }))
}

export function sortSnapshotsByDate(items: DailySnapshot[]): DailySnapshot[] {
  return items.slice().sort((a, b) => a.snapshot_date.localeCompare(b.snapshot_date))
}

// В ряду по одной точке на дату среза, поэтому «неделю назад» — это 7 точек назад.
export const TREND_SUMMARY_LOOKBACK = 7

// Сводка над графиком: последнее значение ряда и его относительное изменение.
// График показывает форму, но не величину — крупное число закрывает этот пробел.
export function trendSummary(
  points: TrendPoint[],
  lookback = TREND_SUMMARY_LOOKBACK,
): { value: number; delta: number | null } | null {
  if (!points.length) return null
  const value = points[points.length - 1].value
  const baseIndex = points.length - 1 - lookback
  const base = baseIndex >= 0 ? points[baseIndex].value : null
  // База — ноль или ряд короче окна: процент был бы бесконечным либо не о чем
  // считать. Показываем только само значение.
  const delta = base != null && base > 0 ? (value - base) / base : null
  return { value, delta }
}

export function buildDeltaRows(range: DailySnapshot[], selectedDate: string): DeltaRow[] {
  const items = range
    .filter((item) => item.snapshot_date <= selectedDate)
    .slice()
    .sort((a, b) => {
      if (a.direction_source_id !== b.direction_source_id) return a.direction_source_id.localeCompare(b.direction_source_id)
      if (a.snapshot_date !== b.snapshot_date) return a.snapshot_date.localeCompare(b.snapshot_date)
      return a.captured_at.localeCompare(b.captured_at)
    })

  const bySource: Record<string, DailySnapshot[]> = {}
  for (const item of items) {
    if (!bySource[item.direction_source_id]) bySource[item.direction_source_id] = []
    bySource[item.direction_source_id].push(item)
  }

  const result: DeltaRow[] = []
  for (const sourceId of Object.keys(bySource).sort()) {
    const snapshots = bySource[sourceId]
    const current = snapshots[snapshots.length - 1]
    // Дельта — изменение за выбранный день. Если свежего среза на эту дату нет
    // (приёмная кампания закончилась, сбор остановлен), показываем последние
    // значения без дельты: разница двух давних срезов выдавала бы себя за
    // сегодняшнюю динамику. База — последний срез предыдущего дня, а не
    // более ранний сбор в тот же день.
    const previous = current.snapshot_date === selectedDate
      ? snapshots.filter((item) => item.snapshot_date < current.snapshot_date).pop() ?? null
      : null
    result.push({
      direction_source_id: current.direction_source_id,
      direction_name: current.direction_name,
      total_applications: current.total_applications,
      plan: current.plan ?? 0,
      priority_1_count: current.priority_1_count,
      priority_2_count: current.priority_2_count,
      consent_priority_1_count: current.consent_priority_1_count,
      consent_priority_2_count: current.consent_priority_2_count,
      target_plan: current.target_plan ?? 0,
      target_applications: current.target_applications,
      delta_total: previous !== null ? current.total_applications - previous.total_applications : null,
      delta_plan: previous !== null ? (current.plan ?? 0) - (previous.plan ?? 0) : null,
      delta_p1: previous !== null ? current.priority_1_count - previous.priority_1_count : null,
      delta_p2: previous !== null ? current.priority_2_count - previous.priority_2_count : null,
      delta_consent_p1: previous !== null ? current.consent_priority_1_count - previous.consent_priority_1_count : null,
      delta_consent_p2: previous !== null ? current.consent_priority_2_count - previous.consent_priority_2_count : null,
      delta_target_plan: null,
      delta_target_applications: null,
    })
  }
  return result
}
