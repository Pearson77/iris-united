<script lang="ts">
// Column вынесен в обычный <script>, потому что <script setup> не допускает
// export-объявлений. Представления импортируют DataTable и тип Column отдельно.
export interface Column<Row> {
  key: string
  label: string
  sortable?: boolean
  align?: 'left' | 'right' | 'center'
  width?: string
  // Функция форматирования значения по умолчанию (если нет именованного слота).
  format?: (row: Row) => string
  // Роль колонки в карточке на телефоне, где каждая строка становится карточкой:
  // 'primary' — заголовок карточки во всю ширину и без подписи (обычно имя или
  // название), 'block' — длинный текст: подпись сверху, значение во всю ширину
  // и влево (прижатый вправо абзац рвётся по правому краю), 'hidden' —
  // вторичные данные, которые на телефоне не показываем, чтобы карточка не
  // превращалась в анкету. По умолчанию — строка «подпись — значение».
  mobile?: 'primary' | 'block' | 'hidden'
}
</script>

<script setup lang="ts" generic="T">
import { computed, watch } from 'vue'
import LoadingSpinner from '@/components/LoadingSpinner.vue'
import EmptyState from '@/components/EmptyState.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import Icon from '@/components/Icon.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import { useBreakpoint } from '@/composables/useBreakpoint'

// Единая таблица данных: сортировка в заголовках, серверная/клиентская
// пагинация, состояния загрузки и пустоты, адаптив, меню действий строки.
// Родитель контролирует сортировку и страницу (двусторонние emit'ы), сама
// таблица только рисует и сигнализирует.
const props = withDefaults(
  defineProps<{
    columns: Column<T>[]
    rows: T[]
    rowKey?: keyof T | ((row: T) => string | number)
    loading?: boolean
    sortKey?: string
    sortDir?: 'asc' | 'desc'
    emptyMessage?: string
    // Строка кликабельна (эмитит row-click, показывает pointer-курсор).
    clickable?: boolean
    // Пагинация (необязательная).
    page?: number
    pageSize?: number
    total?: number
    // Варианты размера страницы. Если заданы — рядом с пагинацией показывается
    // селектор «На странице»; иначе селектор скрыт.
    pageSizeOptions?: number[]
    // Ключ раскрытой строки. Содержимое рисует именованный слот `expanded`.
    expandedRowKey?: string | number | null
    // Дополнительный класс строки — для состояний самих данных (например,
    // `stale` у источника со сбойной выгрузкой). Стили таких состояний общие и
    // живут в style.css рядом с остальными правилами таблицы.
    rowClass?: (row: T) => string | undefined
  }>(),
  {
    loading: false,
    sortDir: 'asc',
    emptyMessage: 'Ничего не найдено',
    clickable: false,
    page: 1,
    pageSize: 0,
    total: 0,
    pageSizeOptions: () => [],
  },
)

const emit = defineEmits<{
  (e: 'sort', key: string): void
  (e: 'update:page', page: number): void
  (e: 'update:pageSize', size: number): void
  (e: 'row-click', row: T): void
}>()

// Тип-обёртка для индексации строки по строковому ключу колонки (интерфейсы
// без index-signature не индексируются напрямую).
function asRecord(row: T): Record<string, unknown> {
  return row as Record<string, unknown>
}

function keyOf(row: T, index: number): string | number {
  if (typeof props.rowKey === 'function') return props.rowKey(row)
  if (props.rowKey) return row[props.rowKey] as string | number
  return (asRecord(row).id as string | number) ?? index
}

function cell(row: T, col: Column<T>): unknown {
  return asRecord(row)[col.key]
}

function onSort(col: Column<T>) {
  if (col.sortable) emit('sort', col.key)
}

function sortButtonLabel(col: Column<T>): string {
  if (props.sortKey !== col.key) return `Сортировать по столбцу «${col.label}»`
  const currentDirection = props.sortDir === 'asc' ? 'по возрастанию' : 'по убыванию'
  const nextDirection = props.sortDir === 'asc' ? 'по убыванию' : 'по возрастанию'
  return `${col.label}: сейчас ${currentDirection}, изменить на ${nextDirection}`
}

function onRowKeydown(event: KeyboardEvent, row: T) {
  if (!props.clickable || event.target !== event.currentTarget) return
  if (event.key !== 'Enter' && event.key !== ' ') return
  event.preventDefault()
  emit('row-click', row)
}

// --- Телефон: строки-карточки (разметка — в style.css, блок «Адаптивная таблица») ---
const { isPhone } = useBreakpoint()

const visibleColumns = computed(() =>
  isPhone.value ? props.columns.filter((col) => col.mobile !== 'hidden') : props.columns,
)

function cellClass(col: Column<T>) {
  return {
    'td-primary': col.mobile === 'primary',
    'td-block': col.mobile === 'block',
  }
}

// Заголовков колонок у карточек нет, поэтому сортировка — отдельным списком над
// ними. Направление меняет повторный emit той же колонки, как клик по заголовку.
const sortOptions = computed<SelectOption<string>[]>(() =>
  props.columns.filter((col) => col.sortable).map((col) => ({ value: col.key, label: col.label })),
)
const showPhoneSort = computed(() => isPhone.value && sortOptions.value.length > 0 && props.rows.length > 1)

function onPhoneSort(key: string) {
  if (key && key !== props.sortKey) emit('sort', key)
}

function toggleSortDirection() {
  if (props.sortKey) emit('sort', props.sortKey)
}

function toNonNegativeInteger(value: number): number {
  return Number.isFinite(value) ? Math.max(0, Math.floor(value)) : 0
}

const normalizedTotal = computed(() => toNonNegativeInteger(props.total))
const normalizedPageSize = computed(() => toNonNegativeInteger(props.pageSize))
const totalPages = computed(() =>
  normalizedPageSize.value > 0 && normalizedTotal.value > 0
    ? Math.ceil(normalizedTotal.value / normalizedPageSize.value)
    : 1,
)
const currentPage = computed(() => toNonNegativeInteger(props.page) || 1)
const showPager = computed(() => totalPages.value > 1)

// Если URL указывает на уже не существующую страницу (например, после
// удаления последних записей), просим родителя реально загрузить последнюю.
// Визуально подменять номер нельзя: показанные строки относятся к запросу
// родителя, а не к вычисленному здесь номеру.
watch(
  [currentPage, totalPages, normalizedTotal, () => props.loading],
  ([page, lastPage, total, loading]) => {
    if (!loading && total > 0 && page > lastPage) emit('update:page', lastPage)
  },
)

// «Показано X–Y из Z»: сколько именно строк сейчас на экране. Конец диапазона
// считаем по фактическому числу строк, а не по page*pageSize — на последней
// странице она короче, а при серверной пагинации может быть короче на любой.
const rangeStart = computed(() =>
  normalizedTotal.value > 0
    ? (currentPage.value - 1) * normalizedPageSize.value + 1
    : 0,
)
const rangeEnd = computed(() =>
  Math.min(rangeStart.value + Math.max(0, props.rows.length - 1), normalizedTotal.value),
)
const showRange = computed(
  () =>
    normalizedPageSize.value > 0 &&
    normalizedTotal.value > 0 &&
    props.rows.length > 0 &&
    rangeStart.value <= normalizedTotal.value,
)

// Номера страниц с окном вокруг текущей: 1 … 4 5 6 … 20. Без окна длинные
// таблицы (сотни страниц) разносили бы вёрстку пейджера.
const WINDOW = 1
type PageSlot = number | 'gap-left' | 'gap-right'
const pageSlots = computed<PageSlot[]>(() => {
  const last = totalPages.value
  if (last <= 7) return Array.from({ length: last }, (_, i) => i + 1)

  let from = Math.max(2, currentPage.value - WINDOW)
  let to = Math.min(last - 1, currentPage.value + WINDOW)
  // У краёв сохраняем полезное окно из четырёх последовательных страниц:
  // иначе на первой странице между «2» и последней сразу возникал большой разрыв.
  if (currentPage.value <= 3) to = 4
  if (currentPage.value >= last - 2) from = last - 3
  const slots: PageSlot[] = [1]
  if (from > 2) slots.push('gap-left')
  for (let p = from; p <= to; p += 1) slots.push(p)
  if (to < last - 1) slots.push('gap-right')
  slots.push(last)
  return slots
})

// Селектор размера страницы показываем, только когда он что-то меняет — то есть
// строк больше, чем наименьший из вариантов (иначе всё умещается на одной).
const validPageSizes = computed(() =>
  [...new Set(props.pageSizeOptions.map(toNonNegativeInteger).filter((size) => size > 0))].sort(
    (a, b) => a - b,
  ),
)
const sizeSelectOptions = computed<SelectOption<number>[]>(() =>
  validPageSizes.value.map((n) => ({ value: n, label: String(n) })),
)
const showSizeSelector = computed(
  () => validPageSizes.value.length > 0 && normalizedTotal.value > validPageSizes.value[0],
)
const showPagination = computed(
  () => props.rows.length > 0 && (showRange.value || showPager.value || showSizeSelector.value),
)
const paginationAnnouncement = computed(() => {
  if (props.loading) return `Загрузка страницы ${currentPage.value} из ${totalPages.value}`
  if (!showRange.value) return ''
  return `Страница ${currentPage.value} из ${totalPages.value}. Показано с ${rangeStart.value} по ${rangeEnd.value} из ${normalizedTotal.value}`
})

function goTo(page: number) {
  if (props.loading || page < 1 || page > totalPages.value || page === currentPage.value) return
  emit('update:page', page)
}
</script>

<template>
  <div class="data-table-wrap" :aria-busy="loading">
    <div v-if="showPhoneSort" class="data-table-sort">
      <SelectMenu
        :model-value="sortKey ?? ''"
        :options="sortOptions"
        placeholder="Сортировка"
        aria-label="Сортировка"
        @update:model-value="(key) => onPhoneSort(String(key))"
      />
      <button
        class="icon-btn"
        type="button"
        :disabled="!sortKey"
        :aria-label="sortDir === 'asc' ? 'Сортировать по убыванию' : 'Сортировать по возрастанию'"
        @click="toggleSortDirection"
      >
        <Icon
          name="chevron-down"
          :size="18"
          :style="{ transform: sortDir === 'asc' ? 'rotate(180deg)' : 'none' }"
        />
      </button>
    </div>

    <Skeleton v-if="loading && !rows.length" variant="table" :rows="6" />
    <EmptyState v-else-if="!rows.length" :message="emptyMessage" />

    <div v-else class="table-shell">
      <LoadingSpinner
        v-if="loading"
        class="table-loading-indicator"
        message="Обновляем…"
        role="status"
        aria-live="polite"
      />
      <table class="data-table">
        <thead>
          <tr>
            <th
              v-for="col in visibleColumns"
              :key="col.key"
              :style="{ textAlign: col.align || 'left', width: col.width }"
              :class="{ 'th-sortable': col.sortable }"
              :aria-sort="sortKey === col.key ? (sortDir === 'asc' ? 'ascending' : 'descending') : undefined"
            >
              <button
                v-if="col.sortable"
                class="th-sort-button"
                type="button"
                :aria-label="sortButtonLabel(col)"
                @click="onSort(col)"
              >
                {{ col.label }}
                <Icon
                  v-if="sortKey === col.key"
                  name="chevron-down"
                  :size="14"
                  :style="{ transform: sortDir === 'asc' ? 'rotate(180deg)' : 'none' }"
                />
              </button>
              <span v-else class="th-inner">
                {{ col.label }}
              </span>
            </th>
            <th v-if="$slots.actions" style="width: 48px" aria-label="Действия"></th>
          </tr>
        </thead>
        <tbody>
          <template v-for="(row, index) in rows" :key="keyOf(row, index)">
            <tr
              :class="[{ 'row-clickable': clickable }, rowClass?.(row)]"
              :tabindex="clickable ? 0 : undefined"
              @click="clickable && emit('row-click', row)"
              @keydown="onRowKeydown($event, row)"
            >
              <td
                v-for="col in visibleColumns"
                :key="col.key"
                :class="cellClass(col)"
                :style="!isPhone && col.align ? { textAlign: col.align } : undefined"
                :data-label="col.label"
              >
                <slot :name="`cell-${col.key}`" :row="row">
                  {{ col.format ? col.format(row) : (cell(row, col) ?? '—') }}
                </slot>
              </td>
              <td v-if="$slots.actions" class="cell-actions" @click.stop>
                <slot name="actions" :row="row" />
              </td>
            </tr>
            <tr v-if="$slots.expanded && expandedRowKey === keyOf(row, index)" class="data-table-expanded">
              <td :colspan="visibleColumns.length + ($slots.actions ? 1 : 0)">
                <slot name="expanded" :row="row" />
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>

    <nav v-if="showPagination" class="pager" aria-label="Навигация по страницам" :aria-busy="loading">
      <span class="pager-announcement" aria-live="polite" aria-atomic="true">
        {{ paginationAnnouncement }}
      </span>
      <span v-if="showRange" class="pager-status table-note">
        Показано {{ rangeStart }}–{{ rangeEnd }} из {{ normalizedTotal }}
      </span>
      <label v-if="showSizeSelector" class="pager-size">
        <SelectMenu
          :model-value="pageSize"
          :options="sizeSelectOptions"
          :disabled="loading"
          aria-label="Строк на странице"
          @update:model-value="(v) => emit('update:pageSize', Number(v))"
        />
        <span class="table-note">На странице</span>
      </label>
      <div v-if="showPager" class="pager-nav">
        <button
          class="pager-btn"
          type="button"
          aria-label="Предыдущая страница"
          :disabled="loading || currentPage <= 1"
          @click="goTo(currentPage - 1)"
        >
          <Icon name="chevron-right" :size="16" class="pager-icon-prev" />
        </button>
        <!-- На телефоне ряд номеров страниц не помещается рядом со стрелками:
             оставляем «N из M», листать — стрелками. -->
        <span v-if="isPhone" class="pager-compact" aria-hidden="true">
          Страница {{ currentPage }} из {{ totalPages }}
        </span>
        <template v-else>
          <template v-for="slot in pageSlots" :key="slot">
            <span v-if="typeof slot === 'string'" class="pager-gap" aria-hidden="true">…</span>
            <button
              v-else
              class="pager-btn pager-page"
              :class="{ 'pager-page-active': slot === currentPage }"
              type="button"
              :disabled="loading"
              :aria-current="slot === currentPage ? 'page' : undefined"
              :aria-label="slot === currentPage ? `Текущая страница, ${slot}` : `Страница ${slot}`"
              @click="goTo(slot)"
            >
              {{ slot }}
            </button>
          </template>
        </template>
        <button
          class="pager-btn"
          type="button"
          aria-label="Следующая страница"
          :disabled="loading || currentPage >= totalPages"
          @click="goTo(currentPage + 1)"
        >
          <Icon name="chevron-right" :size="16" />
        </button>
      </div>
    </nav>
  </div>
</template>

<style scoped>
.pager {
  min-width: 0;
}

.table-shell {
  position: relative;
}

.table-loading-indicator {
  position: absolute;
  z-index: 1;
  top: 8px;
  right: 8px;
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface);
  box-shadow: var(--shadow);
  pointer-events: none;
}

.th-sort-button {
  display: inline-flex;
  align-items: center;
  justify-content: inherit;
  min-height: 32px;
  margin: -6px -8px;
  padding: 6px 8px;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: inherit;
  font: inherit;
  font-weight: inherit;
  cursor: pointer;
  gap: 4px;
  text-align: inherit;
  touch-action: manipulation;
}

.th-sort-button:hover {
  background: var(--surface-muted);
}

.th-sort-button:focus-visible,
.row-clickable:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
  box-shadow: 0 0 0 3px var(--accent-ring);
}

.pager-announcement {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.pager-nav {
  min-width: 0;
}

.pager-btn {
  touch-action: manipulation;
}

.pager-btn:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
  box-shadow: 0 0 0 3px var(--accent-ring);
}

@media (max-width: 760px), (pointer: coarse) {
  .pager-nav {
    gap: 8px;
  }

  .pager-btn {
    min-width: 44px;
    height: 44px;
  }

  .th-sort-button {
    min-height: 44px;
  }

  .pager-size :deep(.select-menu-trigger) {
    min-height: 44px;
    height: 44px;
    touch-action: manipulation;
  }
}

@media (max-width: 760px) {
  .pager {
    align-items: center;
  }

  .pager-status {
    flex: 1 1 auto;
    min-width: 0;
    white-space: normal;
  }

  .pager-size {
    flex: 0 1 auto;
    min-width: 0;
  }

  .pager-nav {
    flex: 1 0 100%;
    justify-content: space-between;
    margin-left: 0;
    max-width: 100%;
  }

  .pager-compact {
    flex: 1 1 auto;
    min-width: 0;
    padding-inline: 4px;
    text-align: center;
    white-space: normal;
    overflow-wrap: anywhere;
  }
}
</style>
