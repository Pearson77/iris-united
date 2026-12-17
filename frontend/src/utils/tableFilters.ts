import { computed, type Ref, type WritableComputedRef } from 'vue'
import type { FilterOption } from '@/components/ui/CheckboxFilter.vue'

// Фильтры таблиц в духе автофильтра Excel: у столбца список значений с
// флажками, можно отметить сколько угодно. Значение фильтра — `null` («все»)
// или массив отмеченных значений (пустой — «ничего»).

// В URL выбор хранится одной строкой через запятую — так в адресе остаются
// прежние параметры (`?sub=12`), и старые ссылки между разделами («Профили →»,
// «Группы →») продолжают открывать отфильтрованную таблицу. Пустой выбор
// кодируется отдельным маркером, иначе он не отличался бы от «все».
const NOTHING = '-'

export function listParam(source: Ref<string>, kind: 'number'): WritableComputedRef<number[] | null>
export function listParam(source: Ref<string>, kind: 'string'): WritableComputedRef<string[] | null>
export function listParam(source: Ref<string>, kind: 'number' | 'string') {
  return computed<(string | number)[] | null>({
    get() {
      const raw = source.value.trim()
      if (!raw) return null
      if (raw === NOTHING) return []
      const parts = raw.split(',').map((part) => part.trim()).filter(Boolean)
      if (kind === 'string') return [...new Set(parts)]
      return [...new Set(parts.map(Number).filter((value) => Number.isInteger(value)))]
    },
    set(value) {
      source.value = value === null ? '' : value.length ? value.join(',') : NOTHING
    },
  })
}

// Описание фильтруемого столбца. `values` — значения строки для этого столбца:
// у сотрудника несколько подразделений, у группы одна кафедра. Пустое значение
// столбец передаёт явным маркером (например, 0 — «не назначен»), чтобы его
// тоже можно было отметить, как «(Пустые)» в Excel.
export interface Facet<Row, V extends string | number = string | number> {
  selected: V[] | null
  values: (row: Row) => readonly V[]
  label: (value: V) => string
  // Порядок вариантов. По умолчанию — по подписи, с числами по значению.
  order?: (a: V, b: V) => number
}

export type Facets<Row> = Record<string, Facet<Row, any>>

function matches<Row>(row: Row, facet: Facet<Row>): boolean {
  if (facet.selected === null) return true
  const selected = facet.selected
  return facet.values(row).some((value) => selected.includes(value))
}

/** Строки, прошедшие все фильтры, кроме `except` (для подсчёта его вариантов). */
export function applyFacets<Row>(rows: readonly Row[], facets: Facets<Row>, except?: string): Row[] {
  const active = Object.entries(facets).filter(([key, facet]) => key !== except && facet.selected !== null)
  if (!active.length) return [...rows]
  return rows.filter((row) => active.every(([, facet]) => matches(row, facet)))
}

/**
 * Варианты столбца `key` — как в Excel: значения, встречающиеся в строках,
 * которые прошли остальные фильтры, и число таких строк у каждого. Уже
 * отмеченные значения остаются в списке даже при нуле строк, иначе снять с
 * них галочку было бы нельзя.
 */
export function facetOptions<Row, V extends string | number>(
  rows: readonly Row[],
  facets: Facets<Row>,
  key: string,
): FilterOption<V>[] {
  const facet = facets[key] as Facet<Row, V>
  const counts = new Map<V, number>()
  for (const row of applyFacets(rows, facets, key)) {
    for (const value of new Set(facet.values(row))) counts.set(value, (counts.get(value) ?? 0) + 1)
  }
  for (const value of facet.selected ?? []) if (!counts.has(value)) counts.set(value, 0)
  // Пустое значение (0 или '') — в конце списка, как «(Пустые)» в Excel.
  const isEmpty = (value: V) => value === 0 || value === ''
  const order = facet.order
    ?? ((a: V, b: V) => Number(isEmpty(a)) - Number(isEmpty(b))
      || facet.label(a).localeCompare(facet.label(b), 'ru', { numeric: true }))
  return [...counts.entries()]
    .sort(([a], [b]) => order(a, b))
    .map(([value, count]) => ({ value, label: facet.label(value), count }))
}

/** Сколько фильтров отличается от «все» — для счётчика на кнопке «Фильтры». */
export function activeFilterCount(...values: (unknown[] | null)[]): number {
  return values.filter((value) => value !== null).length
}
