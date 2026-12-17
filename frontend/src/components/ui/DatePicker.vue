<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue"
import Icon from "@/components/Icon.vue"
import { useBreakpoint } from "@/composables/useBreakpoint"
import { lockScroll, unlockScroll } from "@/utils/scrollLock"

interface CalendarDay {
  date: Date
  iso: string
  day: number
  inMonth: boolean
}

const props = withDefaults(
  defineProps<{
    modelValue: string
    placeholder?: string
    ariaLabel?: string
    disabled?: boolean
    includeTime?: boolean
    min?: string
    max?: string
  }>(),
  {
    placeholder: "Выберите дату",
    ariaLabel: "Выберите дату",
    disabled: false,
    includeTime: false,
    min: "",
    max: "",
  },
)

const emit = defineEmits<{
  "update:modelValue": [value: string]
}>()

const MONTHS = [
  "Январь",
  "Февраль",
  "Март",
  "Апрель",
  "Май",
  "Июнь",
  "Июль",
  "Август",
  "Сентябрь",
  "Октябрь",
  "Ноябрь",
  "Декабрь",
]
const WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

const open = ref(false)
const trigger = ref<HTMLButtonElement | null>(null)
const selectedButton = ref<HTMLButtonElement | null>(null)
const panelStyle = ref<Record<string, string>>({})
const viewDate = ref(startOfMonth(dateFromValue(props.modelValue) ?? new Date()))
const draftDate = ref(datePart(props.modelValue))
const draftTime = ref(timePart(props.modelValue) || "09:00")

function pad(value: number): string {
  return String(value).padStart(2, "0")
}

function toIso(date: Date): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

function datePart(value: string): string {
  const match = /^(\d{4}-\d{2}-\d{2})/.exec(value)
  return match?.[1] ?? ""
}

function timePart(value: string): string {
  const match = /T(\d{2}:\d{2})/.exec(value)
  return match?.[1] ?? ""
}

function parseIso(value: string): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value)
  if (!match) return null
  const date = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
  return toIso(date) === value ? date : null
}

function dateFromValue(value: string): Date | null {
  return parseIso(datePart(value))
}

function startOfMonth(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), 1)
}

const displayValue = computed(() => {
  const selected = dateFromValue(props.modelValue)
  if (!selected) return props.placeholder
  const label = `${pad(selected.getDate())}.${pad(selected.getMonth() + 1)}.${selected.getFullYear()}`
  return props.includeTime && timePart(props.modelValue) ? `${label}, ${timePart(props.modelValue)}` : label
})

const monthLabel = computed(() => `${MONTHS[viewDate.value.getMonth()]} ${viewDate.value.getFullYear()}`)

const days = computed<CalendarDay[]>(() => {
  const first = startOfMonth(viewDate.value)
  const mondayOffset = (first.getDay() + 6) % 7
  const cursor = new Date(first.getFullYear(), first.getMonth(), 1 - mondayOffset)
  return Array.from({ length: 42 }, (_, index) => {
    const date = new Date(cursor.getFullYear(), cursor.getMonth(), cursor.getDate() + index)
    return {
      date,
      iso: toIso(date),
      day: date.getDate(),
      inMonth: date.getMonth() === first.getMonth(),
    }
  })
})

function isDisabled(iso: string): boolean {
  const min = datePart(props.min)
  const max = datePart(props.max)
  return Boolean((min && iso < min) || (max && iso > max))
}

// На телефоне календарь — лист снизу (класс is-sheet): у поля ему не хватает
// ширины, а открытый вверх он уходил под шапку. Геометрию листа задаёт CSS.
const { isPhone } = useBreakpoint()
let scrollLocked = false

function updatePosition() {
  const el = trigger.value
  if (!el) return
  if (isPhone.value) {
    panelStyle.value = {}
    return
  }
  const rect = el.getBoundingClientRect()
  const gap = 6
  const edge = 8
  const width = Math.min(320, window.innerWidth - edge * 2)
  const estimatedHeight = props.includeTime ? 490 : 420
  const left = Math.min(Math.max(edge, rect.left), Math.max(edge, window.innerWidth - width - edge))
  const spaceBelow = window.innerHeight - rect.bottom
  const openUp = spaceBelow < estimatedHeight && rect.top > spaceBelow
  const style: Record<string, string> = {
    left: `${Math.round(left)}px`,
    width: `${Math.round(width)}px`,
  }
  if (openUp) {
    style.bottom = `${Math.round(window.innerHeight - rect.top + gap)}px`
    style.maxHeight = `${Math.max(220, Math.round(rect.top - gap - edge))}px`
  } else {
    style.top = `${Math.round(rect.bottom + gap)}px`
    style.maxHeight = `${Math.max(220, Math.round(spaceBelow - gap - edge))}px`
  }
  panelStyle.value = style
}

async function openCalendar() {
  if (props.disabled) return
  const selected = dateFromValue(props.modelValue)
  draftDate.value = datePart(props.modelValue)
  draftTime.value = timePart(props.modelValue) || "09:00"
  viewDate.value = startOfMonth(selected ?? new Date())
  open.value = true
  if (isPhone.value && !scrollLocked) {
    lockScroll()
    scrollLocked = true
  }
  updatePosition()
  window.addEventListener("scroll", updatePosition, true)
  window.addEventListener("resize", updatePosition)
  // Перехват на фазе захвата: календарь бывает открыт внутри листа фильтров, и
  // Escape должен закрыть только его, а не лист под ним.
  window.addEventListener("keydown", onWindowKeydown, true)
  await nextTick()
  updatePosition()
  selectedButton.value?.focus()
}

function closeCalendar(refocus = false) {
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

function toggle() {
  open.value ? closeCalendar() : void openCalendar()
}

function onTriggerKeydown(event: KeyboardEvent) {
  if (["Enter", " ", "ArrowDown"].includes(event.key)) {
    event.preventDefault()
    void openCalendar()
  }
}

function onWindowKeydown(event: KeyboardEvent) {
  if (event.key === "Escape") {
    event.preventDefault()
    event.stopPropagation()
    closeCalendar(true)
  }
}

function changeMonth(delta: number) {
  viewDate.value = new Date(viewDate.value.getFullYear(), viewDate.value.getMonth() + delta, 1)
}

function pickDay(day: CalendarDay) {
  if (isDisabled(day.iso)) return
  draftDate.value = day.iso
  viewDate.value = startOfMonth(day.date)
  if (!props.includeTime) {
    emit("update:modelValue", day.iso)
    closeCalendar(true)
  }
}

function pickToday() {
  const today = toIso(new Date())
  if (isDisabled(today)) return
  draftDate.value = today
  viewDate.value = startOfMonth(new Date())
  if (!props.includeTime) {
    emit("update:modelValue", today)
    closeCalendar(true)
  }
}

function confirmDateTime() {
  if (!draftDate.value) return
  emit("update:modelValue", `${draftDate.value}T${draftTime.value || "09:00"}`)
  closeCalendar(true)
}

function clearValue() {
  emit("update:modelValue", "")
  closeCalendar(true)
}

watch(
  () => props.disabled,
  (disabled) => {
    if (disabled) closeCalendar()
  },
)

onBeforeUnmount(() => closeCalendar())
</script>

<template>
  <div class="date-picker" :class="{ 'date-picker-open': open }">
    <button
      ref="trigger"
      type="button"
      class="input select date-picker-trigger"
      :class="{ 'is-placeholder': !datePart(modelValue) }"
      :disabled="disabled"
      :aria-label="ariaLabel"
      aria-haspopup="dialog"
      :aria-expanded="open"
      @click="toggle"
      @keydown="onTriggerKeydown"
    >
      <span class="date-picker-value">{{ displayValue }}</span>
      <span class="date-picker-icon"><Icon name="calendar" :size="17" /></span>
    </button>

    <Teleport to="body">
      <template v-if="open">
        <div class="date-picker-backdrop" :class="{ 'is-sheet': isPhone }" @click="closeCalendar()"></div>
        <section
          class="date-picker-panel"
          :class="{ 'is-sheet': isPhone }"
          role="dialog"
          aria-modal="true"
          :aria-label="ariaLabel"
          :style="panelStyle"
        >
          <div v-if="isPhone" class="sheet-handle" aria-hidden="true"></div>
          <header class="date-picker-header">
            <button type="button" class="date-picker-nav" aria-label="Предыдущий месяц" @click="changeMonth(-1)">
              <Icon name="chevron-right" :size="18" />
            </button>
            <strong>{{ monthLabel }}</strong>
            <button type="button" class="date-picker-nav" aria-label="Следующий месяц" @click="changeMonth(1)">
              <Icon name="chevron-right" :size="18" />
            </button>
          </header>

          <div class="date-picker-weekdays" aria-hidden="true">
            <span v-for="weekday in WEEKDAYS" :key="weekday">{{ weekday }}</span>
          </div>
          <div class="date-picker-grid">
            <button
              v-for="day in days"
              :key="day.iso"
              :ref="(el) => { if (day.iso === draftDate) selectedButton = el as HTMLButtonElement }"
              type="button"
              class="date-picker-day"
              :class="{
                'is-outside': !day.inMonth,
                'is-today': day.iso === toIso(new Date()),
                'is-selected': day.iso === draftDate,
              }"
              :disabled="isDisabled(day.iso)"
              :aria-label="day.iso"
              :aria-pressed="day.iso === draftDate"
              @click="pickDay(day)"
            >
              {{ day.day }}
            </button>
          </div>

          <label v-if="includeTime" class="date-picker-time">
            <span class="field-label">Время</span>
            <input v-model="draftTime" class="input" type="time" />
          </label>

          <footer class="date-picker-footer">
            <button v-if="modelValue" type="button" class="date-picker-action" @click="clearValue">Очистить</button>
            <span v-else></span>
            <div class="date-picker-footer-actions">
              <button type="button" class="date-picker-action" @click="pickToday">Сегодня</button>
              <button v-if="includeTime" type="button" class="date-picker-action is-primary" :disabled="!draftDate" @click="confirmDateTime">
                Готово
              </button>
            </div>
          </footer>
        </section>
      </template>
    </Teleport>
  </div>
</template>
