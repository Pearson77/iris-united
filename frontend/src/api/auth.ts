import { getJson, postJson } from './client'

export type LoginPayload = {
  username: string
  password: string
}

export type Identity = {
  user_id: number
  username: string
  // Профиль человека, связанный с учётной записью. Аккаунт всегда привязан к
  // профилю, поэтому здесь приходит его id (совпадает с user_id) и ФИО — их
  // использует шапка и раздел «Мой профиль».
  profile_id?: number | null
  full_name?: string
  surname?: string
  first_name?: string
  patronymic?: string
  roles: string[]
  highest_role: string | null
  // Название старшей роли из базы: у пользовательских ролей русской подписи в
  // словаре фронтенда нет, показывать код вместо названия нельзя.
  highest_role_name?: string | null
  // Курирует ли человек хотя бы одну учебную группу — раздел «Куратору».
  curates_groups?: boolean
  permissions: string[]
  // Ссылка на аватар (ручка users-service, не бакет — бакет приватный). Меняется
  // при каждой загрузке за счёт `?v=<id файла>`, поэтому кэш браузера не мешает.
  avatar_url?: string | null
}

export async function login(payload: LoginPayload): Promise<Identity> {
  return postJson('/api/users/login', payload, { skipRefresh: true })
}

export async function logout(): Promise<{ status: string }> {
  return postJson('/api/users/logout', {}, { skipRefresh: true })
}

export async function me(): Promise<Identity> {
  // Позволяет клиенту выполнить цикл 401 -> обновление токена -> повтор запроса.
  // transparently re-authenticates instead of bouncing to /login.
  return getJson('/api/users/me')
}
