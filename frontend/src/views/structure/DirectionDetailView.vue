<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useStructureStore } from '@/stores/structure'
import { useAuthStore } from '@/stores/auth'
import PageHeader from '@/components/ui/PageHeader.vue'
import TabNav from '@/components/ui/TabNav.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import type { Direction } from '@/api/directions'
import type { StudyGroup } from '@/api/studyGroups'
import type { DirectionProfile } from '@/api/directionProfiles'
import { groupByCourseSection } from '@/utils/course'

const route = useRoute()
const router = useRouter()
const store = useStructureStore()
const auth = useAuthStore()

const id = computed(() => Number(route.params.id))
const loading = ref(true)
const error = ref('')

const direction = computed<Direction | undefined>(() => store.directions.find((d) => d.id === id.value))
const groups = computed<StudyGroup[]>(() => store.studyGroups.filter((g) => g.direction_id === id.value))
const profiles = computed<DirectionProfile[]>(() =>
  store.directionProfiles.filter((p) => p.direction_code === direction.value?.code),
)

// Учебные группы направления, разбитые по уровню образования и курсу (секции с
// заголовками вида «Бакалавриат: 1 курс»). Группы без курса — в секции в конце.
const groupsByCourse = computed(() => groupByCourseSection(groups.value))

const tab = ref('overview')
const tabs = [
  { key: 'overview', label: 'Общая информация' },
  { key: 'profiles', label: 'Направленности (профили)' },
  { key: 'groups', label: 'Группы профиля' },
]

const groupColumns: Column<StudyGroup>[] = [
  // Каждая секция курса — отдельная таблица, поэтому браузер иначе вычисляет
  // ширину этой колонки по содержимому секции и сдвигает колонку кураторов.
  { key: 'title', label: 'Группа', width: '30%', mobile: 'primary' },
  { key: 'curator', label: 'Куратор' },
]
const curatorName = (g: StudyGroup) => g.curators[0]?.full_name || '—'
const curatorOf = (g: StudyGroup) => g.curators[0] ?? null

function openGroup(g: StudyGroup) {
  router.push(`/structure/groups/${g.id}`)
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    await Promise.all([
      store.ensureDirectionsLoaded(),
      store.ensureSubdivisionsLoaded(),
      store.ensureStudyGroupsLoaded(),
      store.ensureDirectionProfilesLoaded(),
    ])
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось загрузить направление'
  } finally {
    loading.value = false
  }
}

watch(id, () => {
  tab.value = 'overview'
  load()
})

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="detail-topbar">
      <button class="btn btn-ghost btn-sm" type="button" @click="router.push('/structure/directions')">
        <Icon name="arrow-left" :size="16" /><span>К направлениям</span>
      </button>
    </div>

    <Skeleton v-if="loading" variant="profile" />
    <ErrorBanner v-else-if="error" :message="error" @retry="load" />
    <div v-else-if="!direction" class="empty-state"><p>Направление не найдено.</p></div>

    <template v-else>
      <PageHeader :title="direction.name" :description="`${direction.code} · ${direction.profile_name}`" />

      <TabNav v-model="tab" :tabs="tabs" />

      <section v-if="tab === 'overview'" class="panel">
        <dl class="detail-grid">
          <div><dt>Направление подготовки</dt><dd>{{ direction.name }}</dd></div>
          <div><dt>Шифр</dt><dd>{{ direction.code || '—' }}</dd></div>
          <div><dt>Профиль кафедры</dt><dd>{{ direction.profile_name || '—' }}</dd></div>
          <div><dt>Префикс групп</dt><dd>{{ direction.group_prefix || '—' }}</dd></div>
          <div>
            <dt>Кафедра</dt>
            <dd>
              <RouterLink :to="`/structure/subdivisions/${direction.subdivision_id}`" class="table-link">
                {{ direction.subdivision_name || '—' }}
              </RouterLink>
            </dd>
          </div>
        </dl>
      </section>

      <section v-else-if="tab === 'profiles'" class="panel">
        <div v-if="!profiles.length" class="empty-state"><p>Профили для этого шифра не найдены.</p></div>
        <ul v-else class="profile-list">
          <li v-for="profile in profiles" :key="profile.id">
            {{ profile.name }} <strong v-if="profile.id === direction.profile_id">· закреплён за кафедрой</strong>
          </li>
        </ul>
      </section>

      <div v-else-if="tab === 'groups'">
        <div v-if="!groups.length" class="empty-state"><p>К направлению не привязаны учебные группы.</p></div>
        <section v-for="section in groupsByCourse" :key="section.key" class="course-section">
          <h3 class="course-section-title">{{ section.label }}</h3>
          <DataTable :columns="groupColumns" :rows="section.rows" clickable @row-click="openGroup">
            <template #cell-title="{ row }">
              <RouterLink :to="`/structure/groups/${row.id}`" class="table-link" @click.stop>
                <strong class="nowrap">{{ row.title }}</strong>
              </RouterLink>
            </template>
            <template #cell-curator="{ row }">
              <RouterLink
                v-if="curatorOf(row) && auth.canViewEmployees"
                :to="`/structure/employees/${curatorOf(row)!.id}`"
                class="table-link"
                @click.stop
              >{{ curatorOf(row)!.full_name }}</RouterLink>
              <template v-else>{{ curatorName(row) }}</template>
            </template>
          </DataTable>
        </section>
      </div>
    </template>
  </div>
</template>

<style scoped>
.course-section + .course-section {
  margin-top: 22px;
}
.course-section-title {
  margin: 0 0 10px;
  font-size: 0.95rem;
  font-weight: 600;
  color: var(--text-muted);
}
.profile-list { margin: 0; padding-left: 20px; display: grid; gap: 10px; }
</style>
