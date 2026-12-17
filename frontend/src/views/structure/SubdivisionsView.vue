<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  subdivisionTypeLabel,
  subtreeIds,
  type Subdivision,
  type SubdivisionType,
} from '@/api/subdivisions'
import { fetchProfiles, isStudentProfile } from '@/api/profiles'
import { useStructureStore } from '@/stores/structure'
import { useAuthStore } from '@/stores/auth'
import { useCan } from '@/composables/useCan'
import { useAutoRefresh } from '@/composables/useAutoRefresh'
import { useQuerySync } from '@/composables/useQuerySync'
import { buildSubdivisionDirectory, visibleSubdivisionRows, type DirectoryRow } from './subdivisionDirectory'
import PageHeader from '@/components/ui/PageHeader.vue'
import PersonLink from '@/components/ui/PersonLink.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'

const store = useStructureStore()
const router = useRouter()
const can = useCan()
const auth = useAuthStore()

const error = ref('')
const loading = computed(() => store.subdivisionsLoading && !store.hasLoadedSubdivisions)


const columns: Column<DirectoryRow<Subdivision>>[] = [
  { key: 'name', label: 'Название', mobile: 'primary' },
  { key: 'short_name', label: 'Сокр.', mobile: 'hidden' },
  { key: 'type', label: 'Тип' },
  { key: 'head', label: 'Руководитель', mobile: 'hidden' },
]

const page = ref('1')
const size = ref('25')
const PAGE_SIZE_OPTIONS = [10, 25, 50]
useQuerySync({ page, size })

const pageSize = computed(() => {
  const n = Number(size.value)
  return PAGE_SIZE_OPTIONS.includes(n) ? n : 25
})
const pageNum = computed(() => Math.max(1, Number(page.value) || 1))
const expanded = ref(new Set<number>())
const directory = computed(() => buildSubdivisionDirectory(store.subdivisions))
const total = computed(() => directory.value.length)

function toggleSubdivision(id: number) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}
const paged = computed(() => {
  const start = (pageNum.value - 1) * pageSize.value
  return visibleSubdivisionRows(directory.value.slice(start, start + pageSize.value), expanded.value)
})

function openSubdivision(row: Subdivision) {
  router.push(`/structure/subdivisions/${row.id}`)
}

async function load(force = false, silent = false) {
  if (!silent) error.value = ''
  try {
    await Promise.all([store.ensureSubdivisionsLoaded(force), store.ensureDirectionsLoaded(force)])
  } catch (e) {
    if (!silent) error.value = e instanceof Error ? e.message : 'Не удалось загрузить подразделения'
  }
}

// --- Редактирование (только для админов структуры) ---
const isModalOpen = ref(false)
const editingId = ref<number | null>(null)
const submitting = ref(false)
const formError = ref('')
const form = reactive({
  name: '',
  short_name: '',
  type: 'department' as SubdivisionType,
  slug: '',
  head_profile_id: null as number | null,
  parent_id: null as number | null,
})
const isEditing = computed(() => editingId.value !== null)
const isAdministration = computed(() => isEditing.value && form.type === 'administration')

function openCreate() {
  editingId.value = null
  form.name = ''
  form.short_name = ''
  form.type = 'department'
  form.slug = ''
  form.head_profile_id = null
  form.parent_id = null
  headOptions.value = []
  formError.value = ''
  isModalOpen.value = true
}
function openEdit(item: Subdivision) {
  editingId.value = item.id
  form.name = item.name
  form.short_name = item.short_name
  form.type = item.type
  form.slug = item.slug
  form.head_profile_id = item.head_profile_id
  form.parent_id = item.parent_id
  initialHeadId = item.head_profile_id
  formError.value = ''
  isModalOpen.value = true
  if (canAssignHead.value) loadHeadOptions(item)
}

// --- Подчинённость (только глобальный менеджер структуры) ---
// Нельзя подчинить подразделение самому себе или своему подчинённому — такие
// варианты в списке не показываются; бэкенд проверяет то же.
const canSetParent = computed(() => auth.can('structure.subdivisions.manage.global'))
const parentOptions = computed<SelectOption<number | null>[]>(() => {
  const excluded = editingId.value !== null ? subtreeIds(store.subdivisions, editingId.value) : new Set<number>()
  return [
    { value: null, label: '— не подчиняется —' },
    ...store.subdivisions
      .filter((s) => !excluded.has(s.id))
      .map((s) => ({ value: s.id as number | null, label: `${s.name} · ${subdivisionTypeLabel(s.type)}` })),
  ]
})

// --- Руководитель (только администратор сайта) ---
// Выбирается из сотрудников подразделения; у нового подразделения их ещё нет,
// поэтому поле есть только при редактировании. Бэкенд проверяет то же самое.
const canAssignHead = computed(() => auth.isSuperuser)
const headOptions = ref<SelectOption<number | null>[]>([])
const headLoading = ref(false)
let initialHeadId: number | null = null
let headRequest = 0

async function loadHeadOptions(item: Subdivision) {
  const request = ++headRequest
  headLoading.value = true
  headOptions.value = []
  try {
    const res = await fetchProfiles({ subdivision_id: item.id, kind: 'staff', sort: 'full_name' })
    if (request !== headRequest) return
    const people = res.items
      .filter((p) => !isStudentProfile(p))
      .map((p) => ({ value: p.id as number | null, label: p.full_name }))
    // Прежний руководитель мог уйти из подразделения — показываем его, чтобы
    // поле не выглядело пустым, пока его не заменят.
    if (item.head && !people.some((o) => o.value === item.head?.id)) {
      people.unshift({ value: item.head.id, label: `${item.head.full_name} (не в подразделении)` })
    }
    headOptions.value = [{ value: null, label: '— не назначен —' }, ...people]
  } catch (e) {
    if (request === headRequest) {
      formError.value = e instanceof Error ? e.message : 'Не удалось загрузить сотрудников подразделения'
    }
  } finally {
    if (request === headRequest) headLoading.value = false
  }
}
function closeModal() {
  isModalOpen.value = false
}
async function submit() {
  if (!form.name.trim()) {
    formError.value = 'Укажите название'
    return
  }
  submitting.value = true
  formError.value = ''
  try {
    await store.saveSubdivision(editingId.value, {
      name: form.name.trim(),
      short_name: form.short_name.trim(),
      type: isEditing.value ? form.type : 'department',
      ...(form.slug.trim() ? { slug: form.slug.trim() } : {}),
      ...(canSetParent.value ? { parent_id: form.parent_id } : {}),
      ...(isEditing.value && canAssignHead.value && form.head_profile_id !== initialHeadId
        ? { head_profile_id: form.head_profile_id }
        : {}),
    })
    closeModal()
  } catch (e) {
    formError.value = e instanceof Error ? e.message : 'Не удалось сохранить подразделение'
  } finally {
    submitting.value = false
  }
}

onMounted(() => load())
useAutoRefresh(() => load(true, true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <PageHeader title="Подразделения" description="Администрация сайта, директорат, учебный отдел и кафедры института.">
      <template #actions>
        <button class="btn btn-secondary" type="button" @click="router.push('/structure/subdivisions/map')">
          <Icon name="sitemap" :size="16" /><span>Карта подразделений</span>
        </button>
        <button v-if="can.canManageStructure()" class="btn btn-primary" type="button" @click="openCreate">
          Создать кафедру
        </button>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="() => load(true)" />

    <DataTable
      :columns="columns"
      :rows="paged"
      :loading="loading"
      :page="pageNum"
      :page-size="pageSize"
      :page-size-options="PAGE_SIZE_OPTIONS"
      :total="total"
      empty-message="Подразделения не найдены"
      clickable
      @row-click="openSubdivision"
      @update:page="(p) => (page = String(p))"
      @update:page-size="(s) => { size = String(s); page = '1' }"
    >
      <template #cell-name="{ row }">
        <div class="subdivision-name" :style="{ paddingInlineStart: `${row.depth * 24}px` }">
          <button
            v-if="row.hasChildren"
            class="subdivision-toggle"
            type="button"
            :aria-expanded="expanded.has(row.id)"
            :aria-label="`${expanded.has(row.id) ? 'Свернуть' : 'Раскрыть'} подразделение «${row.name}»`"
            @click.stop="toggleSubdivision(row.id)"
          >
            <Icon :name="expanded.has(row.id) ? 'chevron-down' : 'chevron-right'" :size="14" />
          </button>
          <RouterLink :to="`/structure/subdivisions/${row.id}`" class="table-link" @click.stop>{{ row.name }}</RouterLink>
        </div>
      </template>
      <template #cell-short_name="{ row }">
        <span class="table-note">{{ row.short_name || '—' }}</span>
      </template>
      <template #cell-type="{ row }">
        <span class="badge-pass">{{ subdivisionTypeLabel(row.type) }}</span>
      </template>
      <template #cell-head="{ row }">
        <PersonLink
          v-if="row.head"
          :name="row.head.full_name"
          :profile-id="row.head.id"
          :avatar-url="row.head.avatar_url"
          short
          avatar
        />
        <span v-else class="table-note">—</span>
      </template>
      <template v-if="can.canManageStructure()" #actions="{ row }">
        <div class="row-actions">
          <button class="icon-btn icon-btn-sm" type="button" title="Редактировать" @click.stop="openEdit(row)">
            <Icon name="edit" :size="15" />
          </button>
        </div>
      </template>
    </DataTable>

    <Teleport to="body">
      <div v-if="isModalOpen" class="modal-overlay" @click.self="closeModal">
        <section class="modal-panel" role="dialog" aria-modal="true">
          <div class="section-header">
            <h3 class="modal-title">{{ isEditing ? 'Редактирование подразделения' : 'Новая кафедра' }}</h3>
            <button class="btn btn-ghost" type="button" @click="closeModal">Закрыть</button>
          </div>
          <ErrorBanner v-if="formError" :message="formError" @retry="submit" />
          <div class="field-grid">
            <label class="field">
              <span class="field-label">Название</span>
              <input class="input" v-model="form.name" :readonly="isAdministration" autocomplete="off" />
            </label>
            <label class="field">
              <span class="field-label">Тип</span>
              <input class="input" :value="subdivisionTypeLabel(form.type)" readonly />
            </label>
            <label class="field">
              <span class="field-label">Сокращённое название</span>
              <input class="input" v-model="form.short_name" autocomplete="off" maxlength="32" placeholder="Например: ИП" />
            </label>
            <label v-if="canSetParent" class="field">
              <span class="field-label">Подчиняется</span>
              <SelectMenu v-model="form.parent_id" :options="parentOptions" aria-label="Подчиняется" />
            </label>
            <label v-if="isEditing && canAssignHead" class="field">
              <span class="field-label">Руководитель</span>
              <SelectMenu
                v-model="form.head_profile_id"
                :options="headOptions"
                :disabled="headLoading || headOptions.length <= 1"
                :placeholder="headLoading ? 'Загрузка сотрудников…' : 'В подразделении нет сотрудников'"
                aria-label="Руководитель"
              />
            </label>
            <label class="field">
              <span class="field-label">Слаг (необязательно)</span>
              <input class="input" v-model="form.slug" autocomplete="off" placeholder="генерируется автоматически" />
            </label>
          </div>
          <div class="action-row" style="margin-top: 18px">
            <button class="btn btn-primary" type="button" :disabled="submitting" @click="submit">
              {{ submitting ? 'Сохранение…' : isEditing ? 'Сохранить' : 'Создать' }}
            </button>
            <button class="btn btn-secondary" type="button" @click="closeModal">Отмена</button>
          </div>
        </section>
      </div>
    </Teleport>
  </div>
</template>


<style scoped>
.subdivision-name {
  display: flex;
  align-items: center;
  gap: 8px;
}
.subdivision-toggle {
  flex: 0 0 24px;
  width: 24px;
  height: 24px;
}
.subdivision-toggle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
}
.subdivision-toggle:hover {
  color: var(--text);
  background: var(--accent-soft);
}
.subdivision-toggle:focus-visible {
  outline: 2px solid var(--link-color);
  outline-offset: 2px;
}
.subdivision-name .table-link {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}
</style>
