// Личные настройки оформления. Живут отдельно от профиля: тот сериализуется тем
// же кодом в списках и чужих карточках, а это настройка только для себя.
import { getJson, putJson } from './client'

export interface UiPreferences {
  /** '' — выбор не сделан, портал берёт значение по умолчанию. */
  ui_scheme: string
}

export async function fetchPreferences(): Promise<UiPreferences> {
  return getJson('/api/users/me/preferences')
}

export async function savePreferences(data: UiPreferences): Promise<UiPreferences> {
  return putJson('/api/users/me/preferences', data)
}
