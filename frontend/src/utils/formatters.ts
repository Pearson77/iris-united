// Используются ТОЛЬКО в сравнении по годам (HistoricalComparisonView). Поэтому у
// consent_priority_1/2 здесь «Подлинник и N приоритет» (эталон изобр. 2/4); в
// ежедневной таблице то же поле подписано «Согласие и N приоритет» (свои подписи).
export const metricLabels: Record<string, string> = {
  total_applications: 'ВСЕГО с квотами и целевиками',
  plan: 'Бюджетных мест',
  priority_1_count: 'Приоритет 1',
  priority_2_count: 'Приоритет 2',
  consent_count: 'С согласием',
  consent_priority_1_count: 'Подлинник и 1 приоритет',
  consent_priority_2_count: 'Подлинник и 2 приоритет',
  target_plan: 'Целевых мест',
  target_applications: 'Заявлений на целевое',
  original_priority_1_count: 'Оригиналы по П1',
  original_priority_2_count: 'Оригиналы по П2',
}

// Подписи метрик платкового сравнения: тот же набор из шести метрик, что и в
// бюджетном (эталон изобр. 4), с платковым заголовком «всего». Остальные ключи
// берутся из metricLabels через formatMetricLabel.
export const paidMetricLabels: Record<string, string> = {
  total_applications: 'ВСЕГО заявлений на платное',
  priority_1_count: 'Приоритет 1',
  priority_2_count: 'Приоритет 2',
  consent_count: 'С согласием',
  consent_priority_1_count: 'Подлинник и 1 приоритет',
  consent_priority_2_count: 'Подлинник и 2 приоритет',
}

export function formatMetricLabel(metric: string, scope: 'budget' | 'paid' = 'budget'): string {
  const labels = scope === 'paid' ? paidMetricLabels : metricLabels
  return labels[metric] ?? metricLabels[metric] ?? metric
}

export function formatDate(value: string): string {
  const date = new Date(`${value}T00:00:00`)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('ru-RU')
}

export function formatDateTime(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString('ru-RU', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      })
}

const WEEKDAY_SHORT = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']

export function describeRecurrence(recurrence: {
  frequency: string
  run_time: string
  days_of_week: number[]
}): string {
  const time = recurrence.run_time
  if (recurrence.frequency === 'weekly') {
    const days = [...(recurrence.days_of_week ?? [])]
      .filter((d) => d >= 0 && d <= 6)
      .sort((a, b) => a - b)
      .map((d) => WEEKDAY_SHORT[d])
    const daysLabel = days.length ? days.join(', ') : '—'
    return `По ${daysLabel} в ${time}`
  }
  return `Каждый день в ${time}`
}

export function formatValue(value: unknown): unknown {
  return value ?? '-'
}

export function formatDelta(value: unknown): string {
  if (value === null || value === undefined) return '-'
  const number = Number(value)
  if (Number.isNaN(number)) return '-'
  return number > 0 ? `+${number}` : String(number)
}

export function deltaClass(value: unknown): string {
  if (value === null || value === undefined) return ''
  const number = Number(value)
  if (Number.isNaN(number) || number === 0) return ''
  return number > 0 ? 'delta-positive' : 'delta-negative'
}
