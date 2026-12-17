<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  fetchRegistrationRequests,
  notifyRegistrationRequest,
  REQUEST_RESOLUTION_LABELS,
  REQUEST_STATUS_LABELS,
  type RegistrationRequest,
  type RegistrationRequestStatus,
} from '@/api/registrationRequests'
import { useCan } from '@/composables/useCan'
import { useAutoRefresh } from '@/composables/useAutoRefresh'
import { useQuerySync } from '@/composables/useQuerySync'
import { useToast } from '@/composables/useToast'
import { formatDateTime } from '@/utils/datetime'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import RowActions, { type RowAction } from '@/components/ui/RowActions.vue'
import RegistrationDecisionModal from '@/components/management/RegistrationDecisionModal.vue'

// Заявки от тех, кого бот не нашёл по ФИО, — почти всегда магистры, которых не успели
// завести в системе. До решения администратора заявка ничего не создаёт: назвать чужое
// имя может кто угодно, и профиль появляется только после того, как её посмотрел человек.
const router = useRouter()
const can = useCan()
const toast = useToast()

const requests = ref<RegistrationRequest[]>([])
const pendingCount = ref(0)
const loading = ref(true)
const error = ref('')
const notifying = ref<number | null>(null)
const decided = ref<RegistrationRequest | null>(null)
let requestVersion = 0

const search = ref('')
// По умолчанию показываем то, что ждёт решения: остальное — история.
const status = ref<string>('pending')
useQuerySync({ q: search, status })

const statusOptions: SelectOption<string>[] = [
  { value: '', label: 'Все заявки' },
  ...(Object.keys(REQUEST_STATUS_LABELS) as RegistrationRequestStatus[]).map((value) => ({
    value,
    label: REQUEST_STATUS_LABELS[value],
  })),
]

const columns: Column<RegistrationRequest>[] = [
  { key: 'name', label: 'Кто', mobile: 'primary' },
  { key: 'group', label: 'Учебная группа' },
  { key: 'created', label: 'Подана' },
  { key: 'status', label: 'Статус', align: 'center' },
  { key: 'decision', label: 'Решение', mobile: 'block' },
  { key: 'actions', label: '', align: 'center' },
]

const description = computed(() =>
  pendingCount.value
    ? `Ждут решения: ${pendingCount.value}. Одобрение создаёт профиль студента и привязывает его аккаунт.`
    : 'Заявки из бота от тех, кого не нашлось по ФИО. Одобрение создаёт профиль студента.',
)

function statusClass(request: RegistrationRequest): string {
  return request.status === 'pending' ? 'badge-pass' : 'badge-inactive'
}

function groupCell(request: RegistrationRequest): string {
  const title = request.approved_study_group_title || request.study_group_title
  if (title) return title
  // Справочник группу не узнал — показываем ввод как есть, решать будет администратор.
  return request.group_query ? `«${request.group_query}» — не найдена` : '—'
}

function decisionCell(request: RegistrationRequest): string {
  if (request.status === 'pending') return '—'
  if (request.status === 'rejected') return request.reject_reason || 'Отклонена'
  if (request.status === 'cancelled') return request.reject_reason || 'Отменена'
  return request.resolution ? REQUEST_RESOLUTION_LABELS[request.resolution] : 'Одобрена'
}

/** Решение принято, но человек его не получил — это видно и чинится кнопкой. */
function isUndelivered(request: RegistrationRequest): boolean {
  return request.status !== 'pending' && request.notified_at === null && !!request.notify_error
}

function rowActions(request: RegistrationRequest): RowAction[] {
  const actions: RowAction[] = []
  if (request.status === 'pending' && can.canDecideRegistrationRequest()) {
    actions.push({ label: 'Рассмотреть', onSelect: () => (decided.value = request) })
  }
  if (request.profile_id && can.canViewProfile()) {
    actions.push({
      label: 'Открыть профиль',
      onSelect: () => router.push(`/structure/students/${request.profile_id}`),
    })
  }
  if (isUndelivered(request) && can.canDecideRegistrationRequest()) {
    actions.push({
      label: 'Уведомить повторно',
      disabled: notifying.value === request.id,
      onSelect: () => notifyAgain(request),
    })
  }
  return actions
}

function replace(updated: RegistrationRequest) {
  requests.value = requests.value.map((item) =>
    item.id === updated.id ? { ...item, ...updated } : item,
  )
}

async function notifyAgain(request: RegistrationRequest) {
  notifying.value = request.id
  try {
    const updated = await notifyRegistrationRequest(request.id)
    requestVersion += 1
    replace(updated)
    if (updated.notified) toast.success('Сообщение отправлено')
    else toast.error('Сообщение снова не дошло')
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось отправить сообщение')
  } finally {
    notifying.value = null
  }
}

function onDecided(updated: RegistrationRequest, notified: boolean) {
  decided.value = null
  if (!notified) toast.error('Решение сохранено, но сообщение человеку не дошло')
  // Список перезагружаем целиком: решённая заявка уходит из фильтра «Ожидают», а
  // счётчик оставшихся меняется вместе с ней.
  void load()
  replace(updated)
}

async function load(silent = false) {
  if (silent && loading.value) return
  const version = ++requestVersion
  if (!silent) {
    loading.value = true
    error.value = ''
  }
  try {
    const result = await fetchRegistrationRequests({
      status: (status.value || undefined) as RegistrationRequestStatus | undefined,
      search: search.value.trim() || undefined,
    })
    if (version !== requestVersion) return
    requests.value = result.items
    pendingCount.value = result.pending_count
    error.value = ''
  } catch (e) {
    if (version === requestVersion && !silent) {
      error.value = e instanceof Error ? e.message : 'Не удалось загрузить заявки'
    }
  } finally {
    if (version === requestVersion && !silent) loading.value = false
  }
}

let searchTimer: ReturnType<typeof setTimeout> | undefined
watch(search, () => {
  // Поиск идёт на сервере: список может быть длинным, и фильтровать страницу на
  // клиенте значило бы искать только внутри неё.
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => load(), 300)
})
watch(status, () => load())
onMounted(load)
useAutoRefresh(() => load(true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <PageHeader title="Заявки на регистрацию" :description="description" />

    <FilterBar
      :search="search"
      search-placeholder="Поиск по ФИО или группе…"
      @update:search="(v) => (search = v)"
    >
      <label class="field filter-field">
        <span class="field-label sr-only">Статус</span>
        <SelectMenu
          :model-value="status"
          :options="statusOptions"
          aria-label="Статус заявки"
          placeholder="Все заявки"
          @update:model-value="(v) => (status = String(v))"
        />
      </label>
    </FilterBar>

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <DataTable
      :columns="columns"
      :rows="requests"
      :loading="loading"
      empty-message="Заявок нет"
    >
      <template #cell-name="{ row }">
        <div>{{ row.approved_full_name || row.claimed_full_name }}</div>
        <div v-if="row.messenger_name" class="table-note requests-hint">
          в мессенджере: {{ row.messenger_name }}
        </div>
      </template>
      <template #cell-group="{ row }">{{ groupCell(row) }}</template>
      <template #cell-created="{ row }">{{ formatDateTime(row.created_at) }}</template>
      <template #cell-status="{ row }">
        <span :class="statusClass(row)">{{ REQUEST_STATUS_LABELS[row.status] }}</span>
      </template>
      <template #cell-decision="{ row }">
        <div>{{ decisionCell(row) }}</div>
        <div v-if="row.decided_by_name" class="table-note requests-hint">
          {{ row.decided_by_name }}, {{ formatDateTime(row.decided_at) }}
        </div>
        <div v-if="isUndelivered(row)" class="table-note requests-warning">
          Человеку не удалось написать
        </div>
      </template>
      <template #cell-actions="{ row }">
        <RowActions :actions="rowActions(row)" />
      </template>
    </DataTable>

    <RegistrationDecisionModal
      :open="decided !== null"
      :request="decided"
      @close="decided = null"
      @decided="onDecided"
    />
  </div>
</template>

<style scoped>
.requests-hint {
  margin-top: 2px;
  font-size: 0.78rem;
}
.requests-warning {
  margin-top: 2px;
  font-size: 0.78rem;
  color: var(--danger);
}
</style>
