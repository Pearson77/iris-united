<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue"
import { exportConversations } from "@/api/conversations"
import { triggerBase64Download } from "@/utils/downloads"
import { useCan } from "@/composables/useCan"
import { useDirectoryStore } from "@/stores/directory"
import { useStructureStore } from "@/stores/structure"
import { useToast } from "@/composables/useToast"
import { useAutoRefresh } from "@/composables/useAutoRefresh"
import { useQuerySync } from "@/composables/useQuerySync"
import PageHeader from "@/components/ui/PageHeader.vue"
import FilterBar from "@/components/ui/FilterBar.vue"
import FilterResultsBar from "@/components/ui/FilterResultsBar.vue"
import DataTable, { type Column } from "@/components/ui/DataTable.vue"
import ErrorBanner from "@/components/ErrorBanner.vue"
import Icon from "@/components/Icon.vue"
import SelectMenu, { type SelectOption } from "@/components/ui/SelectMenu.vue"
import type { Conversation } from "@/types"

const store = useDirectoryStore()
const structure = useStructureStore()
const can = useCan()
// Ошибки действий показываем уведомлением в правом нижнем углу — страница
// при этом остаётся на месте, а баннер вверху резервируем за ошибками загрузки.
const toast = useToast()
const loading = computed(() => store.conversationsLoading && !store.hasLoadedConversations)
const error = ref("")
const formError = ref("")
const submitting = ref(false)
const syncing = ref(false)
const exporting = ref(false)
const isModalOpen = ref(false)
const editingId = ref<number | null>(null)
const name = ref("")
const chatId = ref("")
const studyGroupId = ref<number | null>(null)

const studyGroupOptions = computed<SelectOption<number | null>[]>(() => [
  { value: null, label: "Без учебной группы" },
  ...structure.studyGroups.map((group) => ({ value: group.id, label: group.title })),
])

// Состояние бота в беседе. Всё, кроме `active`, означает «писать сюда нельзя»,
// но по разным причинам, и чинятся они по-разному.
const BOT_STATUS_LABELS: Record<string, string> = {
  active: "Бот в чате",
  left: "Бота нет в списке",
  removed: "Бота удалили",
  not_found: "Чат не найден",
  unknown: "Не проверялся",
}

function botStatusLabel(status: string) {
  return BOT_STATUS_LABELS[status] ?? status
}

function botStatusClass(status: string) {
  if (status === "active") return "badge-pass"
  if (status === "removed" || status === "not_found") return "badge-fail"
  return "badge-inactive"
}

function formatMoment(value: string | null) {
  if (!value) return "—"
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString("ru-RU")
}

// --- Направление и кафедра чата -------------------------------------------------
// Чат сам их не хранит: он знает только учебную группу, а направление и кафедра
// живут в справочнике структуры. Поэтому и фильтры, и колонки идут через группу.
const groupById = computed(() => new Map(structure.studyGroups.map((g) => [g.id, g])))
const directionById = computed(() => new Map(structure.directions.map((d) => [d.id, d])))
const subdivisionById = computed(() => new Map(structure.subdivisions.map((s) => [s.id, s])))

function groupOf(c: Conversation) {
  return c.study_group_id != null ? groupById.value.get(c.study_group_id) ?? null : null
}
// Название группы: снимок из самого чата надёжнее справочника структуры —
// он есть всегда, даже когда группа не попала в область видимости кеша.
function groupTitle(c: Conversation): string {
  return c.study_group_title || groupOf(c)?.title || ""
}
function directionIdOf(c: Conversation) {
  return groupOf(c)?.direction_id ?? null
}
function subdivisionIdOf(c: Conversation) {
  return groupOf(c)?.subdivision_id ?? null
}

// Сокращения: у направления это префикс групп (ЭФБО), иначе федеральный шифр;
// у кафедры — её короткое имя. Полное название остаётся подсказкой.
function directionShort(id: number | null): string {
  if (id == null) return ""
  const d = directionById.value.get(id)
  if (!d) return ""
  return d.group_prefix || d.code || d.name
}
function directionFull(id: number | null): string {
  return id != null ? directionById.value.get(id)?.name || "" : ""
}
function subdivisionShort(id: number | null): string {
  if (id == null) return ""
  const s = subdivisionById.value.get(id)
  if (!s) return ""
  return s.short_name || s.name
}
function subdivisionFull(id: number | null): string {
  return id != null ? subdivisionById.value.get(id)?.name || "" : ""
}

// --- Фильтры, сортировка, страница ----------------------------------------------
const search = ref("")
const sub = ref("")
const direction = ref("")
const sort = ref("name")
const dir = ref("asc")
const page = ref("1")
const size = ref("25")
const PAGE_SIZE_OPTIONS = [10, 25, 50]
useQuerySync({ q: search, sub, direction, sort, dir, page, size })

const pageSize = computed(() => {
  const n = Number(size.value)
  return PAGE_SIZE_OPTIONS.includes(n) ? n : 25
})
const pageNum = computed(() => Math.max(1, Number(page.value) || 1))

// Смена любого фильтра возвращает на первую страницу: иначе со страницы 5 после
// ввода поиска пользователь попадает на пустой экран.
watch([search, sub, direction], () => {
  page.value = "1"
})

// Направления фильтра зависят от выбранной кафедры.
const directionOptions = computed(() => {
  const subId = sub.value ? Number(sub.value) : null
  return subId != null
    ? structure.directions.filter((d) => d.subdivision_id === subId)
    : structure.directions
})

function onSubChange(value: string) {
  sub.value = value
  // Сбросить направление, если оно не относится к выбранной кафедре.
  if (direction.value && !directionOptions.value.some((d) => String(d.id) === direction.value)) {
    direction.value = ""
  }
}

const subFilterOptions = computed<SelectOption<string>[]>(() => [
  { value: "", label: "Все кафедры" },
  ...structure.subdivisions.map((s) => ({ value: String(s.id), label: s.short_name || s.name })),
])
const directionFilterOptions = computed<SelectOption<string>[]>(() => [
  { value: "", label: "Все направления" },
  ...directionOptions.value.map((d) => ({
    value: String(d.id),
    label: d.group_prefix || d.code || d.name,
  })),
])

// Значение чата для активного ключа сортировки (все — строковые). Пустые
// значения приводим к '', чтобы не мешался «—» из отображаемых заглушек.
function sortValue(c: Conversation): string {
  switch (sort.value) {
    case "participants":
      // Числа сортируем как числа: localeCompare с numeric справится с «10» и «9».
      return c.participants_count != null ? String(c.participants_count) : ""
    case "bot":
      return botStatusLabel(c.bot_status)
    case "study_group":
      return groupTitle(c)
    case "direction":
      return directionShort(directionIdOf(c))
    case "subdivision":
      return subdivisionShort(subdivisionIdOf(c))
    case "synced":
      return c.synced_at || ""
    case "name":
    default:
      return c.display_name || c.name
  }
}

const rows = computed(() => {
  const q = search.value.trim().toLocaleLowerCase("ru")
  const subId = sub.value ? Number(sub.value) : null
  const dirId = direction.value ? Number(direction.value) : null
  const factor = dir.value === "desc" ? -1 : 1
  return store.conversations
    .filter((c) => {
      if (subId != null && subdivisionIdOf(c) !== subId) return false
      if (dirId != null && directionIdOf(c) !== dirId) return false
      if (q) {
        const haystack = [c.display_name, c.name, c.title, groupTitle(c), c.max_chat_id]
        if (!haystack.some((v) => (v || "").toLocaleLowerCase("ru").includes(q))) return false
      }
      return true
    })
    .slice()
    .sort((a, b) => sortValue(a).localeCompare(sortValue(b), "ru", { numeric: true }) * factor)
})
const total = computed(() => rows.value.length)
const paged = computed(() => {
  const start = (pageNum.value - 1) * pageSize.value
  return rows.value.slice(start, start + pageSize.value)
})

const hasActiveFilters = computed(() =>
  Boolean(search.value.trim() || sub.value || direction.value),
)

function resetFilters() {
  search.value = ""
  sub.value = ""
  direction.value = ""
}

const columns: Column<Conversation>[] = [
  { key: "name", label: "Название", sortable: true, mobile: "primary" },
  { key: "max_chat_id", label: "ID чата", mobile: "hidden" },
  { key: "participants", label: "Участники", sortable: true },
  { key: "bot", label: "Бот", sortable: true },
  { key: "study_group", label: "Учебная группа", sortable: true },
  { key: "direction", label: "Направление", sortable: true, mobile: "block" },
  { key: "subdivision", label: "Кафедра", sortable: true, mobile: "hidden" },
  { key: "synced", label: "Сверка", sortable: true },
]

function onSort(key: string) {
  if (sort.value === key) dir.value = dir.value === "asc" ? "desc" : "asc"
  else {
    sort.value = key
    dir.value = "asc"
  }
  page.value = "1"
}

async function load(force = false, silent = false) {
  if (!silent) error.value = ""
  try {
    await Promise.all([
      store.ensureConversationsLoaded(force),
      structure.ensureStudyGroupsLoaded(force),
      structure.ensureDirectionsLoaded(force),
      structure.ensureSubdivisionsLoaded(force),
    ])
  } catch (e) {
    if (!silent) error.value = e instanceof Error ? e.message : "Не удалось загрузить чаты"
  }
}

function openCreateModal() {
  editingId.value = null
  name.value = ""
  chatId.value = ""
  studyGroupId.value = null
  formError.value = ""
  isModalOpen.value = true
}

function openEditModal(conv: Conversation) {
  editingId.value = conv.id
  name.value = conv.name
  chatId.value = conv.max_chat_id
  studyGroupId.value = conv.study_group_id
  formError.value = ""
  isModalOpen.value = true
}

function closeModal() {
  isModalOpen.value = false
  editingId.value = null
  name.value = ""
  chatId.value = ""
  studyGroupId.value = null
  formError.value = ""
}

async function submit() {
  if (!name.value.trim()) return
  if (!editingId.value && !chatId.value.trim()) return

  submitting.value = true
  formError.value = ""
  try {
    await store.saveConversation(editingId.value, {
      name: name.value.trim(),
      max_chat_id: chatId.value.trim() || undefined,
      study_group_id: studyGroupId.value,
    })
    closeModal()
  } catch (e) {
    formError.value = e instanceof Error ? e.message : "Не удалось сохранить чат"
  } finally {
    submitting.value = false
  }
}

// Сверка только полная: точечной кнопки в строке нет намеренно — расхождение
// чинится разом по всем чатам, а не по одному.
async function sync() {
  syncing.value = true
  try {
    const result = await store.syncChats()
    const summary = `Проверено чатов с ботом: ${result.updated}, недоступно: ${result.left}`
    if (result.errors) toast.error(`${summary}. Не удалось проверить: ${result.errors}. Повторите проверку позже.`)
    else toast.success(summary)
  } catch (e) {
    toast.error(e instanceof Error ? e.message : "Не удалось синхронизировать чаты")
  } finally {
    syncing.value = false
  }
}

async function exportChats() {
  exporting.value = true
  try {
    triggerBase64Download((await exportConversations()).data)
  } catch (e) {
    toast.error(e instanceof Error ? e.message : "Не удалось сформировать файл")
  } finally {
    exporting.value = false
  }
}

async function remove(id: number) {
  if (!confirm("Удалить чат?")) return
  try {
    await store.removeConversation(id)
  } catch (e) {
    toast.error(e instanceof Error ? e.message : "Не удалось удалить чат")
  }
}

onMounted(() => load())
useAutoRefresh(() => load(true, true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <PageHeader title="Чаты">
      <template #actions>
        <button
          v-if="can.canManageChats()"
          class="btn btn-primary"
          type="button"
          @click="openCreateModal"
        >
          Создать чат
        </button>
        <button
          v-if="can.canManageChats()"
          class="btn btn-secondary"
          type="button"
          :disabled="syncing"
          @click="sync"
        >
          {{ syncing ? "Проверка..." : "Проверить чаты в MAX" }}
        </button>
        <button
          v-if="can.canExportChats()"
          class="btn btn-secondary"
          type="button"
          :disabled="exporting || total === 0"
          @click="exportChats"
        >
          {{ exporting ? "Формируем…" : "Экспорт" }}
        </button>
      </template>
    </PageHeader>

    <p class="table-note">Проверка обновляет уже известные чаты. Новые появляются при добавлении бота или получении сообщения из чата. Если чат не появился, отправьте в нём сообщение с упоминанием бота.</p>

    <FilterBar
      :search="search"
      search-placeholder="Поиск по названию, группе или ID…"
      @update:search="(v) => (search = v)"
    >
      <label class="field filter-field">
        <span class="field-label sr-only">Кафедра</span>
        <SelectMenu
          :model-value="sub"
          :options="subFilterOptions"
          aria-label="Кафедра"
          placeholder="Все кафедры"
          @update:model-value="(v) => onSubChange(String(v))"
        />
      </label>
      <label class="field filter-field">
        <span class="field-label sr-only">Направление</span>
        <SelectMenu
          v-model="direction"
          :options="directionFilterOptions"
          aria-label="Направление"
          placeholder="Все направления"
        />
      </label>
    </FilterBar>

    <FilterResultsBar v-if="hasActiveFilters" :count="total" @reset="resetFilters" />

    <ErrorBanner v-if="error" :message="error" @retry="() => load(true)" />

    <DataTable
      :columns="columns"
      :rows="paged"
      :loading="loading"
      :sort-key="sort"
      :sort-dir="(dir as 'asc' | 'desc')"
      :page="pageNum"
      :page-size="pageSize"
      :page-size-options="PAGE_SIZE_OPTIONS"
      :total="total"
      empty-message="Чаты не найдены"
      @sort="onSort"
      @update:page="(p) => (page = String(p))"
      @update:page-size="(s) => { size = String(s); page = '1' }"
    >
      <template #cell-name="{ row }">
        <strong>{{ row.display_name || row.name }}</strong>
        <div v-if="row.title && row.title !== row.name" class="table-note">{{ row.title }}</div>
      </template>
      <template #cell-max_chat_id="{ row }">
        <code class="table-note">{{ row.max_chat_id }}</code>
      </template>
      <template #cell-participants="{ row }">
        <span class="table-note">{{ row.participants_count ?? "—" }}</span>
      </template>
      <template #cell-bot="{ row }">
        <span :class="botStatusClass(row.bot_status)">{{ botStatusLabel(row.bot_status) }}</span>
      </template>
      <template #cell-study_group="{ row }">
        <span v-if="groupTitle(row)" class="nowrap">{{ groupTitle(row) }}</span>
        <span v-else class="table-note">—</span>
      </template>
      <template #cell-direction="{ row }">
        <span v-if="directionShort(directionIdOf(row))" :title="directionFull(directionIdOf(row))">
          {{ directionShort(directionIdOf(row)) }}
        </span>
        <span v-else class="table-note">—</span>
      </template>
      <template #cell-subdivision="{ row }">
        <span
          v-if="subdivisionShort(subdivisionIdOf(row))"
          :title="subdivisionFull(subdivisionIdOf(row))"
        >
          {{ subdivisionShort(subdivisionIdOf(row)) }}
        </span>
        <span v-else class="table-note">—</span>
      </template>
      <template #cell-synced="{ row }">
        <span class="table-note">{{ formatMoment(row.synced_at) }}</span>
        <div v-if="row.sync_error" class="table-note sync-error">{{ row.sync_error }}</div>
      </template>
      <template v-if="can.canManageChats()" #actions="{ row }">
        <div class="row-actions">
          <button
            class="icon-btn icon-btn-sm"
            type="button"
            title="Редактировать"
            @click.stop="openEditModal(row)"
          >
            <Icon name="edit" :size="15" />
          </button>
          <button
            class="icon-btn icon-btn-sm icon-btn-danger"
            type="button"
            title="Удалить"
            @click.stop="remove(row.id)"
          >
            <Icon name="trash" :size="15" />
          </button>
        </div>
      </template>
    </DataTable>

    <Teleport to="body">
      <div v-if="isModalOpen" class="modal-overlay" @click.self="closeModal">
        <section class="modal-panel" role="dialog" aria-modal="true" aria-label="Редактирование чата">
          <header class="modal-head">
            <h3 class="modal-title">{{ editingId !== null ? 'Редактирование чата' : 'Новый чат' }}</h3>
            <button class="icon-btn" type="button" aria-label="Закрыть" @click="closeModal">
              <Icon name="x" :size="18" />
            </button>
          </header>

          <ErrorBanner v-if="formError" :message="formError" @retry="submit" />

          <div class="field-grid">
            <label class="field">
              <span class="field-label">Название чата</span>
              <input class="input" v-model="name" placeholder="Например: ПК ИРИП" />
            </label>

            <label class="field">
              <span class="field-label">MAX ID чата</span>
              <input class="input" v-model="chatId" :disabled="editingId !== null" placeholder="chat_xxx" />
            </label>

            <div class="field">
              <span class="field-label">Учебная группа</span>
              <SelectMenu
                v-model="studyGroupId"
                :options="studyGroupOptions"
                aria-label="Учебная группа"
                placeholder="Без учебной группы"
              />
              <span class="table-note">
                Рассылка по этой группе может уходить одним сообщением в чат вместо личных.
              </span>
            </div>
          </div>

          <div class="action-row" style="margin-top: 18px">
            <button class="btn btn-primary" type="button" @click="submit" :disabled="submitting">
              {{ submitting ? "Сохранение..." : editingId !== null ? "Сохранить" : "Создать" }}
            </button>
          </div>
        </section>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.sync-error {
  color: var(--danger);
}
</style>
