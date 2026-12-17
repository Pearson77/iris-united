// Форматирование в разделе «Наука».

import type { FoundPublication, Publication, SearchJob } from '@/api/science'

export { formatDate, formatDateTime, plural } from '@/views/requests/requestFormat'

/** Уверенность сопоставления в процентах (в портале бывали и доли, и проценты). */
export function confidencePercent(score: number): number {
  const value = score > 1 ? score : score * 100
  return Math.round(Math.max(0, Math.min(100, value)))
}

/** Полосы уверенности, как фильтр «На уточнении» портала. */
export function confidenceBadge(score: number): string {
  const pct = confidencePercent(score)
  if (pct >= 90) return 'badge-pass'
  if (pct >= 75) return 'badge-scheduled'
  return 'badge-fail'
}

export function pages(pub: Pick<Publication, 'pages_from' | 'pages_to'>): string {
  if (pub.pages_from && pub.pages_to) return `${pub.pages_from}–${pub.pages_to}`
  return pub.pages_from ? String(pub.pages_from) : ''
}

export function doiUrl(doi: string): string {
  return `https://doi.org/${doi}`
}

export const MATCH_METHOD_TITLES: Record<string, string> = {
  strict_full_name: 'точное совпадение имени',
  strict_initials: 'точная фамилия и инициалы',
  orcid: 'по ORCID',
  scopus_id: 'по Scopus Author ID',
  exact_initials_affiliation: 'фамилия, инициал и аффилиация',
  exact_initials: 'фамилия и инициал',
  near_initials: 'близкая фамилия и инициал',
  moderate_initials: 'похожая фамилия и инициал',
  ambiguous_namesake: 'несколько однофамильцев',
  surname_only: 'только фамилия',
}

export function matchMethodTitle(item: FoundPublication): string {
  return MATCH_METHOD_TITLES[item.match_method] ?? ''
}

export const JOB_TITLES: Record<SearchJob['kind'], string> = {
  openalex: 'OpenAlex',
  orcid: 'ORCID сотрудника',
  orcid_all: 'ORCID сотрудников',
  crossref: 'CrossRef по DOI',
  crossref_search: 'CrossRef',
  cyberleninka: 'CyberLeninka',
  enrich: 'Поиск добавленной статьи',
}

export const JOB_STATUS: Record<SearchJob['status'], { title: string; badge: string }> = {
  queued: { title: 'В очереди', badge: 'badge-scheduled' },
  running: { title: 'Идёт поиск', badge: 'badge-scheduled' },
  done: { title: 'Готово', badge: 'badge-pass' },
  failed: { title: 'Ошибка', badge: 'badge-fail' },
}

/** Человеческая сводка итога задания. */
export function jobSummary(job: SearchJob): string {
  const r = job.result as Record<string, number | boolean | string>
  if (job.status === 'failed') return job.error || 'Поиск не удался'
  if (job.status !== 'done') return ''
  const errors = Array.isArray(job.result.errors) ? job.result.errors.length : Number(job.result.errors || job.result.failed || 0)
  if (errors) return `Поиск завершён частично: сбоев ${errors}, новых находок ${r.new_items ?? 0}`
  if (job.kind === 'enrich') return r.ambiguous ? 'Несколько совпадений — требуется проверка' : r.updated ? 'Данные статьи дополнены' : 'Поиск завершён без дополнений'
  if (job.kind === 'crossref') return r.updated ? 'Выходные данные дополнены' : 'Дополнять нечего'
  if (job.kind === 'orcid_all') return `Сотрудников с ORCID: ${r.profiles ?? 0}, новых находок: ${r.new_items ?? 0}`
  return `Просмотрено: ${r.total_fetched ?? 0}, новых находок: ${r.new_items ?? 0}`
}

/** «сегодня, 13:37» / «вчера, 09:10» / «25 окт.» — как «Последняя синхронизация» портала. */
export function humaniseSyncDate(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  const now = new Date()
  const time = d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })
  if (d.toDateString() === now.toDateString()) return `сегодня, ${time}`
  const yesterday = new Date(now)
  yesterday.setDate(yesterday.getDate() - 1)
  if (d.toDateString() === yesterday.toDateString()) return `вчера, ${time}`
  return d.toLocaleDateString('ru-RU', { day: '2-digit', month: 'short' })
}
