// Structural subdivisions (администрация / кафедры / подразделения) — users-service, schema `users`.
import { deleteJson, getJson, postJson, putJson } from './client'

// Тип отражает логическую структуру института и решает, какие разделы есть в
// карточке: направления подготовки бывают только у кафедры.
//   administration — администрация сайта, директорат, учебный отдел;
//   department     — кафедры и выпускающие кафедры;
//   base_department — базовые кафедры; laboratory — лаборатории;
//   unit           — научные центры и прочие подразделения.
export type SubdivisionType = 'administration' | 'department' | 'base_department' | 'laboratory' | 'unit'

export const SUBDIVISION_TYPE_LABELS: Record<SubdivisionType, string> = {
  administration: 'Администрация',
  department: 'Кафедра',
  base_department: 'Базовая кафедра',
  laboratory: 'Лаборатория',
  unit: 'Подразделение',
}

export function isDepartmentType(type: string | undefined): boolean {
  return type === 'department' || type === 'base_department'
}

export function subdivisionTypeLabel(type: string): string {
  return SUBDIVISION_TYPE_LABELS[type as SubdivisionType] ?? type
}

// Порядок показа: администрация, кафедры, остальные. Бэкенд уже отдаёт списки
// в этом порядке; функция нужна там, где клиент собирает подборку сам.
const TYPE_RANK: Record<string, number> = { administration: 0, department: 1, base_department: 2, laboratory: 3, unit: 4 }

export function compareSubdivisions(
  a: { type: string; name: string; id: number },
  b: { type: string; name: string; id: number },
): number {
  return (
    (TYPE_RANK[a.type] ?? 5) - (TYPE_RANK[b.type] ?? 5) ||
    a.name.localeCompare(b.name, 'ru') ||
    a.id - b.id
  )
}

/** id подразделения и всех, кто подчинён ему по цепочке. */
export function subtreeIds(items: Pick<Subdivision, 'id' | 'parent_id'>[], rootId: number): Set<number> {
  const children = new Map<number, number[]>()
  for (const s of items) {
    if (s.parent_id == null) continue
    const list = children.get(s.parent_id) ?? []
    list.push(s.id)
    children.set(s.parent_id, list)
  }
  const result = new Set<number>([rootId])
  const stack = [rootId]
  while (stack.length) {
    for (const child of children.get(stack.pop()!) ?? []) {
      if (!result.has(child)) {
        result.add(child)
        stack.push(child)
      }
    }
  }
  return result
}

export interface SubdivisionHead {
  id: number
  full_name: string
  avatar_url?: string | null
}

export interface Subdivision {
  mailing_email: string
  id: number
  name: string
  short_name: string
  slug: string
  type: SubdivisionType
  /** Вышестоящее подразделение; null — верх иерархии. */
  parent_id: number | null
  head_profile_id: number | null
  head: SubdivisionHead | null
  /** Сотрудники подразделения — те же, что на его вкладке «Сотрудники». */
  staff_count: number
}

export interface SubdivisionPayload {
  name?: string
  short_name?: string
  type?: SubdivisionType
  slug?: string
  /** Руководитель; null — снять. Меняет только администратор сайта. */
  head_profile_id?: number | null
  /** Вышестоящее; null — верх иерархии. Меняет только глобальный менеджер структуры. */
  parent_id?: number | null
}

export async function fetchSubdivisions(): Promise<{ items: Subdivision[] }> {
  return getJson('/api/users/subdivisions')
}

export async function createSubdivision(data: SubdivisionPayload): Promise<Subdivision> {
  return postJson('/api/users/subdivisions', data)
}

export async function updateSubdivision(id: number, data: SubdivisionPayload): Promise<Subdivision> {
  return putJson(`/api/users/subdivisions/${id}`, data)
}

/** Что удалится вместе с подразделением. Удаляет только администратор сайта. */
export interface SubdivisionDeletionPreview {
  subdivision: Subdivision
  directions: { id: number; name: string }[]
  study_groups: { id: number; title: string }[]
  children: { id: number; name: string }[]
  member_count: number
  warning: string
}

export async function fetchSubdivisionDeletionPreview(id: number): Promise<SubdivisionDeletionPreview> {
  return getJson(`/api/users/subdivisions/${id}/deletion-preview`)
}

/** Бэкенд требует `confirm=true`: удаление каскадное, «случайно» его не запустить. */
export async function deleteSubdivision(id: number): Promise<{ status: string }> {
  return deleteJson(`/api/users/subdivisions/${id}?confirm=true`)
}

