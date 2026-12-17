// Роли и каталог permissions (users-service). Встроенные роли защищены, а
// дополнительные access-роли можно создавать и настраивать через каталог прав.
import { getJson, postJson, putJson } from './client'

/** Категория права: три секции редактора роли. */
export type PermissionCategory = 'self' | 'unit' | 'global'

/** Домен внутри секции: пользователи, структура, рассылки, приёмная кампания, админ. */
export type PermissionDomain = 'users' | 'structure' | 'broadcasts' | 'admission' | 'events' | 'admin'

export interface PermissionDefinition {
  code: string
  category: PermissionCategory
  domain: PermissionDomain
  resource: string
  action: string
  scope: string
  description: string
  /** Права, которые это право включает; раскрываются сервером. */
  implies: string[]
  display_order: number
  /** `system.admin`: выдаётся только миграцией, в редакторе не показывается. */
  internal: boolean
}

export interface PermissionCatalog {
  items: PermissionDefinition[]
  categories: { key: PermissionCategory; title: string }[]
  domains: { key: PermissionDomain; title: string }[]
}

export interface AuthRole {
  id: number
  code: string
  name: string
  description: string
  /** Порядок показа; не участвует в авторизации. */
  display_order: number
  is_system: boolean
  /** Роль администратора: неизменяема и не показывается в списке назначаемых. */
  is_protected: boolean
  /** Права, выданные роли напрямую. */
  permissions: string[]
  /** Транзитивное замыкание: что роль даёт на самом деле. */
  effective_permissions: string[]
  /** Включённое право -> выбранные права, из-за которых оно включено. */
  implied_permissions: Record<string, string[]>
}

export interface AssignableRole {
  id: number
  code: string
  name: string
  description: string
  display_order?: number
  grants_system_admin: boolean
}

export interface AdminUserRoleRef {
  id: number
  code: string
  name: string
}

export interface AdminUserSubdivisionRef {
  id: number
  name: string
  type: string
}

export interface AdminUser {
  id: number
  username: string
  is_active: boolean
  /** Последний заход на сайт в ISO-8601; `null` — ни разу не входил. */
  last_login_at: string | null
  profile_id: number
  full_name: string
  highest_role: string | null
  roles: AdminUserRoleRef[]
  permissions: string[]
  subdivisions: AdminUserSubdivisionRef[]
  subdivision_ids: number[]
  /** Есть ли привязка мессенджера — сам идентификатор доступен только администратору. */
  has_max_binding: boolean
  has_telegram_binding: boolean
}

export async function fetchAuthRoles(): Promise<{ items: AuthRole[] }> {
  return getJson('/api/users/roles')
}

/** Роли, которые текущий пользователь вправе назначать (для пикера на карточке). */
export async function fetchAssignableRoles(): Promise<{ items: AssignableRole[] }> {
  return getJson('/api/users/roles/assignable')
}

export async function fetchPermissionCatalog(): Promise<PermissionCatalog> {
  return getJson('/api/users/permissions')
}

export interface AuthRoleCreatePayload {
  code: string
  name: string
  description?: string
  permissions: string[]
}

export async function createAuthRole(data: AuthRoleCreatePayload): Promise<AuthRole> {
  return postJson('/api/users/roles', data)
}

/** Заменить набор прав роли. Коды, а не id: код — это контракт, id живёт в БД. */
export async function updateRolePermissions(roleId: number, permissions: string[]): Promise<AuthRole> {
  return putJson(`/api/users/roles/${roleId}/permissions`, { permissions })
}

/** Список учётных записей — только чтение; создание и правка живут на карточке человека. */
export async function fetchAdminUsers(): Promise<{ items: AdminUser[] }> {
  return getJson('/api/users/users')
}
