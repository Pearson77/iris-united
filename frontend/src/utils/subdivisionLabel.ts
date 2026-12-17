import { isDepartmentType } from '@/api/subdivisions'

interface SubdivisionLike {
  id: number
  name: string
  short_name?: string | null
  type?: string
  parent_id?: number | null
}

// Короткая подпись подразделения для таблиц и фильтров: кафедра — «Кафедра ИП»,
// остальные — сокращение, если оно задано, иначе полное название.
export function subdivisionShortLabel(subdivision: SubdivisionLike): string {
  const shortName = subdivision.short_name?.trim()
  if (!shortName) return subdivision.name
  return isDepartmentType(subdivision.type) ? `Кафедра ${shortName}` : shortName
}

/**
 * Подразделения сотрудника для показа в списке. Всё, что подчинено кафедре
 * (лаборатории, группы при кафедре), сворачивается в саму кафедру: в столбце
 * достаточно «Кафедра ИП», а её лаборатория — подробность профиля. Порядок
 * сохраняется по первому вхождению, повторы убираются.
 */
export function collapseToDepartments<T extends SubdivisionLike>(
  ids: readonly number[],
  byId: ReadonlyMap<number, T>,
): T[] {
  const result: T[] = []
  const seen = new Set<number>()
  for (const id of ids) {
    let unit = byId.get(id)
    if (!unit) continue
    // Ищем ближайшую кафедру вверх по иерархии; защищаемся от циклов в данных.
    const visited = new Set<number>()
    for (let cursor: T | undefined = unit; cursor && !visited.has(cursor.id); cursor = cursor.parent_id != null ? byId.get(cursor.parent_id) : undefined) {
      visited.add(cursor.id)
      if (isDepartmentType(cursor.type)) {
        unit = cursor
        break
      }
    }
    if (!seen.has(unit.id)) {
      seen.add(unit.id)
      result.push(unit)
    }
  }
  return result
}
