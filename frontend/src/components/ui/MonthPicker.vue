<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue"
import Icon from "@/components/Icon.vue"
import { useBreakpoint } from "@/composables/useBreakpoint"
import { lockScroll, unlockScroll } from "@/utils/scrollLock"

// Выбор месяца в формате YYYY-MM. Нативный <input type="month"> рисуется
// браузером (а в Firefox и Safari вовсе превращается в текстовое поле), поэтому
// здесь та же панель, что у DatePicker: год в шапке и сетка из двенадцати месяцев.
const props = withDefaults(
  defineProps<{
    modelValue: string
    placeholder?: string
    ariaLabel?: string
    disabled?: boolean
    min?: string
    max?: string
  }>(),
  { placeholder: "Выберите месяц", ariaLabel: "Выберите месяц", disabled: false, min: "", max: "" },
)

const emit = defineEmits<{ "update:modelValue": [value: string] }>()

const MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
const SHORT = ["Янв", "Фев", "Мар", "Апр", "Май", "Июн", "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек"]

const open = ref(false)
const trigger = ref<HTMLButtonElement | null>(null)
const panelStyle = ref<Record<string, string>>({})
const viewYear = ref(yearOf(props.modelValue) ?? new Date().getFullYear())
const { isPhone } = useBreakpoint()
let scrollLocked = false

function yearOf(value: string): number | null {
  const match = /^(\d{4})-(\d{2})$/.exec(value)
  return match ? Number(match[1]) : null
}

function key(year: number, month: number): string {
  return `${year}-${String(month + 1).padStart(2, "0")}`
}

const displayValue = computed(() => {
  const match = /^(\d{4})-(\d{2})$/.exec(props.modelValue)
  return match ? `${MONTHS[Number(match[2]) - 1]} ${match[1]}` : props.placeholder
})
const today = key(new Date().getFullYear(), new Date().getMonth())

function isDisabled(value: string): boolean {
  return Boolean((props.min && value < props.min) || (props.max && value > props.max))
}

function updatePosition() {
  const el = trigger.value
  if (!el) return
  if (isPhone.value) {
    panelStyle.value = {}
    return
  }
  const rect = el.getBoundingClientRect()
  const width = Math.min(300, window.innerWidth - 16)
  const left = Math.min(Math.max(8, rect.left), Math.max(8, window.innerWidth - width - 8))
  const spaceBelow = window.innerHeight - rect.bottom
  const openUp = spaceBelow < 300 && rect.top > spaceBelow
  panelStyle.value = {
    left: `${Math.round(left)}px`,
    width: `${Math.round(width)}px`,
    ...(openUp
      ? { bottom: `${Math.round(window.innerHeight - rect.top + 6)}px` }
      : { top: `${Math.round(rect.bottom + 6)}px` }),
  }
}

function onWindowKeydown(event: KeyboardEvent) {
  if (event.key === "Escape") {
    event.preventDefault()
    event.stopPropagation()
    close(true)
  }
}

async function show() {
  if (props.disabled) return
  viewYear.value = yearOf(props.modelValue) ?? new Date().getFullYear()
  open.value = true
  if (isPhone.value && !scrollLocked) {
    lockScroll()
    scrollLocked = true
  }
  updatePosition()
  window.addEventListener("scroll", updatePosition, true)
  window.addEventListener("resize", updatePosition)
  window.addEventListener("keydown", onWindowKeydown, true)
  await nextTick()
  document.querySelector<HTMLButtonElement>(".month-picker-grid .is-selected, .month-picker-grid button:not(:disabled)")?.focus()
}

function close(refocus = false) {
  if (!open.value) return
  open.value = false
  if (scrollLocked) {
    unlockScroll()
    scrollLocked = false
  }
  window.removeEventListener("scroll", updatePosition, true)
  window.removeEventListener("resize", updatePosition)
  window.removeEventListener("keydown", onWindowKeydown, true)
  if (refocus) trigger.value?.focus()
}

function pick(value: string) {
  if (isDisabled(value)) return
  emit("update:modelValue", value)
  close(true)
}

watch(() => props.disabled, (disabled) => { if (disabled) close() })
onBeforeUnmount(() => close())
</script>

<template>
  <div class="date-picker" :class="{ 'date-picker-open': open }">
    <button
      ref="trigger"
      type="button"
      class="input select date-picker-trigger"
      :class="{ 'is-placeholder': !yearOf(modelValue) }"
      :disabled="disabled"
      :aria-label="ariaLabel"
      aria-haspopup="dialog"
      :aria-expanded="open"
      @click="open ? close() : show()"
    >
      <span class="date-picker-value">{{ displayValue }}</span>
      <span class="date-picker-icon"><Icon name="calendar" :size="17" /></span>
    </button>

    <Teleport to="body">
      <template v-if="open">
        <div class="date-picker-backdrop" :class="{ 'is-sheet': isPhone }" @click="close()"></div>
        <section class="date-picker-panel" :class="{ 'is-sheet': isPhone }" role="dialog" aria-modal="true" :aria-label="ariaLabel" :style="panelStyle">
          <div v-if="isPhone" class="sheet-handle" aria-hidden="true"></div>
          <header class="date-picker-header">
            <button type="button" class="date-picker-nav" aria-label="Предыдущий год" @click="viewYear -= 1">
              <Icon name="chevron-right" :size="18" />
            </button>
            <strong>{{ viewYear }}</strong>
            <button type="button" class="date-picker-nav" aria-label="Следующий год" @click="viewYear += 1">
              <Icon name="chevron-right" :size="18" />
            </button>
          </header>
          <div class="month-picker-grid">
            <button
              v-for="(label, month) in SHORT"
              :key="month"
              type="button"
              class="date-picker-day"
              :class="{ 'is-today': key(viewYear, month) === today, 'is-selected': key(viewYear, month) === modelValue }"
              :disabled="isDisabled(key(viewYear, month))"
              :aria-label="`${MONTHS[month]} ${viewYear}`"
              :aria-pressed="key(viewYear, month) === modelValue"
              @click="pick(key(viewYear, month))"
            >
              {{ label }}
            </button>
          </div>
          <footer class="date-picker-footer">
            <span></span>
            <div class="date-picker-footer-actions">
              <button type="button" class="date-picker-action" :disabled="isDisabled(today)" @click="pick(today)">Текущий месяц</button>
            </div>
          </footer>
        </section>
      </template>
    </Teleport>
  </div>
</template>

<style scoped>
.month-picker-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
  padding: 4px 0 8px;
}

.month-picker-grid .date-picker-day {
  width: 100%;
  aspect-ratio: auto;
  height: 40px;
}
</style>
