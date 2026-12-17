// Форматирование в разделе «Инициативный студент».

import type { AchievementStatus, ReservationState, Semester } from '@/api/proactive'
import { plural } from '@/views/requests/requestFormat'

export { formatDate, formatDateTime, formatSize, plural } from '@/views/requests/requestFormat'

export function pointsText(value: number): string {
  return `${value} ${plural(value, 'балл', 'балла', 'баллов')}`
}

/** «+5», «−3»: знак всегда виден, минус — типографский. */
export function signedPoints(value: number): string {
  return value > 0 ? `+${value}` : value < 0 ? `−${Math.abs(value)}` : '0'
}

export function semesterLabel(semester: Semester): string {
  return semester.status === 'active' ? `${semester.title} (идёт)` : semester.title
}

export const ACHIEVEMENT_BADGES: Record<AchievementStatus, string> = {
  pending: 'badge-scheduled',
  approved: 'badge-pass',
  rejected: 'badge-fail',
  withdrawn: 'badge-inactive',
}

export const RESERVATION_BADGES: Record<ReservationState, string> = {
  held: 'badge-scheduled',
  committed: 'badge-pass',
  released: 'badge-inactive',
}
