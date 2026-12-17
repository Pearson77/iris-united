<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue"
import { useRoute } from "vue-router"
import { fetchActionLogs, type ActionLogItem, type ActionLogsParams } from "@/api/logs"
import { fetchAuditActors, type AuditActor } from "@/api/profiles"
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
import {
  ACTION_FILTER_OPTIONS,
  ENTITY_FILTER_OPTIONS,
  actionLabel,
  actorTypeLabel,
  entityLabel,
} from "@/utils/actionLogs"
import { formatDateTime } from "@/utils/datetime"

const items = ref<ActionLogItem[]>([])
const profiles = ref<AuditActor[]>([])
const total = ref(0)
const loading = ref(false)
const hasLoaded = ref(false)
const error = ref("")
const expandedId = ref<number | null>(null)
const route = useRoute()
let requestVersion = 0

const search = ref("")
const actionFilter = ref("")
const entityFilter = ref("")
const actorFilter = ref("")
const dateFrom = ref("")
const dateTo = ref("")
const page = ref("1")
const size = ref("25")
const PAGE_SIZE_OPTIONS = [10, 25, 50]
useQuerySync({ q: search, action: actionFilter, entity: entityFilter, user: actorFilter, from: dateFrom, to: dateTo, page, size })

const pageSize = computed(() => {
  const value = Number(size.value)
  return PAGE_SIZE_OPTIONS.includes(value) ? value : 25
})
const pageNum = computed(() => Math.max(1, Number(page.value) || 1))
const hasActiveFilters = computed(() => Boolean(
  search.value.trim() || actionFilter.value || entityFilter.value || actorFilter.value || dateFrom.value || dateTo.value,
))

const actionOptions: SelectOption<string>[] = [
  { value: "", label: "Все действия" },
  ...ACTION_FILTER_OPTIONS,
]
const entityOptions: SelectOption<string>[] = [
  { value: "", label: "Все сущности" },
  ...ENTITY_FILTER_OPTIONS,
]
const profileNames = computed(() => new Map(profiles.value.map((profile) => [profile.id, profile.full_name])))
const maxProfileNames = computed(() => new Map(
  profiles.value.filter((profile) => profile.max_user_id != null).map((profile) => [profile.max_user_id!, profile.full_name]),
))
const telegramProfileNames = computed(() => new Map(
  profiles.value.filter((profile) => profile.telegram_user_id != null).map((profile) => [profile.telegram_user_id!, profile.full_name]),
))
const actorOptions = computed<SelectOption<string>[]>(() => {
  const options: SelectOption<string>[] = [
    { value: "", label: "Все пользователи" },
    { value: "system", label: "Система" },
  ]
  const seen = new Set(options.map((option) => option.value))
  for (const profile of [...profiles.value].sort((a, b) => a.full_name.localeCompare(b.full_name, "ru"))) {
    const value = `profile:${profile.id}`
    if (!seen.has(value)) {
      options.push({ value, label: profile.full_name || `Пользователь #${profile.id}` })
      seen.add(value)
    }
  }
  // Если каталог профилей недоступен текущей роли, пользователи с открытой
  // страницы всё равно остаются доступными в объединённом фильтре.
  for (const item of items.value) {
    if (item.actor_type === "system") continue
    const value = actorFilterValue(item)
    if (value && !seen.has(value)) {
      options.push({ value, label: actorName(item) })
      seen.add(value)
    }
  }
  return options
})

const columns: Column<ActionLogItem>[] = [
  { key: "created_at", label: "Время", width: "170px" },
  { key: "actor", label: "Кто" },
  // На телефоне карточку события ведёт действие, описание идёт абзацем во всю
  // ширину, а сущность скрыта: она повторяется в описании.
  { key: "action", label: "Действие", mobile: "primary" },
  { key: "entity", label: "Сущность", mobile: "hidden" },
  { key: "summary", label: "Описание", mobile: "block" },
]

function actorName(item: ActionLogItem): string {
  if (item.actor_type === "system") return "Система"
  if (item.actor_id != null) {
    const fullName = (
      item.service === "bot"
        ? maxProfileNames.value.get(item.actor_id)
        : item.service === "telegram"
          ? telegramProfileNames.value.get(item.actor_id)
          : profileNames.value.get(item.actor_id)
    )?.trim()
    if (fullName) return fullName
  }
  return item.actor_name.trim() || actorTypeLabel(item.actor_type) || "Пользователь"
}

function actorFilterValue(item: ActionLogItem): string {
  if (item.actor_type === "system") return "system"
  if (item.actor_id != null) return `event:${item.actor_type}:${item.actor_id}`
  return item.actor_name.trim() ? `name:${item.actor_name.trim()}` : ""
}

function requestParams(): ActionLogsParams {
  const params: ActionLogsParams = {
    limit: pageSize.value,
    offset: (pageNum.value - 1) * pageSize.value,
    action: actionFilter.value || undefined,
    entity_type: entityFilter.value || undefined,
    search: search.value.trim() || undefined,
    from_date: dateFrom.value || undefined,
    to_date: dateTo.value || undefined,
  }
  if (actorFilter.value === "system") params.actor_type = "system"
  else if (actorFilter.value.startsWith("profile:")) params.actor_id = Number(actorFilter.value.slice(8))
  else if (actorFilter.value.startsWith("event:")) {
    const [, actorType, actorId] = actorFilter.value.split(":")
    params.actor_type = actorType
    params.actor_id = Number(actorId)
  }
  else if (actorFilter.value.startsWith("name:")) params.actor_name = actorFilter.value.slice(5)
  return params
}

async function load(silent = false) {
  if (silent && loading.value) return
  const version = ++requestVersion
  if (!silent) {
    loading.value = true
    error.value = ""
  }
  try {
    const response = await fetchActionLogs(requestParams())
    if (version !== requestVersion) return
    items.value = response.items
    total.value = response.total
    hasLoaded.value = true
    error.value = ""
  } catch (e) {
    if (version === requestVersion && !silent) {
      error.value = e instanceof Error ? e.message : "Не удалось загрузить журнал"
    }
  } finally {
    if (version === requestVersion && !silent) loading.value = false
  }
}

async function loadProfiles() {
  try {
    profiles.value = (await fetchAuditActors()).items
  } catch {
    profiles.value = []
  }
}

function resetFilters() {
  search.value = ""
  actionFilter.value = ""
  entityFilter.value = ""
  actorFilter.value = ""
  dateFrom.value = ""
  dateTo.value = ""
}

function actorFilterQuery(item: ActionLogItem) {
  return { ...route.query, user: actorFilterValue(item), page: "1" }
}

function actionFilterQuery(item: ActionLogItem) {
  return { ...route.query, action: item.action, page: "1" }
}

function toggleExpand(id: number) {
  expandedId.value = expandedId.value === id ? null : id
}

function isJsonDetail(item: ActionLogItem): boolean {
  return item.details_json !== null && Object.keys(item.details_json).length > 0
}

function formatJson(details: Record<string, unknown> | null): string {
  return details && Object.keys(details).length ? JSON.stringify(details, null, 2) : "—"
}

watch([search, actionFilter, entityFilter, actorFilter, dateFrom, dateTo], () => {
  expandedId.value = null
  if (pageNum.value !== 1) page.value = "1"
  else void load()
})
watch([page, size], () => {
  expandedId.value = null
  void load()
})

onMounted(() => {
  void loadProfiles()
  void load()
})
useAutoRefresh(() => load(true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <PageHeader title="Журнал действий" />

    <FilterBar v-model:search="search" search-placeholder="Поиск по описанию…">
      <label class="field filter-field">
        <span class="field-label sr-only">Действие</span>
        <SelectMenu v-model="actionFilter" :options="actionOptions" aria-label="Действие" placeholder="Все действия" />
      </label>
      <label class="field filter-field">
        <span class="field-label sr-only">Сущность</span>
        <SelectMenu v-model="entityFilter" :options="entityOptions" aria-label="Сущность" placeholder="Все сущности" />
      </label>
      <label class="field filter-field">
        <span class="field-label sr-only">Пользователь</span>
        <SelectMenu v-model="actorFilter" :options="actorOptions" aria-label="Пользователь" placeholder="Все пользователи" />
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
      empty-message="События не найдены"
      @update:page="(value) => (page = String(value))"
      @update:page-size="(value) => { size = String(value); page = '1' }"
    >
      <template #cell-created_at="{ row }">
        <span class="table-note nowrap">{{ formatDateTime(row.created_at, { seconds: true }) }}</span>
      </template>
      <template #cell-actor="{ row }">
        <RouterLink class="table-link filter-link" :to="{ query: actorFilterQuery(row) }">{{ actorName(row) }}</RouterLink>
      </template>
      <template #cell-action="{ row }">
        <RouterLink class="table-link filter-link" :to="{ query: actionFilterQuery(row) }">{{ actionLabel(row.action) }}</RouterLink>
      </template>
      <template #cell-entity="{ row }">
        <span class="table-note">{{ entityLabel(row.entity_type) }}</span>
        <span v-if="row.entity_id !== null" class="table-note"> #{{ row.entity_id }}</span>
      </template>
      <template #cell-summary="{ row }"><span class="table-note">{{ row.summary }}</span></template>
      <template #actions="{ row }">
        <button
          v-if="isJsonDetail(row)"
          class="icon-btn icon-btn-sm"
          type="button"
          :title="expandedId === row.id ? 'Скрыть детали' : 'Показать детали'"
          @click="toggleExpand(row.id)"
        >
          <Icon name="chevron-down" :size="16" :style="{ transform: expandedId === row.id ? 'rotate(180deg)' : 'none' }" />
        </button>
      </template>
      <template #expanded="{ row }">
        <pre class="details-json">{{ formatJson(row.details_json) }}</pre>
      </template>
    </DataTable>
  </div>
</template>

<style scoped>
.filter-link {
  font: inherit;
}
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
