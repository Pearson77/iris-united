<script setup lang="ts">
import { computed } from "vue"
import type { DialogChannel } from "@/api/dialogs"

// Фильтры списка диалогов в двух видах:
// - `rail` — колонка слева от области диалогов, вне её рамки. Пункты оформлены как
//   боковые вкладки настроек (SideTabNav): без фона и рамок, выбранный отмечен
//   акцентной полосой слева и цветом текста;
// - `strip` — полоса чипов над списком на узком экране, где колонки нет; её
//   раскрывает кнопка в шапке списка (см. DialogsView).
//
// Обе группы — выбор одного варианта, как у вкладок: у каждой всегда есть
// выбранный пункт, и «почему список пуст» видно без раскрытия панели.
const props = withDefaults(
  defineProps<{
    onlyUnread: boolean
    onlyAdminHelp: boolean
    channel: DialogChannel | null
    telegramEnabled: boolean
    adminHelpPending?: boolean
    layout?: "rail" | "strip"
  }>(),
  { adminHelpPending: false, layout: "rail" },
)

const emit = defineEmits<{
  "update:onlyUnread": [value: boolean]
  "update:onlyAdminHelp": [value: boolean]
  "update:channel": [value: DialogChannel | null]
}>()

type Show = "all" | "unread" | "admin"
type Option<T> = { value: T; label: string }

const showOptions: Array<Option<Show>> = [
  { value: "all", label: "Все" },
  { value: "unread", label: "Непрочитанные" },
  { value: "admin", label: "Ждут администратора" },
]

const channelOptions: Array<Option<DialogChannel | null>> = [
  { value: null, label: "Все" },
  { value: "max", label: "MAX" },
  { value: "telegram", label: "Telegram" },
]

// Бэкенд принимает оба признака независимо; ссылка извне могла включить оба сразу —
// тогда выбранным показываем «Ждут администратора» как более узкий.
const show = computed<Show>(() => (props.onlyAdminHelp ? "admin" : props.onlyUnread ? "unread" : "all"))

function setShow(value: Show) {
  emit("update:onlyUnread", value === "unread")
  emit("update:onlyAdminHelp", value === "admin")
}

const activeCount = computed(
  () => Number(show.value !== "all") + Number(props.telegramEnabled && props.channel !== null),
)

function clearFilters() {
  setShow("all")
  emit("update:channel", null)
}

// Группа — radiogroup: Tab заходит на выбранный пункт, стрелки переключают
// соседние, как у вкладок настроек.
function onKeydown<T>(event: KeyboardEvent, options: Array<Option<T>>, index: number, select: (value: T) => void) {
  const keys: Record<string, number> = {
    ArrowDown: index + 1,
    ArrowRight: index + 1,
    ArrowUp: index - 1,
    ArrowLeft: index - 1,
    Home: 0,
    End: options.length - 1,
  }
  const target = keys[event.key]
  if (target === undefined) return
  event.preventDefault()
  const next = (target + options.length) % options.length
  select(options[next].value)
  const group = (event.currentTarget as HTMLElement).parentElement
  group?.querySelectorAll<HTMLButtonElement>("[role=radio]")[next]?.focus()
}
</script>

<template>
  <div class="dialog-filters-shell" :class="`dialog-filters-${layout}`">
    <div class="dialog-filters-group" role="radiogroup" aria-labelledby="dialog-filters-show">
      <p id="dialog-filters-show" class="dialog-filters-legend">Показывать</p>
      <button
        v-for="(option, index) in showOptions"
        :key="option.value"
        class="dialog-filter"
        :class="{ 'dialog-filter-on': show === option.value }"
        type="button"
        role="radio"
        :aria-checked="show === option.value"
        :tabindex="show === option.value ? 0 : -1"
        @click="setShow(option.value)"
        @keydown="onKeydown($event, showOptions, index, setShow)"
      >
        <span class="dialog-filter-label">{{ option.label }}</span>
        <span
          v-if="option.value === 'admin' && adminHelpPending"
          class="dialog-filter-alert"
          title="Есть переписки, где вызван администратор"
        ></span>
      </button>
    </div>

    <div
      v-if="telegramEnabled"
      class="dialog-filters-group"
      role="radiogroup"
      aria-labelledby="dialog-filters-channel"
    >
      <p id="dialog-filters-channel" class="dialog-filters-legend">Мессенджер</p>
      <button
        v-for="(option, index) in channelOptions"
        :key="option.value ?? 'all'"
        class="dialog-filter"
        :class="{ 'dialog-filter-on': channel === option.value }"
        type="button"
        role="radio"
        :aria-checked="channel === option.value"
        :tabindex="channel === option.value ? 0 : -1"
        @click="emit('update:channel', option.value)"
        @keydown="onKeydown($event, channelOptions, index, (value) => emit('update:channel', value))"
      >
        <span class="dialog-filter-label">{{ option.label }}</span>
      </button>
    </div>

    <button
      v-if="activeCount"
      class="dialog-filters-clear"
      type="button"
      @click="clearFilters"
    >
      Сбросить фильтры
    </button>
  </div>
</template>

<style scoped>
.dialog-filters-shell {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.dialog-filters-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.dialog-filters-legend {
  margin: 0 0 4px;
  padding: 0 10px;
  color: var(--muted);
  font-size: 0.72rem;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}

/* Пункт колонки повторяет SideTabNav один в один: те же рост, отступы, шрифт и
   полоса. Места под полосу (8px слева) оставляет контейнер колонки. */
.dialog-filter {
  position: relative;
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 38px;
  padding: 7px 10px;
  border: none;
  border-radius: var(--radius-xs);
  background: none;
  color: var(--muted);
  font: inherit;
  font-size: 0.92rem;
  font-weight: 500;
  text-align: left;
  cursor: pointer;
  transition: color 0.15s ease, background 0.15s ease;
}

.dialog-filter:hover {
  color: var(--heading);
  background: var(--surface-muted);
}

/* Полоса — псевдоэлементом, а не рамкой: рамка сдвигала бы текст при выборе. */
.dialog-filter::before {
  content: "";
  position: absolute;
  top: 4px;
  bottom: 4px;
  left: -8px;
  width: 2px;
  border-radius: 2px;
  background: transparent;
}

.dialog-filter-on {
  color: var(--heading);
  font-weight: 600;
}

.dialog-filter-on::before {
  background: var(--accent);
}

.dialog-filter:focus-visible {
  outline: none;
  color: var(--heading);
  box-shadow: var(--focus-ring-tight);
}

.dialog-filter-label {
  min-width: 0;
}

.dialog-filter-alert {
  flex: none;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--danger);
}

.dialog-filters-clear {
  align-self: start;
  padding: 2px 10px;
  border: 0;
  background: transparent;
  color: var(--accent);
  font: inherit;
  font-size: 0.84rem;
  cursor: pointer;
}

.dialog-filters-clear:hover {
  text-decoration: underline;
}

/* Полоса над списком: обе группы — рядами чипов, вертикальный столбец съедал бы
   высоту у самого списка. */
.dialog-filters-strip {
  gap: 12px;
  padding: 10px 12px 12px;
}

.dialog-filters-strip .dialog-filters-group {
  flex-direction: row;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.dialog-filters-strip .dialog-filters-legend {
  flex-basis: 100%;
  margin: 0;
  padding: 0;
}

.dialog-filters-strip .dialog-filter {
  min-height: 32px;
  padding: 4px 12px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--surface);
  font-size: 0.88rem;
}

.dialog-filters-strip .dialog-filter::before {
  display: none;
}

.dialog-filters-strip .dialog-filter-on {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
}

.dialog-filters-strip .dialog-filters-clear {
  padding-left: 0;
}

@media (max-width: 760px), (pointer: coarse) {
  .dialog-filters-strip .dialog-filter,
  .dialog-filters-clear {
    min-height: 44px;
  }
}
</style>
