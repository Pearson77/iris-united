<script lang="ts">
// Единый выпадающий список приложения. Заменяет нативный <select>, у которого
// открытый список опций рисуется браузером/ОС и не поддаётся стилизации под тему.
// Триггер выглядит как обычное поле (.select), а список опций — тематическая
// панель, вынесенная в <body> через <Teleport>, чтобы её не обрезали
// overflow-контейнеры (панели фильтров, модалки) и перекрытия z-index.
export type SelectValue = string | number | boolean | null

export interface SelectOption<T extends SelectValue = SelectValue> {
  value: T
  label: string
  disabled?: boolean
}
</script>

<script setup lang="ts" generic="T extends SelectValue">
import { computed, nextTick, onBeforeUnmount, onDeactivated, ref, useId, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import BottomSheet from '@/components/ui/BottomSheet.vue'
import { useBreakpoint } from '@/composables/useBreakpoint'

const props = withDefaults(
  defineProps<{
    modelValue: T
    options: SelectOption<T>[]
    placeholder?: string
    disabled?: boolean
    ariaLabel?: string
  }>(),
  { placeholder: 'Выберите…', disabled: false, ariaLabel: undefined },
)

const emit = defineEmits<{
  'update:modelValue': [value: T]
}>()

const open = ref(false)
const trigger = ref<HTMLButtonElement | null>(null)
const panel = ref<HTMLUListElement | null>(null)
const highlighted = ref(-1)
const panelStyle = ref<Record<string, string>>({})
const listId = useId()

const selected = computed(() => props.options.find((o) => o.value === props.modelValue) ?? null)
const displayLabel = computed(() => selected.value?.label ?? props.placeholder)
const isPlaceholder = computed(() => selected.value == null)

// На телефоне список открывается листом снизу: панель у поля там упирается в
// края экрана и в клавиатуру, а опции в ней мельче пальца. Заголовок листа —
// подпись поля, иначе в листе не видно, что именно выбирается.
const { isPhone } = useBreakpoint()
const sheetTitle = computed(() => props.ariaLabel || props.placeholder)

function updatePosition() {
  const el = trigger.value
  if (!el || isPhone.value) return
  const rect = el.getBoundingClientRect()
  const gap = 4
  const maxH = 288
  const spaceBelow = window.innerHeight - rect.bottom
  const spaceAbove = rect.top
  const openUp = spaceBelow < Math.min(maxH, 220) && spaceAbove > spaceBelow
  const width = Math.min(rect.width, window.innerWidth - 16)
  const style: Record<string, string> = {
    left: `${Math.round(Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)))}px`,
    width: `${Math.round(width)}px`,
  }
  if (openUp) {
    style.bottom = `${Math.round(window.innerHeight - rect.top + gap)}px`
    style.maxHeight = `${Math.max(0, Math.round(Math.min(maxH, spaceAbove - gap - 8)))}px`
  } else {
    style.top = `${Math.round(rect.bottom + gap)}px`
    style.maxHeight = `${Math.max(0, Math.round(Math.min(maxH, spaceBelow - gap - 8)))}px`
  }
  panelStyle.value = style
}

function scrollHighlightedIntoView() {
  nextTick(() => {
    const list = panel.value
    if (!list || highlighted.value < 0) return
    const item = list.children[highlighted.value] as HTMLElement | undefined
    item?.scrollIntoView({ block: 'nearest' })
  })
}

async function openMenu() {
  if (props.disabled) return
  open.value = true
  highlighted.value = props.options.findIndex((o) => o.value === props.modelValue && !o.disabled)
  if (highlighted.value < 0) highlighted.value = props.options.findIndex((o) => !o.disabled)
  updatePosition()
  window.addEventListener('scroll', updatePosition, true)
  window.addEventListener('resize', updatePosition)
  await nextTick()
  updatePosition()
  scrollHighlightedIntoView()
}

function closeMenu(refocus = false) {
  if (!open.value) return
  open.value = false
  window.removeEventListener('scroll', updatePosition, true)
  window.removeEventListener('resize', updatePosition)
  if (refocus) trigger.value?.focus()
}

function toggle() {
  open.value ? closeMenu() : openMenu()
}

function pick(option: SelectOption<T>) {
  if (option.disabled) return
  if (option.value !== props.modelValue) emit('update:modelValue', option.value)
  closeMenu(true)
}

function moveHighlight(delta: number) {
  const n = props.options.length
  if (!n) return
  let i = highlighted.value
  for (let step = 0; step < n; step++) {
    i = (i + delta + n) % n
    if (!props.options[i].disabled) {
      highlighted.value = i
      break
    }
  }
  scrollHighlightedIntoView()
}

function moveEdge(from: 'start' | 'end') {
  const n = props.options.length
  const order = from === 'start' ? [...Array(n).keys()] : [...Array(n).keys()].reverse()
  for (const i of order) {
    if (!props.options[i].disabled) {
      highlighted.value = i
      break
    }
  }
  scrollHighlightedIntoView()
}

function onKeydown(event: KeyboardEvent) {
  if (props.disabled) return
  if (!open.value) {
    if (['Enter', ' ', 'ArrowDown', 'ArrowUp'].includes(event.key)) {
      event.preventDefault()
      openMenu()
    }
    return
  }
  switch (event.key) {
    case 'Escape':
      event.preventDefault()
      closeMenu(true)
      break
    case 'ArrowDown':
      event.preventDefault()
      moveHighlight(1)
      break
    case 'ArrowUp':
      event.preventDefault()
      moveHighlight(-1)
      break
    case 'Home':
      event.preventDefault()
      moveEdge('start')
      break
    case 'End':
      event.preventDefault()
      moveEdge('end')
      break
    case 'Enter':
    case ' ':
      event.preventDefault()
      if (highlighted.value >= 0) pick(props.options[highlighted.value])
      break
    case 'Tab':
      closeMenu()
      break
  }
}

// Закрыть список, если поле задизейблили на лету, — чтобы не осталась висящая панель.
watch(
  () => props.disabled,
  (value) => {
    if (value) closeMenu()
  },
)

watch(isPhone, () => closeMenu(true))
watch(() => props.options, () => {
  if (!open.value) return
  highlighted.value = props.options.findIndex((option) => option.value === props.modelValue && !option.disabled)
  if (highlighted.value < 0) highlighted.value = props.options.findIndex((option) => !option.disabled)
})
onDeactivated(() => closeMenu())

onBeforeUnmount(() => {
  window.removeEventListener('scroll', updatePosition, true)
  window.removeEventListener('resize', updatePosition)
})
</script>

<template>
  <div class="select-menu" :class="{ 'select-menu-open': open }">
    <button
      ref="trigger"
      type="button"
      class="select select-menu-trigger"
      :disabled="disabled"
      aria-haspopup="listbox"
      :aria-expanded="open"
      :aria-controls="open ? listId : undefined"
      :aria-activedescendant="open && !isPhone && highlighted >= 0 ? `${listId}-${highlighted}` : undefined"
      :aria-label="ariaLabel"
      @click="toggle"
      @keydown="onKeydown"
    >
      <span class="select-menu-value" :class="{ 'is-placeholder': isPlaceholder }">{{ displayLabel }}</span>
      <Icon name="chevron-down" :size="16" class="select-menu-caret" />
    </button>

    <BottomSheet v-if="isPhone" :open="open" :title="sheetTitle" @close="closeMenu(true)">
      <ul :id="listId" class="sheet-list" role="listbox" :aria-label="sheetTitle">
        <li
          v-for="option in options"
          :key="String(option.value)"
          role="option"
          :aria-selected="option.value === modelValue"
          :aria-disabled="option.disabled"
        >
          <button
            type="button"
            class="sheet-option"
            :class="{ 'is-selected': option.value === modelValue }"
            :disabled="option.disabled"
            @click="pick(option)"
          >
            <span class="sheet-option-label">{{ option.label }}</span>
            <Icon v-if="option.value === modelValue" name="check" :size="18" class="sheet-option-check" />
          </button>
        </li>
      </ul>
    </BottomSheet>

    <Teleport v-else to="body">
      <template v-if="open">
        <div class="select-menu-backdrop" @click="closeMenu()" @wheel.prevent></div>
        <ul :id="listId" ref="panel" class="select-menu-panel" role="listbox" :aria-label="sheetTitle" :style="panelStyle">
          <li
            v-for="(option, i) in options"
            :key="String(option.value)"
            :id="`${listId}-${i}`"
            class="select-menu-option"
            :class="{
              'is-selected': option.value === modelValue,
              'is-highlighted': i === highlighted,
              'is-disabled': option.disabled,
            }"
            role="option"
            :aria-selected="option.value === modelValue"
            :aria-disabled="option.disabled"
            @click="pick(option)"
            @mouseenter="highlighted = option.disabled ? highlighted : i"
          >
            <span class="select-menu-option-label">{{ option.label }}</span>
            <Icon v-if="option.value === modelValue" name="check" :size="16" class="select-menu-check" />
          </li>
        </ul>
      </template>
    </Teleport>
  </div>
</template>
