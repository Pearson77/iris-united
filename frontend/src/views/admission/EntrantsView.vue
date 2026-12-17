<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  deleteEntrant,
  ENTRANT_CHANNEL_LABELS,
  exportEntrants,
  fetchEntrants,
  type Entrant,
  type EntrantChannel,
  type EntrantList,
} from '@/api/entrants'
import { useCan } from '@/composables/useCan'
import { useAutoRefresh } from '@/composables/useAutoRefresh'
import { useConfirm } from '@/composables/useConfirm'
import { useQuerySync } from '@/composables/useQuerySync'
import { useToast } from '@/composables/useToast'
import { formatDateTime } from '@/utils/datetime'
import { triggerBase64Download } from '@/utils/downloads'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import RowActions, { type RowAction } from '@/components/ui/RowActions.vue'

// Абитуриенты, запустившие бота по QR-коду со стенда приёмной комиссии. Профилей у
// них нет — это аккаунты мессенджеров, поэтому и подписаны они так, как подписаны там.
const router = useRouter()
const can = useCan()
const toast = useToast()
const { confirm } = useConfirm()

const PAGE_SIZE = 50

const entrants = ref<Entrant[]>([])
const total = ref(0)
const summary = ref<EntrantList['summary']>({ total: 0, by_channel: {} })
const loading = ref(true)
const error = ref('')
const exporting = ref(false)
const page = ref(1)
let requestVersion = 0

const search = ref('')
const channel = ref<string>('')
useQuerySync({ q: search, channel })

const channelOptions: SelectOption<string>[] = [
  { value: '', label: 'Все мессенджеры' },
  ...(Object.keys(ENTRANT_CHANNEL_LABELS) as EntrantChannel[]).map((value) => ({
    value,
    label: ENTRANT_CHANNEL_LABELS[value],
  })),
]

const columns: Column<Entrant>[] = [
  { key: 'name', label: 'Абитуриент', mobile: 'primary' },
  { key: 'channel', label: 'Мессенджер' },
  { key: 'first', label: 'Первый запуск' },
  { key: 'last', label: 'Последний запуск' },
  { key: 'starts', label: 'Запусков', align: 'center' },
  { key: 'actions', label: '', align: 'center' },
]

const description = computed(() => {
  const parts = (Object.keys(ENTRANT_CHANNEL_LABELS) as EntrantChannel[])
    .filter((key) => summary.value.by_channel[key])
    .map((key) => `${ENTRANT_CHANNEL_LABELS[key]} — ${summary.value.by_channel[key]}`)
  const base = 'Запустили бота по QR-коду со стенда приёмной комиссии.'
  return summary.value.total
    ? `${base} Всего: ${summary.value.total}${parts.length ? ` (${parts.join(', ')})` : ''}.`
    : base
})

function rowActions(entrant: Entrant): RowAction[] {
  const actions: RowAction[] = []
  if (entrant.dialog_id && can.canViewDialogs()) {
    actions.push({
      label: 'Открыть переписку',
      onSelect: () => router.push(`/dialogs/${entrant.dialog_id}`),
    })
  }
  if (can.canManageAdmissionData()) {
    actions.push({ label: 'Удалить из списка', danger: true, onSelect: () => remove(entrant) })
  }
  return actions
}

function startBroadcast() {
  router.push({ path: '/communications/broadcasts/new', query: { target_type: 'all_entrants' } })
}

async function remove(entrant: Entrant) {
  const ok = await confirm({
    title: 'Удалить абитуриента',
    message: `«${entrant.messenger_name || entrant.messenger_user_id}» больше не будет получать рассылки абитуриентам. Если человек снова отсканирует QR-код, он вернётся в список.`,
    confirmLabel: 'Удалить',
    danger: true,
  })
  if (!ok) return
  try {
    await deleteEntrant(entrant.id)
    toast.success('Абитуриент удалён из списка')
    void load()
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось удалить абитуриента')
  }
}

async function download() {
  exporting.value = true
  try {
    triggerBase64Download(await exportEntrants())
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось выгрузить список')
  } finally {
    exporting.value = false
  }
}

async function load(silent = false) {
  if (silent && loading.value) return
  const version = ++requestVersion
  if (!silent) {
    loading.value = true
    error.value = ''
  }
  try {
    const result = await fetchEntrants({
      search: search.value.trim() || undefined,
      channel: (channel.value || undefined) as EntrantChannel | undefined,
      limit: PAGE_SIZE,
      offset: (page.value - 1) * PAGE_SIZE,
    })
    if (version !== requestVersion) return
    entrants.value = result.items
    total.value = result.total
    summary.value = result.summary
    error.value = ''
  } catch (e) {
    if (version === requestVersion && !silent) {
      error.value = e instanceof Error ? e.message : 'Не удалось загрузить абитуриентов'
    }
  } finally {
    if (version === requestVersion && !silent) loading.value = false
  }
}

let searchTimer: ReturnType<typeof setTimeout> | undefined
watch(search, () => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    page.value = 1
    void load()
  }, 300)
})
watch(channel, () => {
  page.value = 1
  void load()
})
watch(page, () => load())
onMounted(load)
// Во время дня открытых дверей новые сканы должны появляться без перезагрузки.
useAutoRefresh(() => load(true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <PageHeader title="Абитуриенты" :description="description">
      <template #actions>
        <button class="btn btn-secondary" type="button" :disabled="exporting || !summary.total" @click="download">
          Выгрузить в Excel
        </button>
        <button
          v-if="can.canCreateBroadcast()"
          class="btn btn-primary"
          type="button"
          :disabled="!summary.total"
          @click="startBroadcast"
        >
          Сделать рассылку
        </button>
      </template>
    </PageHeader>

    <FilterBar
      :search="search"
      search-placeholder="Поиск по имени или username…"
      @update:search="(v) => (search = v)"
    >
      <label class="field filter-field">
        <span class="field-label sr-only">Мессенджер</span>
        <SelectMenu
          :model-value="channel"
          :options="channelOptions"
          aria-label="Мессенджер"
          placeholder="Все мессенджеры"
          @update:model-value="(v) => (channel = String(v))"
        />
      </label>
    </FilterBar>

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <DataTable
      :columns="columns"
      :rows="entrants"
      :loading="loading"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="total"
      empty-message="Пока никто не запустил бота по QR-коду стенда"
      @update:page="(value: number) => (page = value)"
    >
      <template #cell-name="{ row }">
        <div>{{ row.messenger_name || '—' }}</div>
        <div v-if="row.username" class="table-note entrants-hint">@{{ row.username }}</div>
      </template>
      <template #cell-channel="{ row }">{{ ENTRANT_CHANNEL_LABELS[row.channel] ?? row.channel }}</template>
      <template #cell-first="{ row }">{{ formatDateTime(row.first_started_at) }}</template>
      <template #cell-last="{ row }">{{ formatDateTime(row.last_started_at) }}</template>
      <template #cell-starts="{ row }">{{ row.start_count }}</template>
      <template #cell-actions="{ row }">
        <RowActions :actions="rowActions(row)" />
      </template>
    </DataTable>
  </div>
</template>

<style scoped>
.entrants-hint {
  margin-top: 2px;
  font-size: 0.78rem;
}
</style>
