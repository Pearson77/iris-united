<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import {
  closeSemester,
  createCategory,
  createPrize,
  deleteCategory,
  deletePrize,
  getPrizeCatalog,
  getProactiveMeta,
  getSettings,
  listCategories,
  listTrackedEvents,
  openSemester,
  saveSettings,
  setEventPoints,
  updateCategory,
  updatePrize,
  uploadPrizeImage,
  type AchievementCategory,
  type Prize,
  type ProactiveMeta,
  type SettingItem,
  type TrackedEvent,
} from '@/api/proactive'
import { HttpError } from '@/api/errors'
import { useToast } from '@/composables/useToast'
import { useConfirm } from '@/composables/useConfirm'
import { useQuerySync } from '@/composables/useQuerySync'
import PageHeader from '@/components/ui/PageHeader.vue'
import TabNav from '@/components/ui/TabNav.vue'
import DatePicker from '@/components/ui/DatePicker.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import { formatDate, pointsText } from './proactiveFormat'
import '../requests/requests.css'
import './proactive.css'

// Настройки раздела для его администратора: семестры, категории
// активности, виды достижений со стандартными баллами, каталог призов, тарифы
// мероприятий и баллы по умолчанию.
const toast = useToast()
const { confirm } = useConfirm()

const TABS = [
  { key: 'semesters', label: 'Семестры' },
  { key: 'levels', label: 'Категории активности' },
  { key: 'categories', label: 'Виды достижений' },
  { key: 'prizes', label: 'Призы' },
  { key: 'events', label: 'Мероприятия' },
  { key: 'points', label: 'Баллы по умолчанию' },
]
const tab = ref('semesters')
useQuerySync({ tab })
const activeTab = computed({
  get: () => (TABS.some((item) => item.key === tab.value) ? tab.value : 'semesters'),
  set: (value: string) => { tab.value = value },
})

const meta = ref<ProactiveMeta | null>(null)
const error = ref('')
const busy = ref(false)

function failure(err: unknown, fallback: string) {
  toast.error(err instanceof HttpError ? err.message : fallback)
}

async function loadMeta() {
  error.value = ''
  try {
    meta.value = await getProactiveMeta()
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить настройки'
  }
}

// --- Семестры ---
const semesterForm = reactive({ title: '', starts_on: '', ends_on: '' })

async function addSemester() {
  if (!semesterForm.title.trim() || !semesterForm.starts_on || !semesterForm.ends_on) {
    toast.error('Заполните название и даты семестра')
    return
  }
  busy.value = true
  try {
    await openSemester({ ...semesterForm, title: semesterForm.title.trim() })
    toast.success('Семестр открыт — баллы у всех начинаются с нуля')
    Object.assign(semesterForm, { title: '', starts_on: '', ends_on: '' })
    await loadMeta()
  } catch (err) {
    failure(err, 'Не удалось открыть семестр')
  } finally {
    busy.value = false
  }
}

async function finishSemester(id: number, title: string) {
  const ok = await confirm({
    title: `Закрыть семестр «${title}»?`,
    message:
      'Итоги и категории студентов зафиксируются и больше не изменятся. Неистраченные баллы сгорят: в новом семестре всё начнётся с нуля.',
    confirmLabel: 'Закрыть семестр',
  })
  if (!ok) return
  busy.value = true
  try {
    const result = await closeSemester(id)
    toast.success(`Семестр закрыт, итоги ${result.students} студентов зафиксированы`)
    await loadMeta()
  } catch (err) {
    failure(err, 'Не удалось закрыть семестр')
  } finally {
    busy.value = false
  }
}

// --- Виды достижений ---
const categories = ref<AchievementCategory[]>([])
const categoryForm = reactive({ id: 0, title: '', default_points: '', description: '', is_active: true, sort: 0 })
const editedCategory = computed(() => categories.value.find(item => item.id === categoryForm.id))

async function loadCategories() {
  try {
    categories.value = (await listCategories()).items
  } catch (err) {
    failure(err, 'Не удалось загрузить виды достижений')
  }
}

function editCategory(item: AchievementCategory) {
  Object.assign(categoryForm, { ...item, default_points: String(item.default_points) })
}

function resetCategory() {
  Object.assign(categoryForm, { id: 0, title: '', default_points: '', description: '', is_active: true, sort: 0 })
}

async function saveCategory() {
  const value = Number(categoryForm.default_points)
  if (!categoryForm.title.trim() || !Number.isInteger(value) || value < 0) {
    toast.error('Укажите название и стандартные баллы')
    return
  }
  busy.value = true
  try {
    const body = {
      title: categoryForm.title.trim(),
      description: categoryForm.description.trim(),
      default_points: value,
      is_active: categoryForm.is_active,
      sort: Number(categoryForm.sort) || 0,
    }
    if (categoryForm.id) await updateCategory(categoryForm.id, body)
    else await createCategory(body)
    resetCategory()
    await loadCategories()
  } catch (err) {
    failure(err, 'Не удалось сохранить вид достижения')
  } finally {
    busy.value = false
  }
}

async function removeCategory(item: AchievementCategory) {
  if (!(await confirm({ title: `Удалить «${item.title}»?`, message: 'Поданные достижения сохранят название вида.', confirmLabel: 'Удалить' }))) return
  try {
    await deleteCategory(item.id)
    await loadCategories()
  } catch (err) {
    failure(err, 'Не удалось удалить вид достижения')
  }
}

// --- Призы ---
const prizes = ref<Prize[]>([])
const prizeForm = reactive({ id: 0, title: '', description: '', price: '', stock: '', is_active: true, sort: 0 })
const prizeImage = ref<File | null>(null)
const prizeImageInput = ref<HTMLInputElement | null>(null)
// Фото у формы: выбранное, ещё не загруженное, — иначе нынешнее фото приза.
const prizeImageUrl = ref<string | null>(null)
const prizeObjectUrl = ref<string | null>(null)
const prizePreview = computed(() => prizeObjectUrl.value || prizeImageUrl.value)
watch(prizeImage, (file) => {
  if (prizeObjectUrl.value) URL.revokeObjectURL(prizeObjectUrl.value)
  prizeObjectUrl.value = file ? URL.createObjectURL(file) : null
})
onBeforeUnmount(() => {
  if (prizeObjectUrl.value) URL.revokeObjectURL(prizeObjectUrl.value)
})

async function loadPrizes() {
  try {
    prizes.value = (await getPrizeCatalog(true)).items
  } catch (err) {
    failure(err, 'Не удалось загрузить призы')
  }
}

function editPrize(item: Prize) {
  Object.assign(prizeForm, {
    id: item.id,
    title: item.title,
    description: item.description,
    price: String(item.price),
    stock: item.stock == null ? '' : String(item.stock),
    is_active: item.is_active,
    sort: item.sort,
  })
  prizeImageUrl.value = item.image_url
  clearImage()
}

function resetPrize() {
  Object.assign(prizeForm, { id: 0, title: '', description: '', price: '', stock: '', is_active: true, sort: 0 })
  prizeImageUrl.value = null
  clearImage()
}

function pickImage(event: Event) {
  const input = event.target as HTMLInputElement
  prizeImage.value = input.files?.[0] ?? null
}

function clearImage() {
  prizeImage.value = null
  // Иначе повторный выбор того же файла не вызовет `change`.
  if (prizeImageInput.value) prizeImageInput.value.value = ''
}

async function savePrize() {
  const price = Number(prizeForm.price)
  const stock = prizeForm.stock.trim() === '' ? null : Number(prizeForm.stock)
  if (!prizeForm.title.trim() || !Number.isInteger(price) || price < 1) {
    toast.error('Укажите название и цену — целое число баллов')
    return
  }
  if (stock != null && (!Number.isInteger(stock) || stock < 0)) {
    toast.error('Остаток — целое число или пусто, если без ограничения')
    return
  }
  busy.value = true
  try {
    const body = {
      title: prizeForm.title.trim(),
      description: prizeForm.description.trim(),
      price,
      stock,
      is_active: prizeForm.is_active,
      sort: Number(prizeForm.sort) || 0,
    }
    const saved = prizeForm.id ? await updatePrize(prizeForm.id, body) : await createPrize(body)
    if (prizeImage.value) await uploadPrizeImage(saved.id, prizeImage.value)
    resetPrize()
    await loadPrizes()
  } catch (err) {
    failure(err, 'Не удалось сохранить приз')
  } finally {
    busy.value = false
  }
}

async function removePrize(item: Prize) {
  if (!(await confirm({ title: `Удалить «${item.title}»?`, message: 'Если на приз уже подавали заявки, его можно только скрыть.', confirmLabel: 'Удалить' }))) return
  try {
    await deletePrize(item.id)
    await loadPrizes()
  } catch (err) {
    failure(err, 'Не удалось удалить приз')
  }
}

const prizeColumns: Column<Prize>[] = [
  { key: 'title', label: 'Приз', mobile: 'primary' },
  { key: 'price', label: 'Цена', width: '100px', align: 'right' },
  { key: 'stock', label: 'Остаток', width: '100px', align: 'right' },
  { key: 'actions', label: '', width: '170px' },
]

// --- Мероприятия ---
const events = ref<TrackedEvent[]>([])
const defaultEventPoints = ref(0)
const eventDrafts = reactive<Record<number, string>>({})

async function loadEvents() {
  try {
    const response = await listTrackedEvents()
    events.value = response.items
    defaultEventPoints.value = response.default_points
    for (const item of response.items) eventDrafts[item.event_id] = item.points == null ? '' : String(item.points)
  } catch (err) {
    failure(err, 'Не удалось загрузить мероприятия')
  }
}

async function saveEventPoints(item: TrackedEvent) {
  const raw = (eventDrafts[item.event_id] ?? '').trim()
  const value = raw === '' ? null : Number(raw)
  if (value != null && (!Number.isInteger(value) || value < 0)) {
    toast.error('Баллы — целое число не меньше нуля, пусто — по умолчанию')
    return
  }
  try {
    const saved = await setEventPoints(item.event_id, value)
    Object.assign(item, saved)
    toast.success(`«${item.title}»: ${pointsText(saved.effective_points)} каждому участнику`)
  } catch (err) {
    failure(err, 'Не удалось сохранить тариф')
  }
}

const eventColumns: Column<TrackedEvent>[] = [
  { key: 'title', label: 'Мероприятие', mobile: 'primary' },
  { key: 'participants_count', label: 'Участников', width: '110px', align: 'right' },
  { key: 'points', label: 'Баллов участнику', width: '230px' },
]

// --- Баллы по умолчанию ---
const settings = ref<SettingItem[]>([])
const settingDrafts = reactive<Record<string, string>>({})

async function loadSettings() {
  try {
    settings.value = (await getSettings()).items
    for (const item of settings.value) settingDrafts[item.key] = String(item.value)
  } catch (err) {
    failure(err, 'Не удалось загрузить настройки')
  }
}

async function persistSettings() {
  const values: Record<string, number> = {}
  for (const item of settings.value) {
    const value = Number(settingDrafts[item.key])
    if (!Number.isInteger(value) || value < 0) {
      toast.error(`«${item.title}» — целое число не меньше нуля`)
      return
    }
    values[item.key] = value
  }
  busy.value = true
  try {
    settings.value = (await saveSettings(values)).items
    toast.success('Сохранено. Мероприятия без своего тарифа пересчитаны.')
  } catch (err) {
    failure(err, 'Не удалось сохранить')
  } finally {
    busy.value = false
  }
}

const loaders: Record<string, () => Promise<void>> = {
  semesters: loadMeta,
  levels: loadMeta,
  categories: loadCategories,
  prizes: loadPrizes,
  events: loadEvents,
  points: loadSettings,
}

onMounted(async () => {
  await loadMeta()
  await loaders[activeTab.value]?.()
})
watch(activeTab, (value) => { void loaders[value]?.() })
</script>

<template>
  <div class="page">
    <PageHeader title="Настройки раздела" description="Семестры, категории активности, виды достижений, каталог призов и тарифы начислений." />
    <ErrorBanner v-if="error" :message="error" @retry="loadMeta" />

    <TabNav v-model="activeTab" :tabs="TABS" />

    <!-- Семестры -->
    <div v-if="activeTab === 'semesters'" class="pa-stack" style="margin-top: 16px">
      <section v-if="!meta?.active_semester" class="rq-card pa-stack">
        <h2 class="rq-card-title">Открыть семестр</h2>
        <form class="pa-inline-form" @submit.prevent="addSemester">
          <label class="field">
            <span class="field-label">Название</span>
            <input v-model="semesterForm.title" class="input" type="text" maxlength="120" placeholder="Осень 2026" />
          </label>
          <label class="field">
            <span class="field-label">Начало</span>
            <DatePicker v-model="semesterForm.starts_on" aria-label="Начало семестра" :max="semesterForm.ends_on || undefined" />
          </label>
          <label class="field">
            <span class="field-label">Конец</span>
            <DatePicker v-model="semesterForm.ends_on" aria-label="Конец семестра" :min="semesterForm.starts_on || undefined" />
          </label>
          <button type="submit" class="btn btn-primary" :disabled="busy">Открыть</button>
        </form>
        <p class="rq-hint">Мероприятия засчитываются в семестр по дате проведения.</p>
      </section>

      <section class="rq-card">
        <h2 class="rq-card-title">Все семестры</h2>
        <p v-if="!meta?.semesters.length" class="rq-hint">Семестров ещё нет.</p>
        <ul class="pa-files">
          <li v-for="item in meta?.semesters ?? []" :key="item.id">
            <span class="pa-title">{{ item.title }}</span>
            <span class="pa-muted pa-small">{{ formatDate(item.starts_on) }} — {{ formatDate(item.ends_on) }}</span>
            <span :class="item.status === 'active' ? 'badge-pass' : 'badge-inactive'">{{ item.status_title }}</span>
            <button
              v-if="item.status === 'active'"
              type="button"
              class="btn btn-secondary btn-sm"
              :disabled="busy"
              @click="finishSemester(item.id, item.title)"
            >Закрыть и зафиксировать итоги</button>
          </li>
        </ul>
      </section>
    </div>

    <!-- Категории активности -->
    <div v-else-if="activeTab === 'levels'" class="pa-stack" style="margin-top: 16px">
      <section class="rq-card pa-stack">
        <h2 class="rq-card-title">Категории активности</h2>
        <p class="rq-hint">Умеренная, высокая и наивысшая активность. Балльные пороги отменены.</p>
        <p class="rq-hint">Алгоритм кластеризации пока не реализован. Новые категории автоматически не присваиваются, в том числе при закрытии семестра.</p>
        <p class="rq-hint">Ранее зафиксированные категории закрытых семестров сохраняются.</p>
      </section>
    </div>

    <!-- Виды достижений -->
    <div v-else-if="activeTab === 'categories'" class="pa-stack" style="margin-top: 16px">
      <section class="rq-card pa-stack">
        <h2 class="rq-card-title">{{ categoryForm.id ? 'Изменить вид' : 'Новый вид достижения' }}</h2>
        <form class="pa-inline-form" @submit.prevent="saveCategory">
          <label class="field">
            <span class="field-label">Название</span>
            <input v-model="categoryForm.title" class="input" type="text" maxlength="200" placeholder="Выездное мероприятие" />
          </label>
          <label v-if="!editedCategory || editedCategory.scoring_kind === 'weighted'" class="field">
            <span class="field-label">Стандартные баллы</span>
            <input v-model="categoryForm.default_points" class="input" type="number" min="0" step="1" inputmode="numeric" />
          </label>
          <div v-if="editedCategory?.scoring_kind === 'subtypes'" class="pa-wide rq-hint">
            <p v-for="subtype in editedCategory.subtypes" :key="subtype.code">
              {{ subtype.title }} — {{ subtype.points == null ? 'на усмотрение проверяющего' : pointsText(subtype.points) }}
            </p>
          </div>
          <p v-if="editedCategory?.scoring_kind === 'manual'" class="pa-wide rq-hint">Баллы определяет проверяющий.</p>
          <label class="field pa-wide">
            <span class="field-label">Что подходит</span>
            <input v-model="categoryForm.description" class="input" type="text" maxlength="4000" placeholder="Подсказка студенту при подаче" />
          </label>
          <label class="switch-field pa-wide">
            <span class="switch">
              <input v-model="categoryForm.is_active" type="checkbox" role="switch" />
              <span class="switch-track"></span>
              <span class="switch-thumb"></span>
            </span>
            <span class="switch-field-label">Доступен для подачи</span>
          </label>
          <div class="pa-wide action-row">
            <button type="submit" class="btn btn-primary" :disabled="busy">Сохранить</button>
            <button v-if="categoryForm.id" type="button" class="btn btn-secondary" @click="resetCategory">Отмена</button>
          </div>
        </form>
      </section>
      <section class="rq-card">
        <p v-if="!categories.length" class="rq-hint">Категории достижений пока не настроены.</p>
        <ul class="pa-files">
          <li v-for="item in categories" :key="item.id">
            <span class="pa-title">{{ item.title }}</span>
            <span class="pa-muted pa-small">{{ item.scoring_kind === 'weighted' ? pointsText(item.default_points ?? 0) : item.scoring_kind === 'subtypes' ? 'По типу достижения' : 'На усмотрение проверяющего' }}</span>
            <span v-if="!item.is_active" class="badge-inactive">Скрыт</span>
            <button type="button" class="btn btn-secondary btn-sm" @click="editCategory(item)">Изменить</button>
            <button type="button" class="btn btn-secondary btn-sm" style="margin-left: 0" :aria-label="`Удалить ${item.title}`" @click="removeCategory(item)">
              <Icon name="trash" :size="14" />
            </button>
          </li>
        </ul>
      </section>
    </div>

    <!-- Призы -->
    <div v-else-if="activeTab === 'prizes'" class="pa-stack" style="margin-top: 16px">
      <section class="rq-card pa-stack">
        <h2 class="rq-card-title">{{ prizeForm.id ? 'Изменить приз' : 'Новый приз' }}</h2>
        <form class="pa-inline-form" @submit.prevent="savePrize">
          <label class="field">
            <span class="field-label">Название</span>
            <input v-model="prizeForm.title" class="input" type="text" maxlength="200" placeholder="Пауэрбанк" />
          </label>
          <label class="field">
            <span class="field-label">Цена, баллов</span>
            <input v-model="prizeForm.price" class="input" type="number" min="1" step="1" inputmode="numeric" />
          </label>
          <label class="field">
            <span class="field-label">Остаток, шт.</span>
            <input v-model="prizeForm.stock" class="input" type="number" min="0" step="1" inputmode="numeric" placeholder="Без ограничения" />
          </label>
          <label class="field pa-wide">
            <span class="field-label">Описание</span>
            <input v-model="prizeForm.description" class="input" type="text" maxlength="4000" placeholder="Необязательно" />
          </label>
          <div class="field pa-wide">
            <span class="field-label">Фото</span>
            <div class="pa-photo">
              <div v-if="prizePreview" class="pa-photo-preview">
                <img :src="prizePreview" alt="" />
                <button
                  v-if="prizeImage"
                  type="button"
                  class="rq-preview-remove"
                  aria-label="Убрать выбранное фото"
                  @click="clearImage"
                >
                  <Icon name="x" :size="14" />
                </button>
              </div>
              <label class="rq-drop pa-photo-drop">
                <span class="rq-drop-icon"><Icon name="upload" :size="20" /></span>
                <span class="rq-drop-title">
                  <span class="rq-drop-link">{{ prizePreview ? 'Заменить фото' : 'Выберите фото' }}</span>
                  <template v-if="prizeImage"> — {{ prizeImage.name }}</template>
                </span>
                <span class="rq-drop-hint">JPEG, PNG или WebP</span>
                <input
                  ref="prizeImageInput"
                  type="file"
                  class="sr-only"
                  accept="image/jpeg,image/png,image/webp"
                  @change="pickImage"
                />
              </label>
            </div>
          </div>
          <label class="switch-field pa-wide">
            <span class="switch">
              <input v-model="prizeForm.is_active" type="checkbox" role="switch" />
              <span class="switch-track"></span>
              <span class="switch-thumb"></span>
            </span>
            <span class="switch-field-label">Показывать в каталоге</span>
          </label>
          <div class="pa-wide action-row">
            <button type="submit" class="btn btn-primary" :disabled="busy">Сохранить</button>
            <button v-if="prizeForm.id" type="button" class="btn btn-secondary" @click="resetPrize">Отмена</button>
          </div>
        </form>
      </section>
      <DataTable :columns="prizeColumns" :rows="prizes" row-key="id" empty-message="Призов пока нет">
        <template #cell-title="{ row }">
          <div class="pa-title">{{ row.title }}</div>
          <span v-if="!row.is_active" class="badge-inactive">Скрыт</span>
        </template>
        <template #cell-price="{ row }"><span class="pa-points">{{ row.price }}</span></template>
        <template #cell-stock="{ row }">{{ row.stock ?? '∞' }}</template>
        <template #cell-actions="{ row }">
          <div class="action-row">
            <button type="button" class="btn btn-secondary btn-sm" @click="editPrize(row)">Изменить</button>
            <button type="button" class="btn btn-secondary btn-sm" :aria-label="`Удалить ${row.title}`" @click="removePrize(row)">
              <Icon name="trash" :size="14" />
            </button>
          </div>
        </template>
      </DataTable>
    </div>

    <!-- Мероприятия -->
    <div v-else-if="activeTab === 'events'" class="pa-stack" style="margin-top: 16px">
      <p class="rq-hint">
        Баллы получают сопоставленные участники проведённых мероприятий. По умолчанию — {{ pointsText(defaultEventPoints) }};
        здесь можно задать свой тариф (0 — мероприятие баллов не даёт, пусто — по умолчанию). Мероприятие появляется
        в списке, когда его проводят.
      </p>
      <DataTable :columns="eventColumns" :rows="events" row-key="event_id" empty-message="Проведённых мероприятий пока нет">
        <template #cell-title="{ row }">
          <div class="pa-title">{{ row.title || `Мероприятие № ${row.event_id}` }}</div>
          <div class="pa-muted pa-small">{{ formatDate(row.held_on) }}</div>
        </template>
        <template #cell-points="{ row }">
          <form class="pa-points-form" @submit.prevent="saveEventPoints(row)">
            <input
              v-model="eventDrafts[row.event_id]"
              class="input"
              type="number"
              min="0"
              step="1"
              inputmode="numeric"
              :placeholder="String(defaultEventPoints)"
              :aria-label="`Баллов за «${row.title}»`"
            />
            <button type="submit" class="btn btn-secondary btn-sm">Сохранить</button>
          </form>
        </template>
      </DataTable>
    </div>

    <!-- Баллы по умолчанию -->
    <section v-else class="rq-card pa-stack" style="margin-top: 16px">
      <form class="pa-inline-form" @submit.prevent="persistSettings">
        <label v-for="item in settings" :key="item.key" class="field">
          <span class="field-label">{{ item.title }}</span>
          <input v-model="settingDrafts[item.key]" class="input" type="number" min="0" max="1000" step="1" inputmode="numeric" />
        </label>
        <div class="pa-wide action-row">
          <button type="submit" class="btn btn-primary" :disabled="busy">Сохранить</button>
        </div>
      </form>
      <p class="rq-hint">
        Новые баллы за мероприятия касаются всех мероприятий без своего тарифа в идущем семестре. Баллы за опросы
        задаются в самой рассылке — переключатель «Опрос за баллы» в разделе кнопок при её создании.
      </p>
    </section>
  </div>
</template>
