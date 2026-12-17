const numberFormat = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })

export function academicValue(value: number | null | undefined, percent = false): string {
  if (value == null || !Number.isFinite(value)) return 'Нет данных'
  return numberFormat.format(value) + (percent ? ' %' : '')
}

/** These links must point to an authorized group share, never an arbitrary scheme. */
export function academicCloudUrl(value: string | null | undefined): string {
  if (!value) return ''
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && url.hostname === 'cloud.mirea.ru' ? url.href : ''
  } catch {
    return ''
  }
}
