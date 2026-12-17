<script setup lang="ts">
import { isDepartmentType } from "@/api/subdivisions"
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { fetchProfiles, isStudentProfile, type Profile } from '@/api/profiles'
import { useStructureStore } from '@/stores/structure'
import { useAuthStore } from '@/stores/auth'
import { useToast } from '@/composables/useToast'
import { useCan } from '@/composables/useCan'
import ProfileExportModal from '@/components/profile/ProfileExportModal.vue'
import { roleLabel, roleLevel } from '@/utils/roleLabel'
import PageHeader from '@/components/ui/PageHeader.vue'
import TabNav from '@/components/ui/TabNav.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import {
  deleteSubdivision,
  fetchSubdivisionDeletionPreview,
  subdivisionTypeLabel,
  type Subdivision,
} from '@/api/subdivisions'
import { useConfirm } from '@/composables/useConfirm'
import type { Direction } from '@/api/directions'

const route = useRoute()
const router = useRouter()
const store = useStructureStore()
const auth = useAuthStore()
const toast = useToast()
const can = useCan()
const { confirm } = useConfirm()

const id = computed(() => Number(route.params.id))
const loading = ref(true)
const error = ref('')

const subdivision = computed<Subdivision | undefined>(() =>
  store.subdivisions.find((s) => s.id === id.value),
)
// Разделы карточки задаёт тип: направления подготовки есть только у кафедры.
const isDepartment = computed(() => isDepartmentType(subdivision.value?.type))
const typeLabel = computed(() => subdivisionTypeLabel(subdivision.value?.type ?? ''))

// Подчинённость: вышестоящее и прямые подчинённые (порядок — как в общем списке).
const parent = computed(() =>
  subdivision.value?.parent_id == null
    ? null
    : (store.subdivisions.find((s) => s.id === subdivision.value?.parent_id) ?? null),
)
const children = computed(() => store.subdivisions.filter((s) => s.parent_id === id.value))

// Экспорт сотрудников подразделения в Excel: та же выгрузка, что в справочнике
// сотрудников, с фильтром по подразделению — сервер сам соберёт всех.
const exportOpen = ref(false)

// --- Удаление (только администратор сайта) ---
// Каскад серьёзный: направления, учебные группы и связи сотрудников уходят
// вместе с подразделением. Поэтому сначала спрашиваем у бэкенда отчёт и
// показываем его в подтверждении, а не абстрактное «вы уверены?».
const deleting = ref(false)

function countLabel(n: number, one: string, few: string, many: string): string {
  const mod10 = n % 10
  const mod100 = n % 100
  if (mod10 === 1 && mod100 !== 11) return `${n} ${one}`
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${n} ${few}`
  return `${n} ${many}`
}

async function removeSubdivision() {
  if (!subdivision.value) return
  deleting.value = true
  try {
    const preview = await fetchSubdivisionDeletionPreview(id.value)
    const lost = [
      preview.directions.length &&
        countLabel(preview.directions.length, 'направление подготовки', 'направления подготовки', 'направлений подготовки'),
      preview.study_groups.length &&
        countLabel(preview.study_groups.length, 'учебная группа', 'учебные группы', 'учебных групп'),
      preview.member_count &&
        countLabel(preview.member_count, 'связь с сотрудником', 'связи с сотрудниками', 'связей с сотрудниками'),
    ].filter(Boolean)
    const parts = [
      lost.length
        ? `Вместе с ним будут удалены: ${lost.join(', ')}. Сами профили сотрудников останутся.`
        : 'Направлений, учебных групп и сотрудников у него нет.',
    ]
    if (preview.children.length) {
      parts.push(
        `Подчинённые подразделения (${preview.children.map((c) => `«${c.name}»`).join(', ')}) ` +
          'не удалятся, а станут верхним уровнем иерархии.',
      )
    }
    parts.push('Действие необратимо.')
    const ok = await confirm({
      title: `Удалить «${subdivision.value.name}»?`,
      message: parts.join(' '),
      confirmLabel: 'Удалить',
      danger: true,
    })
    if (!ok) return
    await deleteSubdivision(id.value)
    await Promise.all([store.ensureSubdivisionsLoaded(true), store.ensureDirectionsLoaded(true)])
    toast.success('Подразделение удалено')
    router.push('/structure/subdivisions')
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось удалить подразделение')
  } finally {
    deleting.value = false
  }
}

const directions = computed<Direction[]>(() =>
  store.directions.filter((d) => d.subdivision_id === id.value),
)

const staff = ref<Profile[]>([])
const head = computed(() => subdivision.value?.head ?? null)

const tab = ref('overview')
const tabs = computed(() => {
  const list = [
    { key: 'overview', label: 'Общая информация' },
    { key: 'employees', label: 'Сотрудники подразделения' },
  ]
  if (isDepartment.value) list.push({ key: 'directions', label: 'Направления подготовки' })
  // Вкладка есть, только когда есть кого показать — как направления у кафедры.
  if (children.value.length) list.push({ key: 'children', label: 'Подчинённые подразделения' })
  return list
})

const employeeColumns: Column<Profile>[] = [
  { key: 'full_name', label: 'ФИО', mobile: 'primary' },
  { key: 'position', label: 'Должность / роль' },
]
const childColumns: Column<Subdivision>[] = [
  { key: 'name', label: 'Подразделение', mobile: 'primary' },
  { key: 'type', label: 'Тип' },
  { key: 'head', label: 'Руководитель' },
  { key: 'staff_count', label: 'Сотрудники', align: 'right' },
]
const directionColumns: Column<Direction>[] = [
  { key: 'code', label: 'Шифр' },
  { key: 'name', label: 'Направление', mobile: 'primary' },
  { key: 'profile_name', label: 'Профиль' },
  { key: 'group_prefix', label: 'Префикс групп' },
]

const positionOf = (p: Profile) => roleLabel(p.highest_role, p.roles) || p.roles[0]?.name || '—'

function openProfile(p: Profile) {
  router.push(`/structure/employees/${p.id}`)
}
function openChild(s: Subdivision) {
  router.push(`/structure/subdivisions/${s.id}`)
}
function openDirection(d: Direction) {
  router.push(`/structure/directions/${d.id}`)
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    await Promise.all([store.ensureSubdivisionsLoaded(), store.ensureDirectionsLoaded()])
    const res = await fetchProfiles({ subdivision_id: id.value })
    // Сотрудники подразделения — по умолчанию сортируем по роли (от высшей к
    // низшей), с добивкой по ФИО.
    staff.value = res.items
      .filter((p) => !isStudentProfile(p))
      .sort(
        (a, b) =>
          roleLevel(b.highest_role) - roleLevel(a.highest_role) ||
          a.full_name.localeCompare(b.full_name, 'ru'),
      )
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось загрузить подразделение'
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
      <button class="btn btn-ghost btn-sm" type="button" @click="router.push('/structure/subdivisions')">
        <Icon name="arrow-left" :size="16" /><span>К подразделениям</span>
      </button>
    </div>

    <Skeleton v-if="loading" variant="profile" />
    <ErrorBanner v-else-if="error" :message="error" @retry="load" />
    <div v-else-if="!subdivision" class="empty-state"><p>Подразделение не найдено.</p></div>

    <template v-else>
      <PageHeader :title="subdivision.name" :description="typeLabel">
        <template v-if="can.canExportProfiles() || auth.isSuperuser" #actions>
          <button
            v-if="can.canExportProfiles()"
            class="btn btn-secondary"
            type="button"
            :disabled="!staff.length"
            @click="exportOpen = true"
          >
            <Icon name="download" :size="16" /><span>Экспорт сотрудников в Excel</span>
          </button>
          <button
            v-if="auth.isSuperuser"
            class="btn btn-danger"
            type="button"
            :disabled="deleting"
            @click="removeSubdivision"
          >
            <Icon name="trash" :size="16" /><span>{{ deleting ? 'Удаление…' : 'Удалить' }}</span>
          </button>
        </template>
      </PageHeader>

      <ProfileExportModal
        :open="exportOpen"
        kind="employees"
        :filters="{ subdivision_id: subdivision.id }"
        :count="staff.length"
        @close="exportOpen = false"
      />

      <TabNav v-model="tab" :tabs="tabs" />

      <section v-if="tab === 'overview'" class="panel">
        <dl class="detail-grid">
          <div><dt>Название</dt><dd>{{ subdivision.name }}</dd></div>
          <div><dt>Тип</dt><dd>{{ typeLabel }}</dd></div>
          <div v-if="subdivision.mailing_email"><dt>Почта рассылки</dt><dd><a :href="`mailto:${subdivision.mailing_email}`">{{ subdivision.mailing_email }}</a></dd></div>
          <div>
            <dt>Подчиняется</dt>
            <dd>
              <RouterLink v-if="parent" :to="`/structure/subdivisions/${parent.id}`" class="table-link">
                {{ parent.name }}
              </RouterLink>
              <span v-else class="table-note">—</span>
            </dd>
          </div>
          <div>
            <dt>Руководитель подразделения</dt>
            <dd>
              <RouterLink v-if="head" :to="`/structure/employees/${head.id}`" class="table-link">
                {{ head.full_name }}
              </RouterLink>
              <span v-else class="table-note">не назначен</span>
            </dd>
          </div>
        </dl>
      </section>

      <DataTable
        v-else-if="tab === 'employees'"
        :columns="employeeColumns"
        :rows="staff"
        empty-message="В подразделении нет сотрудников"
        clickable
        @row-click="openProfile"
      >
        <template #cell-full_name="{ row }">
          <RouterLink :to="`/structure/employees/${row.id}`" class="table-link" @click.stop>
            {{ row.full_name }}
          </RouterLink>
        </template>
        <template #cell-position="{ row }">{{ positionOf(row) }}</template>
      </DataTable>

      <DataTable
        v-else-if="tab === 'children'"
        :columns="childColumns"
        :rows="children"
        empty-message="Подчинённых подразделений нет"
        clickable
        @row-click="openChild"
      >
        <template #cell-name="{ row }">
          <RouterLink :to="`/structure/subdivisions/${row.id}`" class="table-link" @click.stop>
            {{ row.name }}
          </RouterLink>
        </template>
        <template #cell-type="{ row }">
          <span class="badge-pass">{{ subdivisionTypeLabel(row.type) }}</span>
        </template>
        <template #cell-head="{ row }">
          <RouterLink v-if="row.head" :to="`/structure/employees/${row.head.id}`" class="table-link" @click.stop>
            {{ row.head.full_name }}
          </RouterLink>
          <span v-else class="table-note">не назначен</span>
        </template>
        <template #cell-staff_count="{ row }">{{ row.staff_count }}</template>
      </DataTable>

      <DataTable
        v-else-if="tab === 'directions'"
        :columns="directionColumns"
        :rows="directions"
        empty-message="У кафедры нет направлений подготовки"
        clickable
        @row-click="openDirection"
      >
        <template #cell-code="{ row }">
          <span class="badge-pass">{{ row.code || '—' }}</span>
        </template>
        <template #cell-name="{ row }">
          <RouterLink :to="`/structure/directions/${row.id}`" class="table-link" @click.stop>
            {{ row.name }}
          </RouterLink>
        </template>
        <template #cell-group_prefix="{ row }">{{ row.group_prefix || '—' }}</template>
        <template #cell-profile_name="{ row }">{{ row.profile_name || '—' }}</template>
      </DataTable>
    </template>
  </div>
</template>
