<script setup lang="ts">
import { computed, onActivated, onMounted, ref, watch } from 'vue'
import {
  bulkFound,
  confirmFound,
  listFound,
  rejectFound,
  updateFound,
  type ConfidenceBand,
  type FoundList,
  type FoundPublication,
  type FoundStatus,
} from '@/api/science'
import { HttpError } from '@/api/errors'
import { useAuthStore } from '@/stores/auth'
import { useToast } from '@/composables/useToast'
import { useQuerySync } from '@/composables/useQuerySync'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import {
  confidenceBadge,
  confidencePercent,
  doiUrl,
  formatDateTime,
  matchMethodTitle,
  plural,
} from './scienceFormat'
import '../requests/requests.css'
import './science.css'

// «Найденные статьи» (бывш. «На уточнении» портала). Сотрудник видит свои
// находки, руководство — находки своей области. Подтверждённая уходит отсюда
// в «Мои статьи» автора и во «Все статьи», отклонённая — просто уходит.
const auth = useAuthStore()
const toast = useToast()
const admin = computed(() => auth.canViewAllPublications)

const data = ref<FoundList | null>(null)
const loading = ref(false)
const error = ref('')
const search = ref('')
const confidence = ref('')
const status = ref('PENDING')
const page = ref('1')
const PAGE_SIZE = 20
useQuerySync({ q: search, confidence, status, page })

const pageNum = computed(() => Math.max(1, Number(page.value) || 1))
watch([search, confidence, status], () => { page.value = '1' })

const statusOptions: SelectOption<string>[] = [
  { value: 'PENDING', label: 'Ждут подтверждения' },
  { value: 'CONFIRMED', label: 'Подтверждённые' },
  { value: 'REJECTED', label: 'Отклонённые' },
  { value: 'ALL', label: 'Все' },
]
const confidenceOptions: SelectOption<string>[] = [
  { value: '', label: 'Любая уверенность' },
  { value: 'high', label: 'Высокая (от 90%)' },
  { value: 'medium', label: 'Средняя (75–89%)' },
]

const columns = computed<Column<FoundPublication>[]>(() => [
  { key: 'select', label: '', width: '36px', mobile: 'hidden' },
  { key: 'title', label: 'Найденная статья', mobile: 'primary' },
  ...(admin.value ? [{ key: 'full_name', label: 'Сотрудник', width: '200px' } as Column<FoundPublication>] : []),
  { key: 'confidence_score', label: 'Уверенность', width: '120px' },
  { key: 'actions', label: '', width: '250px', align: 'right' },
])

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await listFound({
      status: status.value as FoundStatus | 'ALL',
      search: search.value,
      confidence: confidence.value as ConfidenceBand | '',
      page: pageNum.value,
      page_size: PAGE_SIZE,
    })
    selected.value = selected.value.filter((id) => data.value?.items.some((i) => i.id === id && i.can_decide))
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить найденные статьи'
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch([search, confidence, status, page], load)
let activatedOnce = false
onActivated(() => {
  if (!activatedOnce) {
    activatedOnce = true
    return
  }
  void load()
})

// --- Действия ---
const busy = ref<number | null>(null)

async function decide(item: FoundPublication, action: 'confirm' | 'reject') {
  if (action === 'confirm' ? item.can_confirm !== true : item.can_reject !== true) return
  busy.value = item.id
  try {
    if (action === 'confirm') {
      await confirmFound(item.id)
      toast.success(
        item.profile_id === auth.profileId
          ? 'Статья подтверждена и добавлена в «Мои статьи»'
          : `Статья подтверждена и добавлена в статьи сотрудника: ${item.full_name}`,
      )
    } else {
      await rejectFound(item.id)
      toast.info('Статья отклонена')
    }
    await load()
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось сохранить решение')
  } finally {
    busy.value = null
  }
}

// Групповые действия, как BulkBar портала.
const selected = ref<number[]>([])
const decidable = computed(() => (data.value?.items ?? []).filter((i) => i.can_decide))
const canBulkConfirm = computed(() => (data.value?.items ?? []).some(i => selected.value.includes(i.id) && i.can_confirm === true))
const canBulkReject = computed(() => (data.value?.items ?? []).some(i => selected.value.includes(i.id) && i.can_reject === true))
const allSelected = computed(() => decidable.value.length > 0 && decidable.value.every((i) => selected.value.includes(i.id)))
const bulkBusy = ref(false)

function toggle(id: number) {
  selected.value = selected.value.includes(id) ? selected.value.filter((x) => x !== id) : [...selected.value, id]
}

function toggleAll() {
  selected.value = allSelected.value ? [] : decidable.value.map((i) => i.id)
}

async function bulk(action: 'confirm' | 'reject') {
  const eligible = selected.value.filter(id => data.value?.items.some(item => item.id === id && (action === 'confirm' ? item.can_confirm === true : item.can_reject === true)))
  if (!eligible.length) return
  bulkBusy.value = true
  try {
    const result = await bulkFound(eligible, action)
    const word = action === 'confirm' ? 'Подтверждено' : 'Отклонено'
    const skipped = result.skipped.length ? `, пропущено: ${result.skipped.length}` : ''
    toast.success(`${word}: ${result.done.length} ${plural(result.done.length, 'статья', 'статьи', 'статей')}${skipped}`)
    selected.value = []
    await load()
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось выполнить действие')
  } finally {
    bulkBusy.value = false
  }
}

// «Исправить» — правка данных находки до подтверждения.
const editing = ref<number | null>(null)
const draft = ref({ title: '', authors: '', doi: '', journal: '', year: '' })
const saving = ref(false)

function startEdit(item: FoundPublication) {
  if (item.can_edit !== true) return
  editing.value = item.id
  draft.value = {
    title: item.title,
    authors: item.authors,
    doi: item.doi,
    journal: item.journal,
    year: item.year ? String(item.year) : '',
  }
}

async function saveEdit(item: FoundPublication, andConfirm: boolean) {
  if (item.can_edit !== true || (andConfirm && item.can_confirm !== true)) return
  saving.value = true
  try {
    await updateFound(item.id, {
      title: draft.value.title.trim(),
      authors: draft.value.authors.trim(),
      doi: draft.value.doi.trim().replace(/^https?:\/\/(?:dx\.)?doi\.org\//i, ''),
      journal: draft.value.journal.trim(),
      year: /^\d{4}$/.test(draft.value.year.trim()) ? Number(draft.value.year.trim()) : null,
    })
    editing.value = null
    if (andConfirm) await decide(item, 'confirm')
    else {
      toast.success('Изменения сохранены')
      await load()
    }
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось сохранить изменения')
  } finally {
    saving.value = false
  }
}

const STATUS_TITLES: Record<FoundStatus, { title: string; badge: string }> = {
  PENDING: { title: 'Ждёт', badge: 'badge-scheduled' },
  CONFIRMED: { title: 'Подтверждена', badge: 'badge-pass' },
  REJECTED: { title: 'Отклонена', badge: 'badge-fail' },
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Найденные статьи"
      :description="admin
        ? 'Статьи, которые поиск сопоставил с сотрудниками вашей области. Подтвердите авторство — статья появится у сотрудника в «Моих статьях» и во «Всех статьях».'
        : 'Статьи, которые поиск сопоставил с вами. Подтвердите своё авторство — статья появится в «Моих статьях»; чужую отклоните.'"
    />

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <FilterBar
      v-model:search="search"
      search-placeholder="Название, авторы или DOI..."
      :active-count="(confidence ? 1 : 0) + (status !== 'PENDING' ? 1 : 0)"
    >
      <label class="field">
        <span class="field-label sr-only">Статус</span>
        <SelectMenu v-model="status" :options="statusOptions" aria-label="Статус" />
      </label>
      <label class="field">
        <span class="field-label sr-only">Уверенность</span>
        <SelectMenu v-model="confidence" :options="confidenceOptions" aria-label="Уверенность" />
      </label>
    </FilterBar>

    <div v-if="decidable.length" class="sc-bulk">
      <label class="checkbox-label">
        <input type="checkbox" :checked="allSelected" @change="toggleAll" />
        <span>Выбрать все на странице</span>
      </label>
      <template v-if="selected.length">
        <span class="sc-muted">Выбрано: {{ selected.length }}</span>
        <button v-if="canBulkConfirm" type="button" class="btn btn-primary btn-sm" :disabled="bulkBusy" @click="bulk('confirm')">
          <Icon name="check" :size="14" /> Подтвердить выбранные
        </button>
        <button v-if="canBulkReject" type="button" class="btn btn-danger btn-sm" :disabled="bulkBusy" @click="bulk('reject')">
          <Icon name="x" :size="14" /> Отклонить выбранные
        </button>
      </template>
    </div>

    <DataTable
      :columns="columns"
      :rows="data?.items ?? []"
      row-key="id"
      :loading="loading"
      :empty-message="status === 'PENDING' && !search && !confidence ? 'Новых найденных статей нет — всё разобрано' : 'Ничего не найдено'"
      :page="pageNum"
      :page-size="PAGE_SIZE"
      :total="data?.total ?? 0"
      @update:page="(value: number) => (page = String(value))"
    >
      <template #cell-select="{ row }">
        <input
          v-if="row.can_decide"
          type="checkbox"
          :checked="selected.includes(row.id)"
          :aria-label="`Выбрать: ${row.title}`"
          @change="toggle(row.id)"
        />
      </template>
      <template #cell-title="{ row }">
        <div class="sc-title">{{ row.title }}</div>
        <div v-if="row.authors" class="sc-muted sc-small sc-line">{{ row.authors }}</div>
        <div class="sc-meta sc-muted sc-small">
          <span v-if="row.journal">{{ row.journal }}</span>
          <span v-if="row.year">{{ row.year }}</span>
          <a v-if="row.doi" class="sc-doi" :href="doiUrl(row.doi)" target="_blank" rel="noopener noreferrer">{{ row.doi }}</a>
          <span>{{ row.source_title }} · {{ formatDateTime(row.created_at) }}</span>
          <span v-if="row.status !== 'PENDING'" :class="STATUS_TITLES[row.status].badge">{{ STATUS_TITLES[row.status].title }}</span>
        </div>
        <form v-if="editing === row.id" class="sc-edit" novalidate @submit.prevent="saveEdit(row, false)">
          <label class="field sc-wide">
            <span class="field-label">Название</span>
            <input v-model="draft.title" class="input" type="text" maxlength="2000" required />
          </label>
          <label class="field sc-wide">
            <span class="field-label">Авторы</span>
            <input v-model="draft.authors" class="input" type="text" maxlength="5000" />
          </label>
          <label class="field">
            <span class="field-label">DOI</span>
            <input v-model="draft.doi" class="input sc-mono" type="text" maxlength="200" />
          </label>
          <label class="field">
            <span class="field-label">Журнал</span>
            <input v-model="draft.journal" class="input" type="text" maxlength="500" />
          </label>
          <label class="field">
            <span class="field-label">Год</span>
            <input v-model="draft.year" class="input" inputmode="numeric" maxlength="4" />
          </label>
          <div class="action-row sc-wide">
            <button type="button" class="btn btn-ghost btn-sm" :disabled="saving" @click="editing = null">Отмена</button>
            <button type="submit" class="btn btn-secondary btn-sm" :disabled="saving || !draft.title.trim()">Сохранить</button>
            <button v-if="row.can_confirm === true" type="button" class="btn btn-primary btn-sm" :disabled="saving || !draft.title.trim()" @click="saveEdit(row, true)">
              Сохранить и подтвердить
            </button>
          </div>
        </form>
      </template>
      <template #cell-full_name="{ row }">
        <div>{{ row.full_name }}</div>
      </template>
      <template #cell-confidence_score="{ row }">
        <span :class="confidenceBadge(row.confidence_score)" class="sc-confidence">{{ confidencePercent(row.confidence_score) }}%</span>
        <div v-if="matchMethodTitle(row)" class="sc-muted sc-small">{{ matchMethodTitle(row) }}</div>
      </template>
      <template #cell-actions="{ row }">
        <div v-if="row.can_decide && editing !== row.id" class="sc-found-actions">
          <button v-if="row.can_confirm === true" type="button" class="btn btn-primary btn-sm" :disabled="busy === row.id" @click="decide(row, 'confirm')">
            <Icon name="check" :size="14" /> Подтвердить
          </button>
          <button v-if="row.can_edit === true" type="button" class="btn btn-secondary btn-sm" :disabled="busy === row.id" aria-label="Исправить" @click="startEdit(row)">
            <Icon name="edit" :size="14" />
          </button>
          <button v-if="row.can_reject === true" type="button" class="btn btn-danger btn-sm" :disabled="busy === row.id" aria-label="Отклонить" @click="decide(row, 'reject')">
            <Icon name="x" :size="14" />
          </button>
        </div>
        <RouterLink
          v-else-if="row.publication_id"
          :to="{ name: 'science-publication', params: { id: row.publication_id } }"
          class="btn btn-secondary btn-sm"
        >Открыть статью</RouterLink>
      </template>
    </DataTable>
  </div>
</template>
