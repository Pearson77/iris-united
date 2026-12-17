<script setup lang="ts">
import { computed } from "vue"
import Icon from "@/components/Icon.vue"
import type { Dialog } from "@/api/dialogs"
import { formatDateTime } from "@/utils/datetime"
import { dialogChannelLabel } from "@/utils/messengers"
import { roleLabel } from "@/utils/roleLabel"

// Фильтры живут отдельной колонкой (DialogFilters) — здесь только их счётчик и
// кнопка, которая раскрывает их полосой на узком экране, где колонки для них нет.
const props = defineProps<{
  dialogs: Dialog[]
  onlyUnread: boolean
  activeId: number | null
  loading: boolean
  hasMore: boolean
  search: string
  activeFilterCount: number
  filtersOpen: boolean
  canStartDialog: boolean
}>()

const emit = defineEmits<{
  select: [id: number]
  loadMore: []
  "update:search": [value: string]
  "toggle-filters": []
  create: []
}>()

const isEmpty = computed(() => !props.loading && props.dialogs.length === 0)
const emptyText = computed(() =>
  props.search.trim() || props.activeFilterCount ? "По заданным условиям ничего не найдено" : "Переписок пока нет",
)

function channelsLabel(dialog: Dialog): string {
  return dialogChannelLabel(dialog, true)
}

function rowMessage(dialog: Dialog) {
  if (!props.onlyUnread) return dialog.last_message
  return dialog.unread_message ?? { preview: "Сообщение пользователя", at: null, direction: "in" }
}

function subtitle(dialog: Dialog): string {
  const counterpart = dialog.counterpart
  if (!counterpart.is_registered) return `не зарегистрирован · ${channelsLabel(dialog)}`
  const parts = [counterpart.role_name || roleLabel(counterpart.role), counterpart.study_group_title, channelsLabel(dialog)].filter(Boolean)
  return parts.join(" · ") || channelsLabel(dialog)
}

function onScroll(event: Event) {
  if (props.loading || !props.hasMore) return
  const element = event.currentTarget as HTMLElement
  if (element.scrollHeight - element.scrollTop - element.clientHeight <= 160) emit("loadMore")
}
</script>

<template>
  <div class="dialog-list-shell">
    <div class="dialog-list-tools" :class="{ 'dialog-list-tools-create': canStartDialog }">
      <label class="dialog-search">
        <span class="sr-only">Поиск по диалогам</span>
        <Icon class="dialog-search-icon" name="search" :size="17" />
        <input
          class="input dialog-search-input"
          type="search"
          :value="search"
          placeholder="Имя или текст"
          @input="emit('update:search', ($event.target as HTMLInputElement).value)"
        />
      </label>
      <button
        class="icon-btn dialog-filter-toggle"
        :class="{ 'dialog-filter-toggle-active': filtersOpen || activeFilterCount > 0 }"
        type="button"
        aria-label="Фильтры диалогов"
        :aria-expanded="filtersOpen"
        aria-controls="dialog-filter-panel"
        @click="emit('toggle-filters')"
      >
        <Icon name="filter" :size="18" />
        <span v-if="activeFilterCount" class="dialog-filter-count">{{ activeFilterCount }}</span>
      </button>
      <button
        v-if="canStartDialog"
        class="icon-btn dialog-create"
        type="button"
        aria-label="Написать человеку"
        @click="emit('create')"
      >
        <Icon name="plus" :size="20" />
      </button>
    </div>

    <div class="dialog-list" @scroll.passive="onScroll">
      <p v-if="loading && !dialogs.length" class="dialog-list-note table-note">Загрузка…</p>
      <p v-else-if="isEmpty" class="dialog-list-note table-note">{{ emptyText }}</p>

      <button
        v-for="dialog in dialogs"
        :key="dialog.id"
        class="dialog-row"
        :class="{ 'dialog-row-active': dialog.id === activeId }"
        type="button"
        :aria-current="dialog.id === activeId ? 'true' : undefined"
        @click="emit('select', dialog.id)"
      >
        <span class="dialog-row-top">
          <span class="dialog-row-name">
            <span v-if="dialog.admin_help" class="dialog-row-alert" title="Вызван администратор" aria-label="Вызван администратор"></span>
            {{ dialog.counterpart.name || "Без имени" }}
          </span>
          <span class="dialog-row-time table-note">{{ formatDateTime(rowMessage(dialog).at) }}</span>
        </span>
        <span class="dialog-row-bottom">
          <span class="dialog-row-preview table-note">
            <span v-if="rowMessage(dialog).direction === 'out'" class="dialog-row-mark">Вы:</span>
            {{ rowMessage(dialog).preview || "—" }}
          </span>
          <span v-if="dialog.unread_count" class="dialog-row-unread">{{ dialog.unread_count }}</span>
        </span>
        <span class="dialog-row-meta table-note">{{ subtitle(dialog) }}</span>
      </button>
      <p v-if="loading && dialogs.length" class="dialog-list-note table-note">Загружаем ещё…</p>
      <div v-else-if="hasMore" class="dialog-list-more">
        <button class="btn btn-ghost btn-sm" type="button" @click="emit('loadMore')">Показать ещё</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.dialog-list-shell { display: flex; flex: 1; min-height: 0; flex-direction: column; }
.dialog-list-tools { display: grid; grid-template-columns: minmax(0, 1fr) 42px; gap: 8px; padding: 10px; border-bottom: 1px solid var(--border); }
.dialog-create { display: none; }
.dialog-search { position: relative; min-width: 0; }
.dialog-search-icon { position: absolute; z-index: 1; top: 50%; left: 12px; color: var(--muted); transform: translateY(-50%); pointer-events: none; }
.dialog-search-input { width: 100%; min-height: 42px; padding-left: 38px; }
.dialog-filter-toggle { position: relative; width: 42px; height: 42px; }
.dialog-filter-toggle-active { color: var(--accent); border-color: var(--accent); background: var(--accent-soft); }
.dialog-filter-count { position: absolute; top: -5px; right: -5px; min-width: 18px; padding: 0 5px; border: 2px solid var(--surface); border-radius: 999px; background: var(--accent); color: var(--on-accent); font-size: 11px; line-height: 16px; }
.dialog-list-more { display: flex; justify-content: center; padding: 10px; }
.dialog-list { display: flex; flex: 1; min-height: 0; flex-direction: column; overflow-y: auto; }
.dialog-list-note { padding: 16px; margin: 0; }
.dialog-row { display: grid; grid-template-columns: minmax(0, 1fr); gap: 3px; min-width: 0; padding: 10px 12px; border: none; border-bottom: 1px solid var(--border); background: transparent; text-align: left; cursor: pointer; font: inherit; color: inherit; }
.dialog-row:hover { background: var(--surface-muted); }
.dialog-row-active, .dialog-row-active:hover { background: var(--accent-soft); }
.dialog-row-top, .dialog-row-bottom { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
.dialog-row-name { min-width: 0; overflow: hidden; color: var(--heading); font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.dialog-row-time { flex: none; font-size: 12px; }
.dialog-row-preview { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dialog-row-mark { color: var(--muted); }
.dialog-row-alert { display: inline-block; width: 8px; height: 8px; margin-right: 6px; border-radius: 50%; background: var(--danger); vertical-align: middle; }
.dialog-row-unread { flex: none; min-width: 20px; padding: 0 6px; border-radius: 999px; background: var(--accent); color: var(--on-accent); font-size: 12px; line-height: 20px; text-align: center; }
.dialog-row-meta { overflow: hidden; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }

@media (max-width: 760px), (pointer: coarse) {
  .dialog-list-tools { grid-template-columns: minmax(0, 1fr) 44px; }
  .dialog-search-input, .dialog-filter-toggle { min-height: 44px; }
  .dialog-filter-toggle, .dialog-create { width: 44px; height: 44px; }
  .dialog-row { min-height: 68px; }
}

@media (max-width: 760px) {
  .dialog-list-tools-create { grid-template-columns: minmax(0, 1fr) 44px 44px; }
  .dialog-create { display: inline-flex; }
}

/* Шире 900px фильтры и «Написать человеку» стоят в колонке слева от панели и
   всегда на виду — в шапке списка остаётся только поиск. Правило идёт последним:
   иначе его перебивал бы блок (pointer: coarse) выше, и на широком сенсорном
   экране от скрытой кнопки оставалась бы пустая дорожка 44px. */
@media (min-width: 901px) {
  .dialog-list-tools,
  .dialog-list-tools-create { grid-template-columns: minmax(0, 1fr); }
  .dialog-filter-toggle,
  .dialog-create { display: none; }
}
</style>
