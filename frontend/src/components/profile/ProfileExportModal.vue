<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import {
  exportProfiles,
  type ProfileExportKind,
  type ProfileExportPayload,
} from '@/api/profiles'
import { triggerBase64Download } from '@/utils/downloads'
import { useCan } from '@/composables/useCan'
import { useConfirm } from '@/composables/useConfirm'
import Icon from '@/components/Icon.vue'
import RowActions, { type RowAction } from '@/components/ui/RowActions.vue'

type ProfileExportFilters = NonNullable<ProfileExportPayload['filters']>

interface ExportField {
  key: string
  label: string
}

// Что выгружать — ровно одно из двух. `filters` повторяет условия отбора
// таблицы, и сервер сам собирает по ним все подходящие строки: со времён
// серверной пагинации у экрана на руках только текущая страница, и списка id
// всех отфильтрованных людей у него больше нет. `profileIds` остаётся для
// точечной выборки, где строки выбраны руками.
const props = defineProps<{
  open: boolean
  kind: ProfileExportKind
  profileIds?: number[]
  filters?: ProfileExportFilters
  count: number
}>()

// `count` приходит из `total` таблицы: сколько строк реально уедет в файл.
const hasSelection = computed(
  () => Boolean(props.filters) || (props.profileIds?.length ?? 0) > 0,
)

const emit = defineEmits<{ close: [] }>()
const can = useCan()
const { confirm } = useConfirm()

// MAX ID и Telegram ID — по ним пишут человеку от лица бота, поэтому выгружает
// их только администратор. Раньше поля предлагались всем и по умолчанию были
// отмечены: остальные уносили из файла две колонки «Недоступно». Бэкенд теперь
// отклоняет их прямо, здесь же они просто не предлагаются.
const MESSENGER_ID_FIELDS = new Set(['max_id', 'tg_id'])

// Логин обязателен, когда выгружаются пароли: файл, где пароль есть, а логина
// нет, бесполезен. Бэкенд добавляет колонку сам, здесь галочка ещё и
// блокируется — иначе она выглядела бы снятой при заведомо выгруженном поле.
const LOGIN_FIELD = 'login'

const employeeFields: ExportField[] = [
  { key: 'id', label: 'ID' },
  { key: 'surname', label: 'Фамилия' },
  { key: 'first_name', label: 'Имя' },
  { key: 'patronymic', label: 'Отчество' },
  { key: 'full_name', label: 'ФИО одной строкой' },
  { key: 'roles', label: 'Роли' },
  { key: 'subdivisions', label: 'Подразделения' },
  { key: 'status', label: 'Статус' },
  { key: 'login', label: 'Логин' },
  { key: 'access_status', label: 'Статус доступа' },
  { key: 'max_id', label: 'MAX ID' },
  { key: 'tg_id', label: 'Telegram ID' },
  { key: 'personal_folder_url', label: 'Личная папка' },
  { key: 'curated_groups', label: 'Курируемые группы' },
]

const studentFields: ExportField[] = [
  { key: 'id', label: 'ID' },
  { key: 'surname', label: 'Фамилия' },
  { key: 'first_name', label: 'Имя' },
  { key: 'patronymic', label: 'Отчество' },
  { key: 'full_name', label: 'ФИО одной строкой' },
  { key: 'personal_number', label: 'Личный номер' },
  { key: 'birth_date', label: 'Дата рождения' },
  { key: 'study_group', label: 'Учебная группа' },
  { key: 'direction', label: 'Направление' },
  { key: 'subdivision', label: 'Подразделение' },
  { key: 'course', label: 'Курс' },
  { key: 'education_level', label: 'Уровень образования' },
  { key: 'funding_type', label: 'Вид затрат' },
  { key: 'status', label: 'Статус' },
  { key: 'login', label: 'Логин' },
  { key: 'access_status', label: 'Статус доступа' },
  { key: 'max_id', label: 'MAX ID' },
  { key: 'tg_id', label: 'Telegram ID' },
]

const fields = computed(() => {
  const all = props.kind === 'employees' ? employeeFields : studentFields
  return can.canExportMessengerIds() ? all : all.filter((f) => !MESSENGER_ID_FIELDS.has(f.key))
})
const title = computed(() => (props.kind === 'employees' ? 'Экспорт сотрудников' : 'Экспорт студентов'))
const selected = ref(new Set<string>())
const exporting = ref(false)
const error = ref('')
const modalPanel = ref<HTMLElement | null>(null)

// Сброс паролей спрятан за меню «⋯»: это не ещё одна колонка выгрузки, а
// массовая смена доступа, и попадать в неё случайным кликом она не должна.
// Режим открывает чекбокс, чекбокс — подтверждение, и только оно запускает сброс.
const resetMode = ref(false)
const resetPasswords = ref(false)

// Пункт меню доступен только администратору и только в справочнике сотрудников —
// ровно то, что разрешает бэкенд. У остальных меню не рендерится вовсе.
const canReset = computed(
  () => props.kind === 'employees' && can.canResetProfilePasswords(),
)

// `RowAction` не умеет показывать состояние «включено», поэтому его несёт подпись.
const menuActions = computed<RowAction[]>(() => [
  {
    label: resetMode.value ? 'Выключить режим сброса паролей' : 'Режим сброса паролей',
    danger: true,
    disabled: exporting.value,
    onSelect: () => {
      resetMode.value = !resetMode.value
      if (!resetMode.value) resetPasswords.value = false
    },
  },
])

watch(
  () => [props.open, props.kind] as const,
  async ([open]) => {
    if (!open) return
    selected.value = new Set(fields.value.map((field) => field.key))
    // Режим сброса не переживает закрытие окна: включённым он должен быть
    // ровно один раз и осознанно.
    resetMode.value = false
    resetPasswords.value = false
    error.value = ''
    await nextTick()
    modalPanel.value?.focus()
  },
  { immediate: true },
)

// Логин при сбросе паролей выгружается всегда — снять его нельзя.
function isLocked(key: string): boolean {
  return resetPasswords.value && key === LOGIN_FIELD
}

function toggleField(key: string, checked: boolean) {
  if (isLocked(key)) return
  const next = new Set(selected.value)
  if (checked) next.add(key)
  else next.delete(key)
  selected.value = next
}

function selectAll() {
  selected.value = new Set(fields.value.map((field) => field.key))
}

function clearAll() {
  selected.value = resetPasswords.value ? new Set([LOGIN_FIELD]) : new Set()
}

// Включение сброса доотмечает логин; выключение оставляет его как есть —
// снимать чужую галочку задним числом было бы неожиданно.
watch(resetPasswords, (on) => {
  if (!on) return
  const next = new Set(selected.value)
  next.add(LOGIN_FIELD)
  selected.value = next
})

function close() {
  if (!exporting.value) emit('close')
}

// Сброс необратим: старых паролей не остаётся нигде, новые — только в файле.
// Поэтому последний шаг всегда отдельное подтверждение с числом людей.
async function confirmReset(): Promise<boolean> {
  return confirm({
    title: 'Сброс паролей',
    message:
      `Пароли ${props.count} выбранных сотрудников будут сброшены и заменены новыми. ` +
      'Тем, у кого нет доступа к сайту, будет создана учётная запись. Текущие сессии ' +
      'этих людей завершатся, а старые пароли перестанут работать. Новые пароли ' +
      'останутся только в скачанном файле — восстановить их потом нельзя.',
    confirmLabel: 'Сбросить и выгрузить',
    danger: true,
  })
}

async function submit() {
  if (exporting.value || selected.value.size === 0 || !hasSelection.value) return
  const withReset = resetPasswords.value
  if (withReset && !(await confirmReset())) return
  exporting.value = true
  error.value = ''
  try {
    const orderedFields = fields.value.filter((field) => selected.value.has(field.key)).map((field) => field.key)
    const payload = await exportProfiles({
      kind: props.kind,
      fields: orderedFields,
      ...(props.filters ? { filters: props.filters } : { profile_ids: props.profileIds }),
      ...(withReset ? { reset_passwords: true } : {}),
    })
    triggerBase64Download(payload)
    emit('close')
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось сформировать файл'
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="modal-overlay" @click.self="close" @keydown.esc="close">
      <section
        ref="modalPanel"
        class="modal-panel modal-panel-lg profile-export"
        role="dialog"
        aria-modal="true"
        :aria-label="title"
        tabindex="-1"
      >
        <header class="modal-head profile-export__head">
          <div>
            <h3 class="modal-title profile-export__title">{{ title }}</h3>
            <p class="table-note">В файл попадут {{ count }} строк текущей фильтрации.</p>
          </div>
          <RowActions v-if="canReset" :actions="menuActions" icon="more-vertical" />
          <button
            v-else
            class="icon-btn"
            type="button"
            aria-label="Закрыть"
            :disabled="exporting"
            @click="close"
          >
            <Icon name="x" :size="18" />
          </button>
        </header>

        <div class="profile-export__toolbar">
          <span class="field-label">Поля XLSX</span>
          <span class="profile-export__selection">Выбрано: {{ selected.size }} из {{ fields.length }}</span>
          <button class="btn btn-ghost btn-sm" type="button" @click="selectAll">Выбрать все</button>
          <button class="btn btn-ghost btn-sm" type="button" @click="clearAll">Снять выбор</button>
        </div>

        <div class="profile-export__fields">
          <label
            v-for="field in fields"
            :key="field.key"
            class="profile-export__field"
            :class="{ 'profile-export__field--locked': isLocked(field.key) }"
          >
            <input
              type="checkbox"
              :checked="selected.has(field.key)"
              :disabled="isLocked(field.key)"
              @change="toggleField(field.key, ($event.target as HTMLInputElement).checked)"
            />
            <span>{{ field.label }}</span>
            <span v-if="isLocked(field.key)" class="profile-export__locked-note">обязательно</span>
          </label>
        </div>

        <div v-if="resetMode" class="profile-export__reset">
          <label class="profile-export__reset-row">
            <input type="checkbox" v-model="resetPasswords" />
            <span class="profile-export__reset-title">Сбросить и выгрузить пароли</span>
          </label>
          <p class="profile-export__reset-hint">
            У {{ count }} выбранных сотрудников пароли будут сброшены, а тем, у кого нет доступа
            к сайту, будет создан логин. В файл добавится колонка «Пароль», текущие сессии этих
            людей завершатся.
          </p>
        </div>

        <p v-if="error" class="profile-export__error" role="alert">{{ error }}</p>

        <div class="action-row profile-export__actions">
          <button class="btn btn-ghost" type="button" :disabled="exporting" @click="close">Отмена</button>
          <button
            class="btn"
            :class="resetPasswords ? 'btn-danger' : 'btn-primary'"
            type="button"
            :disabled="exporting || selected.size === 0 || !hasSelection"
            @click="submit"
          >
            <Icon name="download" :size="16" />
            {{ exporting ? 'Формируем…' : resetPasswords ? 'Сбросить и выгрузить' : 'Экспортировать XLSX' }}
          </button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.profile-export__toolbar,
.profile-export__actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
.profile-export__title {
  margin-bottom: 4px;
}
.profile-export__toolbar {
  margin-top: 22px;
  flex-wrap: wrap;
}
.profile-export__selection {
  margin-right: auto;
  color: var(--muted);
  font-size: 0.86rem;
}
.profile-export__fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin-top: 14px;
}
.profile-export__field {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 42px;
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-muted);
  cursor: pointer;
}
.profile-export__field input {
  width: 17px;
  height: 17px;
  accent-color: var(--accent);
}
.profile-export__field--locked {
  opacity: 0.72;
  cursor: default;
}
.profile-export__locked-note {
  margin-left: auto;
  color: var(--muted);
  font-size: 0.74rem;
}
/* Блок сброса намеренно выглядит опасным: он единственный в этом окне меняет
   данные, а не читает их. */
.profile-export__reset {
  margin-top: 14px;
  padding: 12px 14px;
  border: 1px solid var(--danger);
  border-radius: var(--radius-md);
  background: var(--danger-soft);
}
.profile-export__reset-row {
  display: flex;
  align-items: center;
  gap: 10px;
  cursor: pointer;
}
.profile-export__reset-row input {
  width: 17px;
  height: 17px;
  --accent: var(--danger);
}
.profile-export__reset-title {
  font-weight: 600;
  color: var(--heading);
}
.profile-export__reset-hint {
  margin: 8px 0 0 27px;
  color: var(--muted);
  font-size: 0.84rem;
}
.profile-export__note {
  margin-top: 14px;
}
.profile-export__error {
  margin: 12px 0 0;
  color: var(--danger);
}
.profile-export__actions {
  justify-content: flex-end;
  margin-top: 20px;
}
@media (max-width: 620px) {
  .profile-export__fields {
    grid-template-columns: 1fr;
  }
}
</style>
