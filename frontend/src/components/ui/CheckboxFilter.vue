<script lang="ts">
import type { SelectOption } from './SelectMenu.vue'

// Вариант фильтра. `count` — сколько строк таблицы попадает под этот вариант
// при остальных применённых фильтрах (как числа в автофильтре Excel); вариант
// с нулём не прячется, а приглушается, чтобы выбор не «прыгал» под рукой.
export interface FilterOption<T extends string | number = string | number> extends SelectOption<T> {
  count?: number
}

// Открытым бывает только один фильтр: переход к соседнему с клавиатуры
// (Tab → Enter) иначе оставлял бы предыдущую панель висеть поверх.
let closeOpenFilter: (() => void) | null = null
</script>

<script setup lang="ts" generic="T extends string | number">
import { computed, nextTick, onBeforeUnmount, onDeactivated, ref, useId, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import BottomSheet from '@/components/ui/BottomSheet.vue'
import { useBreakpoint } from '@/composables/useBreakpoint'

// Фильтр-список с флажками в духе автофильтра Excel.
//
// Значение: `null` — «Все» (фильтр не применён и пропускает в том числе
// варианты, которых пока нет в списке), массив — только отмеченные варианты,
// пустой массив — ничего. Если отмечены все варианты по одному, значение
// сворачивается обратно в `null`: так «отметил всё» и «не трогал фильтр»
// неотличимы для ссылки и для счётчика применённых фильтров.
//
// Выбор применяется сразу, как у остальных фильтров приложения; «Готово» только
// закрывает панель. Поиск сужает список, и «Выделить всё» тогда действует лишь
// на найденное — как «Выделить все результаты поиска» в Excel.
const props = withDefaults(defineProps<{
  modelValue: T[] | null
  options: FilterOption<T>[]
  allLabel: string
  ariaLabel: string
  // Подпись над полем видна по умолчанию. В строке FilterBar её прячут — там
  // поле подписано текстом «Все …», а в листе фильтров на телефоне подпись
  // снова показывается общим правилом для .field-label.sr-only.
  hideLabel?: boolean
  // Поиск по вариантам: по умолчанию появляется, когда вариантов больше восьми.
  searchable?: boolean
  disabled?: boolean
  // Не показывать число строк у вариантов. Вариант с нулём всё равно
  // приглушается — по нему видно, что под ним ничего нет.
  hideCounts?: boolean
}>(), { hideLabel: false, searchable: undefined, disabled: false, hideCounts: false })
const emit = defineEmits<{ 'update:modelValue': [value: T[] | null] }>()

const open = ref(false)
const query = ref('')
const trigger = ref<HTMLButtonElement | null>(null)
const panel = ref<HTMLDivElement | null>(null)
const style = ref<Record<string, string>>({})
const id = useId()
const { isPhone } = useBreakpoint()

const active = computed(() => props.modelValue !== null)
const selectedOptions = computed(() =>
  props.modelValue === null ? [] : props.options.filter(item => props.modelValue!.includes(item.value)))
// Сводка на кнопке: один-три варианта — первый и «+N», больше — «Выбрано: N из M».
const MANY = 3
const summary = computed(() => {
  if (props.modelValue === null) return props.allLabel
  const count = selectedOptions.value.length
  if (!count) return 'Ничего не выбрано'
  return count > MANY ? `Выбрано: ${count} из ${props.options.length}` : selectedOptions.value[0]!.label
})
const extraCount = computed(() => selectedOptions.value.length > MANY ? 0 : Math.max(0, selectedOptions.value.length - 1))
const title = computed(() => props.modelValue === null ? props.allLabel
  : selectedOptions.value.map(item => item.label).join(', ') || 'Ничего не выбрано')
const triggerLabel = computed(() => `${props.ariaLabel}: ${props.modelValue === null ? props.allLabel
  : `выбрано ${selectedOptions.value.length} из ${props.options.length}`}`)

const showSearch = computed(() => props.searchable ?? props.options.length > 8)
const normalizedQuery = computed(() => query.value.trim().toLocaleLowerCase('ru'))
const visible = computed(() => normalizedQuery.value
  ? props.options.filter(item => item.label.toLocaleLowerCase('ru').includes(normalizedQuery.value))
  : props.options)
const visibleEnabled = computed(() => visible.value.filter(item => !item.disabled))

function selected(value: T) { return props.modelValue === null || props.modelValue.includes(value) }

// Все варианты отмечены — значит, фильтр по сути не применён.
function commit(values: T[]) {
  const all = props.options.length > 0 && props.options.every(item => values.includes(item.value))
  emit('update:modelValue', all ? null : values)
}
function current(): T[] { return props.modelValue === null ? props.options.map(item => item.value) : [...props.modelValue] }

function toggle(value: T) {
  const values = current()
  commit(values.includes(value) ? values.filter(item => item !== value) : [...values, value])
}

function only(value: T) {
  emit('update:modelValue', props.options.length === 1 ? null : [value])
}

const visibleState = computed<'all' | 'some' | 'none'>(() => {
  const items = visibleEnabled.value
  const count = items.filter(item => selected(item.value)).length
  return count === 0 ? 'none' : count === items.length ? 'all' : 'some'
})
const selectAllLabel = computed(() => normalizedQuery.value ? 'Выделить все результаты поиска' : 'Выделить всё')

function toggleVisible() {
  if (!normalizedQuery.value) {
    emit('update:modelValue', props.modelValue === null ? [] : null)
    return
  }
  const values = current()
  const ids = visibleEnabled.value.map(item => item.value)
  commit(visibleState.value === 'all'
    ? values.filter(value => !ids.includes(value))
    : [...new Set([...values, ...ids])])
}

// «Только найденные» — как OK после поиска в Excel: выбор становится ровно
// результатами поиска, остальное снимается.
function onlyVisible() { commit(visibleEnabled.value.map(item => item.value)) }

function reset() { emit('update:modelValue', null) }

// Панель шире поля: длинные подписи (ФИО, названия кафедр) помещаются в
// строку, а «только» и счётчик не наезжают на текст.
const PANEL_MIN_WIDTH = 400

function position() {
  if (!trigger.value || isPhone.value) return
  const rect = trigger.value.getBoundingClientRect()
  const width = Math.min(Math.max(rect.width, PANEL_MIN_WIDTH), window.innerWidth - 24)
  const below = window.innerHeight - rect.bottom - 12
  const upwards = below < 260 && rect.top > below
  style.value = {
    left: `${Math.max(12, Math.min(rect.left, window.innerWidth - width - 12))}px`,
    width: `${width}px`,
    maxHeight: `${Math.max(180, Math.min(440, upwards ? rect.top - 16 : below))}px`,
    ...(upwards ? { bottom: `${window.innerHeight - rect.top + 4}px` } : { top: `${rect.bottom + 4}px` }),
  }
}

function listen(on: boolean) {
  if (on) {
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', keyboard, true)
    window.addEventListener('resize', position)
    window.addEventListener('scroll', position, true)
  } else {
    document.removeEventListener('pointerdown', outside)
    document.removeEventListener('keydown', keyboard, true)
    window.removeEventListener('resize', position)
    window.removeEventListener('scroll', position, true)
  }
}

function close(refocus = false) {
  if (!open.value) return
  if (closeOpenFilter === closeSelf) closeOpenFilter = null
  open.value = false
  query.value = ''
  listen(false)
  if (refocus) trigger.value?.focus()
}
function outside(event: Event) {
  const target = event.target as Node
  if (!trigger.value?.contains(target) && !panel.value?.contains(target)) close()
}

// Стрелки ходят по флажкам панели, Escape закрывает её и возвращает фокус.
function keyboard(event: KeyboardEvent) {
  if (isPhone.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    close(true)
    return
  }
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
  const root = panel.value
  if (!root || !root.contains(document.activeElement)) return
  const boxes = [...root.querySelectorAll<HTMLInputElement>('input[type="checkbox"]:not(:disabled)')]
  if (!boxes.length) return
  event.preventDefault()
  const index = boxes.indexOf(document.activeElement as HTMLInputElement)
  const next = index < 0 ? (event.key === 'ArrowDown' ? 0 : boxes.length - 1)
    : Math.min(boxes.length - 1, Math.max(0, index + (event.key === 'ArrowDown' ? 1 : -1)))
  boxes[next]!.focus()
}

function closeSelf() { close() }

async function toggleMenu() {
  if (props.disabled) return
  if (open.value) { close(); return }
  closeOpenFilter?.()
  closeOpenFilter = closeSelf
  open.value = true
  if (isPhone.value) return
  position()
  listen(true)
  await nextTick()
  position()
  panel.value?.querySelector<HTMLInputElement>('.checkbox-filter-search input, input[type="checkbox"]')?.focus()
}

watch(isPhone, () => close())
watch(() => props.disabled, (value) => { if (value) close() })
onDeactivated(() => close())
onBeforeUnmount(() => close())
</script>

<template>
  <div class="checkbox-filter" :class="{ 'is-active': active, 'is-open': open }">
    <span class="filter-label" :class="{ 'field-label sr-only': hideLabel }">{{ ariaLabel }}</span>
    <button ref="trigger" type="button" class="select filter-trigger" :aria-label="triggerLabel"
      :aria-expanded="open" :aria-controls="open ? id : undefined" aria-haspopup="dialog"
      :disabled="disabled" :title="title" @click="toggleMenu">
      <Icon v-if="active" name="filter" :size="14" class="filter-trigger-icon" />
      <span class="filter-trigger-value">{{ summary }}</span>
      <span v-if="extraCount" class="filter-trigger-badge">+{{ extraCount }}</span>
      <Icon name="chevron-down" :size="16" class="filter-trigger-caret" />
    </button>

    <!-- На десктопе обёртка пуста (панель телепортирована в body), но как
         элемент сетки .checkbox-filter добавила бы строку с gap и сдвинула бы
         таблицу под фильтрами; display: contents убирает её из раскладки. -->
    <component :is="isPhone ? BottomSheet : 'div'" v-if="isPhone || open"
      v-bind="isPhone ? { open, title: ariaLabel } : { class: 'checkbox-filter-portal' }" @close="close(true)">
      <Teleport to="body" :disabled="isPhone">
        <div :id="id" ref="panel" :role="isPhone ? undefined : 'dialog'" :aria-label="ariaLabel"
          class="checkbox-filter-panel" :class="{ 'is-sheet': isPhone }" :style="isPhone ? undefined : style">
          <label v-if="showSearch" class="checkbox-filter-search">
            <Icon name="search" :size="15" class="checkbox-filter-search-icon" />
            <input v-model="query" class="input" type="search" placeholder="Поиск" :aria-label="`Поиск: ${ariaLabel}`" />
          </label>
          <div class="checkbox-filter-list">
            <div v-if="visibleEnabled.length" class="filter-option filter-all-row">
              <label class="filter-all">
                <input type="checkbox" :checked="visibleState === 'all'" :indeterminate="visibleState === 'some'"
                  @change="toggleVisible" />
                <span class="filter-option-label">{{ normalizedQuery ? selectAllLabel : `${selectAllLabel} (${allLabel.toLocaleLowerCase('ru')})` }}</span>
              </label>
              <button v-if="normalizedQuery" type="button" class="filter-option-only is-visible" @click="onlyVisible">только найденные</button>
            </div>
            <div v-for="option in visible" :key="option.value" class="filter-option"
              :class="{ 'is-empty': option.count === 0, 'is-disabled': option.disabled }">
              <label class="filter-option-main">
                <input type="checkbox" :checked="selected(option.value)" :disabled="option.disabled" @change="toggle(option.value)" />
                <span class="filter-option-label">{{ option.label }}</span>
              </label>
              <span v-if="option.count !== undefined && !hideCounts" class="filter-option-count">{{ option.count }}</span>
              <button v-if="!option.disabled && options.length > 1" type="button" class="filter-option-only"
                :aria-label="`Только «${option.label}»`" @click="only(option.value)">только</button>
            </div>
            <p v-if="!options.length" class="checkbox-filter-empty">Нет вариантов для выбранных фильтров.</p>
            <p v-else-if="!visible.length" class="checkbox-filter-empty">Ничего не найдено.</p>
          </div>
          <footer class="checkbox-filter-foot">
            <button type="button" class="btn btn-ghost btn-sm" :disabled="!active" @click="reset">Сбросить</button>
            <button type="button" class="btn btn-primary btn-sm" @click="close(true)">Готово</button>
          </footer>
        </div>
      </Teleport>
    </component>
  </div>
</template>

<style scoped>
.checkbox-filter { min-width: 0; display: grid; gap: 5px; align-content: start; }
.checkbox-filter-portal { display: contents; }
.filter-label { font-size: 0.85rem; font-weight: 600; color: var(--muted); }

.filter-trigger { width: 100%; display: flex; align-items: center; gap: 8px; text-align: left; padding-right: 13px; background-image: none; }
.filter-trigger-value { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.filter-trigger-icon { flex-shrink: 0; color: var(--accent-text); }
.filter-trigger-caret { flex-shrink: 0; color: var(--muted); transition: transform 0.18s ease; }
.is-open .filter-trigger-caret { transform: rotate(180deg); }
.filter-trigger-badge {
  flex-shrink: 0; min-width: 22px; padding: 1px 6px; border-radius: 999px;
  background: var(--accent-soft); color: var(--accent-text); font-size: 0.75rem; font-weight: 700; text-align: center;
}
.is-active .filter-trigger { border-color: var(--accent); background-color: var(--accent-ghost); color: var(--heading); }
.is-open .filter-trigger { border-color: var(--accent); box-shadow: var(--focus-ring-tight); }

.checkbox-filter-panel {
  position: fixed; z-index: 1500; display: flex; flex-direction: column; min-height: 0;
  border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface-solid);
  box-shadow: var(--shadow-strong); animation: select-menu-in 0.13s ease; overflow: hidden;
}
.checkbox-filter-panel.is-sheet { position: static; border: 0; border-radius: 0; box-shadow: none; animation: none; background: transparent; overflow: visible; }

.checkbox-filter-search { position: relative; display: flex; align-items: center; padding: 8px 8px 4px; }
.checkbox-filter-search-icon { position: absolute; left: 19px; color: var(--muted); pointer-events: none; }
.checkbox-filter-search .input { padding-left: 32px; min-height: 36px; height: 36px; }
.is-sheet .checkbox-filter-search { padding: 0 0 8px; }
.is-sheet .checkbox-filter-search-icon { left: 11px; }
.is-sheet .checkbox-filter-search .input { height: 44px; min-height: 44px; }

.checkbox-filter-list { flex: 1 1 auto; min-height: 0; overflow-y: auto; overscroll-behavior: contain; padding: 4px; }
.is-sheet .checkbox-filter-list { padding: 0; overflow: visible; }

.filter-option { display: flex; align-items: center; gap: 6px; border-radius: var(--radius-sm); }
.filter-option:hover, .filter-option:focus-within { background: var(--surface-muted); }
.filter-option-main, .filter-all { flex: 1 1 auto; min-width: 0; display: flex; align-items: flex-start; gap: 10px; padding: 8px; cursor: pointer; }
.filter-option-main input, .filter-all input { margin-top: 1px; }
.filter-option-label { min-width: 0; color: var(--text); font-size: 0.92rem; line-height: 1.3; overflow-wrap: anywhere; }
.filter-all-row { border-bottom: 1px solid var(--border); border-radius: 0; margin-bottom: 4px; }
.filter-all-row:hover, .filter-all-row:focus-within { background: transparent; }
.filter-all { padding-bottom: 10px; }
.filter-all .filter-option-label { font-weight: 600; color: var(--heading); }
.filter-option.is-empty .filter-option-label, .filter-option.is-empty .filter-option-count { color: var(--muted); }
.filter-option.is-disabled .filter-option-main { cursor: not-allowed; }
.filter-option-count { flex-shrink: 0; color: var(--muted); font-size: 0.8rem; font-variant-numeric: tabular-nums; padding-right: 4px; }
.filter-option-only {
  flex-shrink: 0; margin-right: 4px; padding: 2px 8px; border: 0; border-radius: 999px;
  background: transparent; color: var(--accent-text); font: inherit; font-size: 0.78rem; font-weight: 600; cursor: pointer;
  opacity: 0; transition: opacity 0.12s ease, background-color 0.12s ease;
}
.filter-option:hover .filter-option-only, .filter-option:focus-within .filter-option-only, .filter-option-only:focus-visible, .filter-option-only.is-visible { opacity: 1; }
.filter-option-only.is-visible { white-space: nowrap; }
.filter-option-only:hover { background: var(--accent-soft); }
.filter-option-only:focus-visible { outline: none; box-shadow: var(--focus-ring-tight); }
.is-sheet .filter-option-main, .is-sheet .filter-all { padding: 11px 6px; }
.is-sheet .filter-option-only { opacity: 1; padding: 6px 10px; }

.checkbox-filter-empty { margin: 0; padding: 10px 8px; color: var(--muted); font-size: 0.88rem; }
.checkbox-filter-foot { display: flex; justify-content: space-between; gap: 8px; padding: 8px; border-top: 1px solid var(--border); }
.is-sheet .checkbox-filter-foot { position: sticky; bottom: 0; margin-top: 8px; padding: 10px 0 0; background: var(--surface-solid); }
.is-sheet .checkbox-filter-foot .btn { min-height: 44px; flex: 1; }

@media (pointer: coarse) {
  .filter-option-only { opacity: 1; }
}
</style>
