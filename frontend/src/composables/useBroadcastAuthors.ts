import { ref } from 'vue'
import { fetchProfiles } from '@/api/profiles'
import { shortName } from '@/utils/personName'

// Автор рассылки/шаблона хранится на бэкенде «сырым» `created_by` (тем, чем
// представилась учётка — обычно логином) плюс `created_by_id`. Читаемое
// «Фамилия И.О.» собираем здесь по справочнику профилей.
//
// Справочник грузится один раз на страницу и best-effort: без прав на список людей
// автор просто останется тем, что пришло с рассылкой, — это не повод ломать таблицу.

export interface AuthoredRecord {
  created_by?: string
  created_by_id?: number | null
}

export function useBroadcastAuthors() {
  const namesById = ref<Map<number, string>>(new Map())
  const namesByLogin = ref<Map<string, string>>(new Map())

  async function ensureAuthorNames() {
    if (namesById.value.size || namesByLogin.value.size) return
    try {
      const { items } = await fetchProfiles()
      const byId = new Map<number, string>()
      const byLogin = new Map<string, string>()
      for (const p of items) {
        if (!p.full_name) continue
        byId.set(p.id, p.full_name)
        if (p.username) byLogin.set(p.username, p.full_name)
      }
      namesById.value = byId
      namesByLogin.value = byLogin
    } catch {
      // Нет прав/данных — оставляем как есть.
    }
  }

  function fullAuthorName(item: AuthoredRecord): string | undefined {
    return (
      (item.created_by_id != null ? namesById.value.get(item.created_by_id) : undefined) ??
      (item.created_by ? namesByLogin.value.get(item.created_by) : undefined)
    )
  }

  /** «Фамилия И.О.», «Расписание» для авто-рассылок из шаблона, либо исходное значение. */
  function authorLabel(item: AuthoredRecord): string {
    if (item.created_by === 'scheduler') return 'Расписание'
    return shortName({ full_name: fullAuthorName(item) }) || item.created_by || '—'
  }

  /**
   * Полное ФИО автора для ссылки на его профиль. Пусто, когда ссылку строить не
   * из чего: авто-рассылка из шаблона или человек не нашёлся в справочнике —
   * тогда показывают `authorLabel` текстом.
   */
  function authorName(item: AuthoredRecord): string {
    if (item.created_by === 'scheduler') return ''
    return fullAuthorName(item) ?? ''
  }

  return { ensureAuthorNames, authorLabel, authorName }
}
