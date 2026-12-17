<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { fetchAuthRoles, type AuthRole } from '@/api/adminUsers'
import PageHeader from '@/components/ui/PageHeader.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import { useAuthStore } from '@/stores/auth'

// Встроенные роли и дополнительные роли собраны в одной компактной таблице.
// `display_order` отвечает только за показ: разворачиваем его от высшей позиции
// к низшей, не используя порядок для каких-либо решений об авторизации.
const router = useRouter()
const auth = useAuthStore()

const roles = ref<AuthRole[]>([])
const loading = ref(true)
const error = ref('')

const sortedRoles = computed(() =>
  [...roles.value].sort((a, b) => b.display_order - a.display_order || a.name.localeCompare(b.name, 'ru')),
)
const columns: Column<AuthRole>[] = [
  { key: 'name', label: 'Роль', width: '34%', mobile: 'primary' },
  { key: 'description', label: 'Описание' },
]

async function load() {
  loading.value = true
  error.value = ''
  try {
    roles.value = (await fetchAuthRoles()).items
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось загрузить роли'
  } finally {
    loading.value = false
  }
}

function openEdit(role: AuthRole) {
  router.push(`/management/access/roles/${role.id}/edit`)
}

function openCreate() {
  router.push('/management/access/roles/new')
}

onMounted(load)
</script>

<template>
  <div class="page stack">
    <PageHeader
      title="Роли и разрешения"
      description="Access-роли перечислены от высшей позиции к низшей; права каждой роли настраиваются отдельно."
    >
      <template v-if="auth.canEditRolePermissions" #actions>
        <button class="btn btn-primary" type="button" @click="openCreate">Создать роль</button>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <Skeleton v-if="loading" variant="table" :rows="6" />

    <DataTable
      v-else
      class="roles-table"
      :columns="columns"
      :rows="sortedRoles"
      clickable
      empty-message="Роли не найдены"
      @row-click="openEdit"
    >
      <template #cell-name="{ row }">
        <strong>{{ row.name }}</strong>
        <span v-if="row.is_protected" class="role-badge">системная</span>
      </template>
      <template #cell-description="{ row }">
        <span class="role-description">{{ row.description || '—' }}</span>
      </template>
      <template #actions="{ row }">
        <button class="icon-btn icon-btn-sm" type="button" :title="auth.canEditRolePermissions && !row.is_protected ? 'Редактировать' : 'Посмотреть'" @click="openEdit(row)">
          <Icon name="edit" :size="15" />
        </button>
      </template>
    </DataTable>
  </div>
</template>

<style scoped>
.role-badge {
  margin-left: 8px;
  font-size: 0.72rem;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--text-muted);
}
.role-description {
  color: var(--text-muted);
}
/* Только на широком экране: на телефоне строки — карточки, и минимальная
   ширина таблицы выталкивала бы их за край. */
@media (min-width: 761px) {
  .roles-table :deep(.data-table) {
    min-width: 600px;
  }
}
.roles-table :deep(.data-table th),
.roles-table :deep(.data-table td) {
  padding: 8px 14px;
}
</style>
