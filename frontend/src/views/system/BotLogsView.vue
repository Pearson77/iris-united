<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue"
import { fetchWebhookLogs, type WebhookLogItem, type WebhookLogsParams } from "@/api/botLogs"
import { useQuerySync } from "@/composables/useQuerySync"
import { useAutoRefresh } from "@/composables/useAutoRefresh"
import PageHeader from "@/components/ui/PageHeader.vue"
import FilterBar from "@/components/ui/FilterBar.vue"
import FilterResultsBar from "@/components/ui/FilterResultsBar.vue"
import DataTable, { type Column } from "@/components/ui/DataTable.vue"
import SelectMenu, { type SelectOption } from "@/components/ui/SelectMenu.vue"
import DatePicker from "@/components/ui/DatePicker.vue"
import ErrorBanner from "@/components/ErrorBanner.vue"
import Icon from "@/components/Icon.vue"
import { formatDateTime } from "@/utils/datetime"

const UPDATE_TYPE_LABELS: Record<string, string> = {
  message_created: "Сообщение",
  message_callback: "Нажатие кнопки",
  bot_started: "Запуск бота",
}
const updateTypeOptions: SelectOption<string>[] = [
  { value: "", label: "Все типы событий" },
  ...Object.entries(UPDATE_TYPE_LABELS).map(([value, label]) => ({ value, label })),
]

// `bot` — исторический короткий id MAX-бота (см. app_logger).
const SOURCE_LABELS: Record<string, string> = { bot: "MAX", telegram: "Telegram" }
const sourceOptions: SelectOption<string>[] = [
  { value: "", label: "Все боты" },
  { value: "bot", label: SOURCE_LABELS.bot },
  { value: "telegram", label: SOURCE_LABELS.telegram },
]

const items = ref<WebhookLogItem[]>([])
const total = ref(0)
const loading = ref(false)
const hasLoaded = ref(false)
const error = ref("")
const expandedId = ref<number | null>(null)
let requestVersion = 0

const search = ref("")
const source = ref("")
const updateType = ref("")
const dateFrom = ref("")
const dateTo = ref("")
const page = ref("1")
const size = ref("25")
const PAGE_SIZE_OPTIONS = [10, 25, 50]
useQuerySync({ q: search, bot: source, type: updateType, from: dateFrom, to: dateTo, page, size })

const pageSize = computed(() => {
  const value = Number(size.value)
  return PAGE_SIZE_OPTIONS.includes(value) ? value : 25
})
const pageNum = computed(() => Math.max(1, Number(page.value) || 1))
const hasActiveFilters = computed(() => Boolean(
  search.value.trim() || source.value || updateType.value || dateFrom.value || dateTo.value,
))

const columns: Column<WebhookLogItem>[] = [
  { key: "received_at", label: "Время", width: "170px" },
  { key: "service", label: "Бот" },
  { key: "update_type", label: "Тип", mobile: "primary" },
  { key: "signature_valid", label: "Подпись" },
  { key: "user_id", label: "Пользователь" },
  { key: "chat_id", label: "Чат", mobile: "hidden" },
  { key: "text", label: "Текст", mobile: "block" },
]

function sourceLabel(value: string): string {
  return SOURCE_LABELS[value] || value || "—"
}

function updateTypeLabel(value: string): string {
  return UPDATE_TYPE_LABELS[value] || "Неизвестное событие"
}

function requestParams(): WebhookLogsParams {
  return {
    limit: pageSize.value,
    offset: (pageNum.value - 1) * pageSize.value,
    service: source.value || undefined,
    update_type: updateType.value || undefined,
    search: search.value.trim() || undefined,
    from_date: dateFrom.value || undefined,
    to_date: dateTo.value || undefined,
  }
}

async function load(silent = false) {
  if (silent && loading.value) return
  const version = ++requestVersion
  if (!silent) {
    loading.value = true
    error.value = ""
  }
  try {
    const response = await fetchWebhookLogs(requestParams())
    if (version !== requestVersion) return
    items.value = response.items
    total.value = response.total
    hasLoaded.value = true
    error.value = ""
  } catch (e) {
    if (version === requestVersion && !silent) {
      error.value = e instanceof Error ? e.message : "Не удалось загрузить вебхуки ботов"
    }
  } finally {
    if (version === requestVersion && !silent) loading.value = false
  }
}

function resetFilters() {
  search.value = ""
  source.value = ""
  updateType.value = ""
  dateFrom.value = ""
  dateTo.value = ""
}

function toggleExpand(id: number) {
  expandedId.value = expandedId.value === id ? null : id
}

function formatJson(value: Record<string, unknown> | null): string {
  return value && Object.keys(value).length ? JSON.stringify(value, null, 2) : "—"
}

watch([search, source, updateType, dateFrom, dateTo], () => {
  expandedId.value = null
  if (pageNum.value !== 1) page.value = "1"
  else void load()
})
watch([page, size], () => {
  expandedId.value = null
  void load()
})

onMounted(() => void load())
useAutoRefresh(() => load(true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <PageHeader title="Вебхуки ботов" description="События, полученные от MAX и Telegram." />

    <FilterBar v-model:search="search" search-placeholder="Поиск по тексту или ключу…">
      <label class="field filter-field">
        <span class="field-label sr-only">Бот</span>
        <SelectMenu v-model="source" :options="sourceOptions" aria-label="Бот" placeholder="Все боты" />
      </label>
      <label class="field filter-field">
        <span class="field-label sr-only">Тип события</span>
        <SelectMenu v-model="updateType" :options="updateTypeOptions" aria-label="Тип события" placeholder="Все типы событий" />
      </label>
      <label class="field filter-field">
        <span class="field-label sr-only">С даты</span>
        <DatePicker v-model="dateFrom" aria-label="С даты" placeholder="С даты" />
      </label>
      <label class="field filter-field">
        <span class="field-label sr-only">По дату</span>
        <DatePicker v-model="dateTo" aria-label="По дату" placeholder="По дату" />
      </label>
    </FilterBar>

    <FilterResultsBar v-if="hasActiveFilters" :count="total" @reset="resetFilters" />
    <ErrorBanner v-if="error" :message="error" @retry="() => load()" />

    <DataTable
      :columns="columns"
      :rows="items"
      :loading="loading && !hasLoaded"
      :page="pageNum"
      :page-size="pageSize"
      :page-size-options="PAGE_SIZE_OPTIONS"
      :total="total"
      :expanded-row-key="expandedId"
      empty-message="Вебхуки не найдены"
      @update:page="(value) => (page = String(value))"
      @update:page-size="(value) => { size = String(value); page = '1' }"
    >
      <template #cell-received_at="{ row }">
        <span class="table-note nowrap">{{ formatDateTime(row.received_at, { seconds: true }) }}</span>
      </template>
      <template #cell-service="{ row }"><span class="table-note">{{ sourceLabel(row.service) }}</span></template>
      <template #cell-update_type="{ row }"><span>{{ updateTypeLabel(row.update_type) }}</span></template>
      <template #cell-signature_valid="{ row }">
        <span :class="row.signature_valid ? 'badge-pass' : 'badge-fail'">{{ row.signature_valid ? "✓" : "✗" }}</span>
      </template>
      <template #cell-user_id="{ row }"><span class="table-note">{{ row.user_id ?? "—" }}</span></template>
      <template #cell-chat_id="{ row }"><span class="table-note">{{ row.chat_id || "—" }}</span></template>
      <template #cell-text="{ row }"><span class="table-note">{{ row.text || "—" }}</span></template>
      <template #actions="{ row }">
        <button
          class="icon-btn icon-btn-sm"
          type="button"
          :title="expandedId === row.id ? 'Скрыть payload' : 'Показать payload'"
          @click="toggleExpand(row.id)"
        >
          <Icon name="chevron-down" :size="16" :style="{ transform: expandedId === row.id ? 'rotate(180deg)' : 'none' }" />
        </button>
      </template>
      <template #expanded="{ row }">
        <pre class="details-json">{{ formatJson(row.raw_json) }}</pre>
      </template>
    </DataTable>
  </div>
</template>

<style scoped>
.details-json {
  margin: 0;
  padding: 12px;
  border-radius: var(--radius-sm);
  background: var(--surface-muted);
  color: var(--muted);
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
