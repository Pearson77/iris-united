// Вид затрат обучающегося: подписи и опции для селектов и фильтров.

import type { FundingType } from '@/api/profiles'

// Значения funding_type совпадают с users-service (FUNDING_TYPES).
const FUNDING_LABEL: Record<string, string> = {
  budget: 'Бюджет',
  contract: 'По договору',
}

/** «Бюджет», «По договору»; «—» для незаполненного или неизвестного кода. */
export function fundingTypeLabel(fundingType: FundingType | '' | null | undefined): string {
  if (!fundingType) return '—'
  return FUNDING_LABEL[fundingType] ?? '—'
}

/** Опции для формы: пустое значение — «не указан», его же принимает бэкенд. */
export const FUNDING_TYPE_OPTIONS: { value: FundingType | ''; label: string }[] = [
  { value: '', label: 'Не указан' },
  { value: 'budget', label: 'Бюджет' },
  { value: 'contract', label: 'По договору' },
]

/** Опции для фильтра списка: пустое значение — «все». */
export const FUNDING_TYPE_FILTER_OPTIONS: { value: string; label: string }[] = [
  { value: '', label: 'Все виды затрат' },
  { value: 'budget', label: 'Бюджет' },
  { value: 'contract', label: 'По договору' },
]
