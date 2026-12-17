<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { queryCuratorGroups } from '@/api/curator'
import { fetchMyProfile, type Profile } from '@/api/profiles'
import type { WorkFolders as WorkFoldersData } from '@/api/workFolders'
import { useCuratorQuery } from '@/composables/useCuratorQuery'
import { courseWithLevelLabel } from '@/utils/course'
import type { StudyGroup } from '@/api/studyGroups'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import PageHeader from '@/components/ui/PageHeader.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import CuratorFilters from '@/components/profile/CuratorFilters.vue'
import WorkFolders from '@/components/profile/WorkFolders.vue'
const auth = useAuthStore()
const { scope, filters, rows, total, page, pageSize, sort, order, options, capabilities, loading, error, load, updateFilter, onSort } = useCuratorQuery(queryCuratorGroups, 'title')
const profile = ref<Profile | null>(null)
const primaryWorkFolder = ref<WorkFoldersData | null>(null)
function onWorkFoldersLoaded(id: number, value: WorkFoldersData) {
  if (id !== auth.profileId || profile.value?.id !== id) return
  primaryWorkFolder.value = value
}
const folderLabel = computed(() => primaryWorkFolder.value?.primary_work_folder_role === 'educational_work_responsible' ? 'Папка кафедры с мероприятиями' : 'Индивидуальная папка куратора')
let profileRequest = 0
watch(() => auth.profileId, async id => {
  const token = ++profileRequest; profile.value = null; primaryWorkFolder.value = null
  if (id == null) return
  try { const result = await fetchMyProfile(); if (token === profileRequest && id === auth.profileId && result.id === id) profile.value = result } catch { /* The list remains available without an optional folder. */ }
}, { immediate: true })
onBeforeUnmount(() => { profileRequest++ })
const folder = computed(() => {
  if (profile.value?.id !== auth.profileId) return ''
  try { const url = new URL(primaryWorkFolder.value?.primary_work_folder_url || profile.value.personal_folder_url || ''); return url.protocol === 'https:' && url.hostname === 'cloud.mirea.ru' && !url.username && !url.password ? url.href : '' } catch { return '' }
})
const columns: Column<StudyGroup>[] = [
  { key: 'title', label: 'Группа', sortable: true, mobile: 'primary' },
  { key: 'course', label: 'Курс', format: row => courseWithLevelLabel(row.course, row.education_level) },
  { key: 'direction_name', label: 'Направление', format: row => row.direction_name || '—' },
  { key: 'program_name', label: 'Программа', format: row => (row as StudyGroup & { program_name?: string }).program_name || row.profile_name || '—' },
]
</script>
<template>
  <div class="page">
    <PageHeader :title="scope === 'all' ? (capabilities.groups_scope_label || 'Доступные группы') : 'Мои группы'" :description="scope === 'all' ? 'Учебные группы в доступной вам области.' : 'Ваши курируемые учебные группы.'">
      <template #actions>
        <a v-if="folder" :href="folder" class="btn btn-primary" target="_blank" rel="noopener noreferrer">{{ folderLabel }}</a>
        <RouterLink v-if="scope === 'all'" to="/curator/groups" class="btn btn-secondary">Мои группы</RouterLink>
        <RouterLink v-else-if="(capabilities.can_view_all_groups || capabilities.can_view_scoped_groups)" to="/curator/groups?scope=all" class="btn btn-secondary">{{ capabilities.groups_scope_label || 'Все учебные группы' }}</RouterLink>
      </template>
    </PageHeader>
    <WorkFolders v-if="profile && profile.id === auth.profileId" :profile-id="profile.id" :account-visible="profile.account_visible" :curator-folder-url="profile.personal_folder_url" :hide-primary-curator="primaryWorkFolder?.primary_work_folder_role !== 'educational_work_responsible'" @loaded="onWorkFoldersLoaded" />
    <CuratorFilters :options="options" :search="filters.search" :programs="filters.programs" :courses="filters.courses" :groups="filters.groups" search-label="Поиск по учебной группе" @update:search="filters.search = $event" @filter="updateFilter" />
    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <section class="panel"><DataTable :columns="columns" :rows="rows" row-key="id" :loading="loading" :sort-key="sort" :sort-dir="order" :page="page" :page-size="pageSize" :total="total" :page-size-options="[25, 50, 100]" empty-message="По выбранным фильтрам групп нет." @sort="onSort" @update:page="page = $event" @update:page-size="pageSize = $event"><template #cell-title="{ row }"><RouterLink :to="`/structure/groups/${row.id}`" class="table-link">{{ row.title }}</RouterLink></template></DataTable></section>
  </div>
</template>
