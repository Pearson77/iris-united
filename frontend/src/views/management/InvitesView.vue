<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  fetchInvites,
  revokeInvite,
  INVITE_STATUS_LABELS,
  type Invite,
  type InviteStatus,
} from '@/api/invites'
import { useCan } from '@/composables/useCan'
import { useAutoRefresh } from '@/composables/useAutoRefresh'
import { useConfirm } from '@/composables/useConfirm'
import { useToast } from '@/composables/useToast'
import { useQuerySync } from '@/composables/useQuerySync'
import { formatDateTime } from '@/utils/datetime'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import RowActions, { type RowAction } from '@/components/ui/RowActions.vue'

// Журнал одноразовых ссылок регистрации: кому выдана, кем, что с ней стало.
//
// Самих ссылок здесь нет и быть не может — в базе лежит только хеш токена. Отсюда
// ссылку отзывают, а выдают с карточки человека или карточки группы.
const router = useRouter()
const can = useCan()
const toast = useToast()
const { confirm } = useConfirm()

const invites = ref<Invite[]>([])
const loading = ref(true)
const error = ref('')
const revoking = ref<number | null>(null)
let requestVersion = 0

const search = ref('')
const status = ref('')
useQuerySync({ q: search, status })

const statusOptions: SelectOption<string>[] = [
  { value: '', label: 'Все статусы' },
  ...(Object.keys(INVITE_STATUS_LABELS) as InviteStatus[]).map((value) => ({
    value,
    label: INVITE_STATUS_LABELS[value],
  })),
]

// Поиск по ФИО — на клиенте: журнал короткий (последние выдачи), а лишний параметр
// в API означал бы ещё одну ветку фильтрации на бэкенде ради того же результата.
const filtered = computed(() => {
  const query = search.value.trim().toLocaleLowerCase('ru')
  if (!query) return invites.value
  return invites.value.filter((invite) =>
    invite.profile_name.toLocaleLowerCase('ru').includes(query),
  )
})

const columns: Column<Invite>[] = [
  { key: 'profile_name', label: 'Кому', mobile: 'primary' },
  { key: 'status', label: 'Статус', align: 'center' },
  { key: 'created', label: 'Выдана' },
  { key: 'expires', label: 'Действует до' },
  { key: 'created_by_name', label: 'Кто выдал', mobile: 'hidden' },
  { key: 'actions', label: '', align: 'center' },
]

const channelLabels: Record<string, string> = { telegram: 'Telegram', max: 'MAX' }

function statusClass(invite: Invite): string {
  return invite.status === 'active' ? 'badge-pass' : 'badge-inactive'
}

function statusHint(invite: Invite): string {
  if (invite.status === 'used') {
    const channel = channelLabels[invite.used_channel] ?? ''
    const when = formatDateTime(invite.used_at)
    return channel ? `${when}, ${channel}` : when
  }
  if (invite.status === 'revoked') return formatDateTime(invite.revoked_at)
  return ''
}

function rowActions(invite: Invite): RowAction[] {
  const actions: RowAction[] = [
    { label: 'Открыть профиль', onSelect: () => openProfile(invite) },
  ]
  if (invite.status === 'active') {
    actions.push({
      label: 'Отозвать',
      danger: true,
      disabled: revoking.value === invite.id,
      onSelect: () => revoke(invite),
    })
  }
  return actions
}

// У студента и сотрудника разные карточки, поэтому бэкенд вместе с выдачей
// возвращает и вид профиля: по одному только id выбрать маршрут нельзя.
function profileRoute(invite: Invite): string {
  return invite.profile_is_student
    ? `/structure/students/${invite.profile_id}`
    : `/structure/employees/${invite.profile_id}`
}

function openProfile(invite: Invite) {
  router.push(profileRoute(invite))
}

async function revoke(invite: Invite) {
  const ok = await confirm({
    title: 'Отозвать ссылку',
    message: `Ссылка для «${invite.profile_name}» перестанет работать. Выдать новую можно в карточке человека.`,
    confirmLabel: 'Отозвать',
    danger: true,
  })
  if (!ok) return
  revoking.value = invite.id
  try {
    const updated = await revokeInvite(invite.id)
    requestVersion += 1
    invites.value = invites.value.map((item) => (item.id === invite.id ? { ...item, ...updated } : item))
    toast.success('Ссылка отозвана')
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось отозвать ссылку')
  } finally {
    revoking.value = null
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
    const result = await fetchInvites(status.value ? { status: status.value as InviteStatus } : {})
    if (version !== requestVersion) return
    invites.value = result.items
    error.value = ''
  } catch (e) {
    if (version === requestVersion && !silent) {
      error.value = e instanceof Error ? e.message : 'Не удалось загрузить ссылки регистрации'
    }
  } finally {
    if (version === requestVersion && !silent) loading.value = false
  }
}

watch(status, () => load())
onMounted(load)
useAutoRefresh(() => load(true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <PageHeader
      title="Ссылки регистрации"
      description="Одноразовые ссылки на бота. Выдаются в карточке человека и в карточке учебной группы."
    />

    <FilterBar :search="search" search-placeholder="Поиск по ФИО…" @update:search="(v) => (search = v)">
      <label class="field filter-field">
        <span class="field-label sr-only">Статус</span>
        <SelectMenu
          :model-value="status"
          :options="statusOptions"
          aria-label="Статус ссылки"
          placeholder="Все статусы"
          @update:model-value="(v) => (status = String(v))"
        />
      </label>
    </FilterBar>

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <DataTable
      :columns="columns"
      :rows="filtered"
      :loading="loading"
      empty-message="Ссылки не выдавались"
    >
      <template #cell-profile_name="{ row }">
        <RouterLink v-if="can.canViewProfile()" :to="profileRoute(row)" class="table-link">
          {{ row.profile_name || `Профиль #${row.profile_id}` }}
        </RouterLink>
        <template v-else>{{ row.profile_name || `Профиль #${row.profile_id}` }}</template>
      </template>
      <template #cell-status="{ row }">
        <span :class="statusClass(row)">{{ INVITE_STATUS_LABELS[row.status] }}</span>
        <div v-if="statusHint(row)" class="table-note invites-hint">{{ statusHint(row) }}</div>
      </template>
      <template #cell-created="{ row }">{{ formatDateTime(row.created_at) }}</template>
      <template #cell-expires="{ row }">
        {{ row.expires_at ? formatDateTime(row.expires_at) : 'без срока' }}
      </template>
      <template #cell-created_by_name="{ row }">{{ row.created_by_name || '—' }}</template>
      <template #cell-actions="{ row }">
        <RowActions :actions="rowActions(row)" />
      </template>
    </DataTable>
  </div>
</template>

<style scoped>
.invites-hint {
  margin-top: 2px;
  font-size: 0.78rem;
}
</style>
