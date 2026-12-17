<script setup lang="ts">
import { computed, ref } from 'vue'
import { importPlan, type PlanImportResult, type PlanImportRow } from '@/api/events'
import { HttpError } from '@/api/errors'
import { useToast } from '@/composables/useToast'
import PageHeader from '@/components/ui/PageHeader.vue'
import SelectMenu from '@/components/ui/SelectMenu.vue'
import Icon from '@/components/Icon.vue'
import { academicYearOptions, currentAcademicYear, formatSize, shortPersonName } from './eventFormat'
import './events.css'

// Импорт двухходовой: сначала показываем, что получится, и только потом пишем.
// Разрушительную операцию над сотней строк нельзя делать вслепую: неверно
// угаданная колонка испортит весь план, а заметят это через месяц.
const toast = useToast()

const year = ref(currentAcademicYear())
const file = ref<File | null>(null)
const fileError = ref('')
const result = ref<PlanImportResult | null>(null)
const busy = ref<'' | 'check' | 'apply'>('')
const showOnlyIssues = ref(true)
const dragging = ref(false)
const input = ref<HTMLInputElement | null>(null)

// Колонки, которые импорт узнаёт по названию. Показываем их до загрузки, чтобы
// человек сверил свой файл, а не узнавал о несовпадении из отчёта.
const COLUMNS = [
  { title: 'Кафедра-организатор', required: true },
  { title: 'Название мероприятия', required: true },
  { title: 'Направленность', required: false },
  { title: 'Уровень', required: false },
  { title: 'Месяц проведения', required: false },
  { title: 'Целевая численность', required: false },
  { title: 'Индустриальный партнёр', required: false },
  { title: 'Место проведения', required: false },
  { title: 'ФИО ответственного', required: false },
]

const checked = computed(() => result.value !== null && result.value.dry_run)
const applied = computed(() => result.value !== null && !result.value.dry_run)
const step = computed(() => (applied.value ? 3 : checked.value ? 2 : 1))

const visibleRows = computed<PlanImportRow[]>(() => {
  const rows = result.value?.rows ?? []
  return showOnlyIssues.value ? rows.filter((row) => row.issues.length > 0) : rows
})

function setFile(next: File | null) {
  fileError.value = ''
  // Новый файл обнуляет прежний разбор: показывать рядом отчёт по другому
  // файлу — верный способ применить не то.
  result.value = null
  if (next && !next.name.toLowerCase().endsWith('.xlsx')) {
    file.value = null
    fileError.value = 'Нужен файл Excel в формате .xlsx'
    return
  }
  file.value = next
}

function pick() {
  input.value?.click()
}

function onChange(payload: Event) {
  const target = payload.target as HTMLInputElement
  setFile(target.files?.[0] ?? null)
  // Сбрасываем, чтобы повторный выбор того же файла снова вызвал change.
  target.value = ''
}

function onDrop(payload: DragEvent) {
  dragging.value = false
  const dropped = payload.dataTransfer?.files?.[0]
  if (dropped) setFile(dropped)
}

function clearFile() {
  setFile(null)
}

async function run(dryRun: boolean) {
  if (!file.value) {
    fileError.value = 'Выберите файл плана'
    return
  }
  busy.value = dryRun ? 'check' : 'apply'
  try {
    result.value = await importPlan(file.value, dryRun, year.value)
    if (dryRun) {
      showOnlyIssues.value = result.value.issues_total > 0
      toast.info(`Разобрано строк: ${result.value.rows_total}. Ничего не записано`)
    } else {
      toast.success(`План записан: ${result.value.created} новых, ${result.value.updated} обновлено`)
    }
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось разобрать файл')
  } finally {
    busy.value = ''
  }
}

function startOver() {
  setFile(null)
}

const outcomeLabel = computed<Record<string, string>>(() => ({
  created: applied.value ? 'добавлено' : 'новое',
  updated: applied.value ? 'обновлено' : 'обновится',
  skipped: 'пропущено',
}))

function outcomeClass(row: PlanImportRow): string {
  if (row.outcome === 'skipped') return 'badge-fail'
  if (row.issues.length) return 'badge-scheduled'
  return 'badge-pass'
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="План мероприятий"
      description="Загрузка плана на учебный год из Excel. Сначала файл проверяется, и только потом записывается."
    />

    <ol class="steps" aria-label="Порядок импорта">
      <li :class="{ active: step === 1, done: step > 1 }">
        <span class="step-num"><Icon v-if="step > 1" name="check" :size="14" /><template v-else>1</template></span>
        Файл
      </li>
      <li :class="{ active: step === 2, done: step > 2 }">
        <span class="step-num"><Icon v-if="step > 2" name="check" :size="14" /><template v-else>2</template></span>
        Проверка
      </li>
      <li :class="{ active: step === 3, done: step === 3 }">
        <span class="step-num"><Icon v-if="step === 3" name="check" :size="14" /><template v-else>3</template></span>
        Запись
      </li>
    </ol>

    <div class="ev-stack">
      <section class="ev-card">
        <div class="upload-grid">
          <label class="ev-field year-field">
            <span class="ev-field-label">Учебный год</span>
            <SelectMenu v-model="year" :options="academicYearOptions()" aria-label="Учебный год" />
            <span class="field-note">Для строк, где месяц не разобран в дату</span>
          </label>

          <div class="ev-field file-field">
            <span class="ev-field-label">Файл плана</span>
            <input ref="input" class="file-input" type="file" accept=".xlsx" @change="onChange" />

            <button
              v-if="!file"
              type="button"
              class="drop"
              :class="{ 'drop-over': dragging, 'drop-error': fileError }"
              @click="pick"
              @dragenter.prevent="dragging = true"
              @dragover.prevent="dragging = true"
              @dragleave.prevent="dragging = false"
              @drop.prevent="onDrop"
            >
              <span class="drop-icon"><Icon name="upload" :size="22" /></span>
              <span class="drop-title">Перетащите файл сюда или <u>выберите на компьютере</u></span>
              <span class="drop-hint">Excel (.xlsx), первый лист книги</span>
            </button>

            <div
              v-else
              class="file-card"
              :class="{ 'drop-over': dragging }"
              @dragenter.prevent="dragging = true"
              @dragover.prevent="dragging = true"
              @dragleave.prevent="dragging = false"
              @drop.prevent="onDrop"
            >
              <span class="file-icon"><Icon name="file" :size="20" /></span>
              <span class="file-info">
                <span class="file-name" :title="file.name">{{ file.name }}</span>
                <span class="file-size">{{ formatSize(file.size) }}</span>
              </span>
              <span class="file-actions">
                <button type="button" class="btn btn-ghost btn-sm" :disabled="!!busy" @click="pick">Заменить</button>
                <button
                  type="button"
                  class="icon-button"
                  aria-label="Убрать файл"
                  :disabled="!!busy"
                  @click="clearFile"
                >
                  <Icon name="x" :size="16" />
                </button>
              </span>
            </div>

            <p v-if="fileError" class="file-error" role="alert">{{ fileError }}</p>
          </div>
        </div>

        <details class="columns">
          <summary>Какие колонки нужны в файле</summary>
          <p class="ev-hint">
            Колонки ищутся по названиям, поэтому порядок столбцов и шапка не на первой строке не мешают.
            Обязательны только кафедра и название.
          </p>
          <ul class="chips">
            <li v-for="column in COLUMNS" :key="column.title" :class="{ required: column.required }">
              {{ column.title }}<span v-if="column.required" aria-label="обязательная"> *</span>
            </li>
          </ul>
        </details>

        <div class="actions">
          <button
            v-if="!applied"
            type="button"
            class="btn"
            :class="checked ? 'btn-secondary' : 'btn-primary'"
            :disabled="!!busy || !file"
            @click="run(true)"
          >
            <Icon name="search" :size="16" />
            {{ busy === 'check' ? 'Проверяем…' : checked ? 'Проверить ещё раз' : 'Проверить файл' }}
          </button>
          <button
            v-if="!applied"
            type="button"
            class="btn btn-primary"
            :disabled="!!busy || !checked"
            :title="!checked ? 'Сначала проверьте файл' : ''"
            @click="run(false)"
          >
            <Icon name="check" :size="16" />
            {{ busy === 'apply' ? 'Записываем…' : 'Записать в план' }}
          </button>
          <template v-else>
            <RouterLink class="btn btn-primary" :to="{ name: 'events', query: { year: result?.academic_year || year } }">
              Открыть мероприятия
            </RouterLink>
            <button type="button" class="btn btn-secondary" @click="startOver">Загрузить другой файл</button>
          </template>
          <span v-if="!applied" class="actions-note">
            {{ checked ? 'Проверка ничего не записала — посмотрите отчёт ниже.' : 'Проверка ничего не записывает.' }}
          </span>
        </div>
      </section>

      <section v-if="result" class="ev-card">
        <header class="ev-card-head">
          <h2 class="ev-card-title">
            {{ applied ? 'Результат записи' : 'Результат проверки' }}
            <span class="ev-muted file-ref">{{ result.file_name }}</span>
          </h2>
          <label v-if="result.issues_total" class="toggle">
            <input v-model="showOnlyIssues" type="checkbox" />
            <span>Только строки с вопросами</span>
          </label>
        </header>

        <div class="stats">
          <div class="stat">
            <span class="stat-value">{{ result.rows_total }}</span>
            <span class="stat-label">строк в файле</span>
          </div>
          <div class="stat stat-success">
            <span class="stat-value">{{ result.created }}</span>
            <span class="stat-label">{{ applied ? 'добавлено' : 'будет добавлено' }}</span>
          </div>
          <div class="stat stat-accent">
            <span class="stat-value">{{ result.updated }}</span>
            <span class="stat-label">{{ applied ? 'обновлено' : 'обновится' }}</span>
          </div>
          <div class="stat" :class="{ 'stat-danger': result.skipped }">
            <span class="stat-value">{{ result.skipped }}</span>
            <span class="stat-label">пропущено</span>
          </div>
          <div class="stat" :class="{ 'stat-warning': result.issues_total }">
            <span class="stat-value">{{ result.issues_total }}</span>
            <span class="stat-label">с вопросами</span>
          </div>
        </div>

        <div v-if="applied" class="ev-notice ev-notice-success">
          <Icon name="check" :size="18" />
          <span>
            План записан. Повторный импорт того же файла обновит строки, но не сотрёт даты проведения,
            документы и приёмку — работу кафедр он не трогает.
          </span>
        </div>
        <div v-else-if="result.issues_total" class="ev-notice ev-notice-warning">
          <span>
            Строки с вопросами тоже запишутся — то, что не разобралось, сохранится текстом. Если вопрос
            важный, поправьте файл и проверьте его ещё раз.
          </span>
        </div>

        <div v-if="result.directory_warning" class="ev-notice ev-notice-warning">
          <span>{{ result.directory_warning }}</span>
        </div>

        <p v-if="!visibleRows.length" class="all-clear">
          <Icon name="check" :size="18" />
          Вопросов нет: все строки разобраны без замечаний.
        </p>

        <div v-else class="ev-table-wrap">
          <table class="ev-table rows">
            <thead>
              <tr>
                <th>Стр.</th>
                <th>Мероприятие</th>
                <th>Кафедра</th>
                <th>Срок</th>
                <th>Ответственный</th>
                <th>Итог</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in visibleRows" :key="row.row_number">
                <td class="ev-num">{{ row.row_number }}</td>
                <td class="title-cell">
                  <div class="row-title">{{ row.title || '—' }}</div>
                  <ul v-if="row.issues.length" class="issues">
                    <li v-for="issue in row.issues" :key="issue">{{ issue }}</li>
                  </ul>
                </td>
                <td>
                  {{ row.subdivision_name || '—' }}
                  <div v-if="row.subdivision_name && row.subdivision_id === null" class="unmatched">не сопоставлена</div>
                </td>
                <td>
                  {{ row.period_text || '—' }}
                  <div v-if="row.period_text && !row.planned_from" class="unmatched">даты не разобраны</div>
                </td>
                <td class="nowrap" :title="row.responsible_name">{{ shortPersonName(row.responsible_name) || '—' }}</td>
                <td><span :class="outcomeClass(row)">{{ outcomeLabel[row.outcome] }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.steps {
  display: flex;
  align-items: center;
  gap: 8px;
  list-style: none;
  padding: 0;
  margin: 16px 0 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--muted);
  flex-wrap: wrap;
}

.steps li {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.steps li + li::before {
  content: '';
  width: 28px;
  height: 1px;
  background: var(--border-strong);
  margin-right: 0;
}

.step-num {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  border: 1.5px solid var(--border-strong);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.steps li.active {
  color: var(--heading);
}

.steps li.active .step-num {
  border-color: var(--accent);
  background: var(--accent);
  color: var(--on-accent);
}

.steps li.done {
  color: var(--text);
}

.steps li.done .step-num {
  border-color: var(--success);
  background: var(--success-soft);
  color: var(--success);
}

.upload-grid {
  display: grid;
  grid-template-columns: minmax(180px, 220px) minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}

.field-note {
  font-size: 12px;
  color: var(--muted);
  line-height: 1.4;
}

.file-input {
  display: none;
}

.drop {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  width: 100%;
  min-height: 132px;
  padding: 18px;
  border: 1.5px dashed var(--border-strong);
  border-radius: var(--radius-lg);
  background: var(--surface-muted);
  color: var(--muted);
  font: inherit;
  text-align: center;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease, color 0.15s ease;
}

.drop:hover,
.drop:focus-visible,
.drop-over {
  border-color: var(--accent);
  background: var(--accent-ghost);
  color: var(--text);
}

.drop:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring-field);
}

.drop-error {
  border-color: var(--danger);
}

.drop-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 44px;
  height: 44px;
  border-radius: 50%;
  background: var(--icon-tile-bg);
  color: var(--icon-tile-text);
  margin-bottom: 4px;
}

.drop-title {
  font-weight: 600;
  font-size: 14px;
  color: var(--heading);
}

.drop-title u {
  color: var(--link-color);
  text-decoration: none;
}

.drop-hint {
  font-size: 12.5px;
}

.file-card {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 64px;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--surface);
  transition: border-color 0.15s ease, background 0.15s ease;
}

.file-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  flex: none;
  border-radius: var(--radius-md);
  background: var(--success-soft);
  color: var(--success);
}

.file-info {
  display: grid;
  gap: 2px;
  min-width: 0;
  flex: 1;
}

.file-name {
  font-weight: 600;
  color: var(--heading);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-size {
  font-size: 12.5px;
  color: var(--muted);
}

.file-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex: none;
}

.icon-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border: none;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--muted);
  cursor: pointer;
}

.icon-button:hover:not(:disabled) {
  background: var(--danger-soft);
  color: var(--danger);
}

.file-error {
  margin: 2px 0 0;
  font-size: 12.5px;
  color: var(--danger);
}

.columns {
  margin-top: 16px;
  font-size: 13.5px;
}

.columns summary {
  cursor: pointer;
  width: fit-content;
  color: var(--link-color);
  font-weight: 600;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  list-style: none;
  padding: 0;
  margin: 10px 0 0;
}

.chips li {
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface-muted);
  font-size: 12.5px;
  color: var(--text);
}

.chips li.required {
  border-color: var(--accent-ring);
  background: var(--accent-soft);
  color: var(--accent-text);
  font-weight: 600;
}

.actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
}

.actions .btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.actions-note {
  font-size: 12.5px;
  color: var(--muted);
}

.file-ref {
  font-size: 13px;
  font-weight: 500;
  overflow-wrap: anywhere;
}

.toggle {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  color: var(--text);
  cursor: pointer;
}

.stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(130px, 100%), 1fr));
  gap: 10px;
  margin-bottom: 14px;
}

.stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 14px;
  border-radius: var(--radius-md);
  background: var(--surface-muted);
  border-left: 3px solid var(--border-strong);
}

.stat-value {
  font-size: 22px;
  font-weight: 700;
  color: var(--heading);
  line-height: 1.15;
  font-variant-numeric: tabular-nums;
}

.stat-label {
  font-size: 12px;
  color: var(--muted);
}

.stat-success {
  border-left-color: var(--success);
}

.stat-accent {
  border-left-color: var(--accent);
}

.stat-warning {
  border-left-color: var(--warning);
}

.stat-warning .stat-value {
  color: var(--warning);
}

.stat-danger {
  border-left-color: var(--danger);
}

.ev-card > .ev-notice {
  margin-bottom: 12px;
}

.all-clear {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 6px 0 0;
  color: var(--success);
  font-weight: 600;
  font-size: 14px;
}

.rows {
  margin-top: 4px;
  min-width: 640px;
}

.title-cell {
  min-width: 220px;
}

.row-title {
  font-weight: 600;
  color: var(--heading);
}

.issues {
  margin: 5px 0 0;
  padding-left: 16px;
  color: var(--warning);
  font-size: 12.5px;
}

.unmatched {
  font-size: 12px;
  color: var(--warning);
  margin-top: 2px;
}

@media (max-width: 720px) {
  .upload-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
