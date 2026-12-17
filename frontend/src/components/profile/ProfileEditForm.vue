<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  createProfile,
  updateProfile,
  updateMessengerBindings,
  updateProfileRoles,
  linkProfileSubdivision,
  unlinkProfileSubdivision,
  createProfileAccount,
  updateProfileAccount,
  deleteProfileAccount,
  deleteProfileAvatar,
  fetchProfile,
  uploadProfileAvatar,
  type ContactInput,
  type Profile,
  type ProfilePayload,
} from '@/api/profiles'
import { fetchAssignableRoles, type AssignableRole } from '@/api/adminUsers'
import { useStructureStore } from '@/stores/structure'
import { useCan } from '@/composables/useCan'
import { useToast } from '@/composables/useToast'
import { useConfirm } from '@/composables/useConfirm'
import PageHeader from '@/components/ui/PageHeader.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import ContactsEditor from '@/components/ui/ContactsEditor.vue'
import { HIDE_PERSONAL_FIELDS } from '@/config/privacy'
import AvatarEditor from '@/components/ui/AvatarEditor.vue'
import TabNav from '@/components/ui/TabNav.vue'
import ProfilePermissionsEditor from '@/components/profile/ProfilePermissionsEditor.vue'
import DatePicker from '@/components/ui/DatePicker.vue'
import { FUNDING_TYPE_OPTIONS } from '@/utils/fundingType'
import { useAuthStore } from '@/stores/auth'
import { roleLevel } from '@/utils/roleLabel'
import type { FundingType } from '@/api/profiles'

const props = withDefaults(defineProps<{ student?: boolean }>(), { student: false })
const auth = useAuthStore()
const basePath = computed(() => props.student ? '/structure/students' : '/structure/employees')
const today = new Date().toISOString().slice(0, 10)
const fundingOptions = [...FUNDING_TYPE_OPTIONS]
const groupOptions = computed<SelectOption<number | null>[]>(() => [
  { value: null, label: '— без группы —' },
  ...structure.studyGroups.map((g) => ({ value: g.id, label: g.title })),
])

const statusOptions: SelectOption<boolean>[] = [
  { value: true, label: 'Активен' },
  { value: false, label: 'Отключён' },
]

// Общий редактор пользователя: роли, подразделения, учётка и личные права.
// В режиме студента также показывает данные обучения.
const route = useRoute()
const router = useRouter()
const structure = useStructureStore()
const can = useCan()
const toast = useToast()
const { confirm } = useConfirm()

const profileId = computed(() => (route.params.id ? Number(route.params.id) : null))
const isEditing = computed(() => profileId.value !== null)

// Только назначаемые роли, а не весь справочник: руководителю кафедры доступны
// роли ниже его собственной, и предлагать остальные значило бы вести его в 403
// при сохранении. Тот же список, что и в редакторе студента.
const authRoles = ref<AssignableRole[]>([])
const current = ref<Profile | null>(null)
const hasStudyFields = computed(() => props.student || current.value?.study_group_id != null
  || current.value?.roles.some((role) => ['student', 'student_curator'].includes(role.code)))
const displayedRoles = computed(() => [
  ...authRoles.value,
  ...(current.value?.roles ?? []).filter((r) => !authRoles.value.some((a) => a.id === r.id)).map((r) => ({ ...r, description: 'Уже назначена' })),
].sort((a, b) => (b.display_order ?? roleLevel(b.code)) - (a.display_order ?? roleLevel(a.code))
  || a.name.localeCompare(b.name, 'ru')))
const loading = ref(true)
const saving = ref(false)
const error = ref('')

const subdivisions = computed(() => structure.subdivisions)
// У существующего профиля подразделения меняет `profiles.memberships.manage.*`; при
// создании их принимает сам POST под правом на создание профиля. Какие именно
// подразделения в зоне доступа — решает бэкенд, фронт лишь не предлагает заведомо
// недоступную операцию.
const canEditSubdivisions = computed(() => !isEditing.value || can.canManageMemberships())
const title = computed(() => `${isEditing.value ? 'Редактирование' : 'Создание'} ${props.student ? 'студента' : 'сотрудника'}`)
const editorFullName = computed(() =>
  [form.surname, form.first_name, form.patronymic].map((part) => part.trim()).filter(Boolean).join(' '),
)

const form = reactive({
  surname: '',
  first_name: '',
  patronymic: '',
  // Пустая строка = нет привязки к боту (null); иначе положительное целое.
  max_user_id: '',
  telegram_user_id: '',
  is_active: true,
  role_ids: [] as number[],
  subdivision_ids: [] as number[],
  contacts: [] as ContactInput[],
  personal_folder_url: '',
  birth_date: '',
  personal_number: '',
  funding_type: '' as FundingType | '',
  study_group_id: null as number | null,
})

// Ссылку на личную папку бэкенд отдаёт под тем же правом, что и данные учётки.
// Тому, кому она не видна, поле приходит пустым — такому редактору его не
// показываем и не отправляем, иначе сохранение стёрло бы чужую ссылку.
const canEditFolder = computed(() => !isEditing.value || (current.value?.account_visible ?? false))

// Доступ к сайту (учётная запись профиля).
const acc = reactive({ username: '', password: '', is_active: true })
const accSaving = ref(false)
const showCreateAccount = ref(false)
const passwordVisible = ref(false)
const hasAccount = computed(() => current.value?.has_account ?? false)
const canManageAccount = computed(() => can.canManageAccount())
const canManageMessengerBindings = computed(() => can.canManageMessengerBindings())
const activeTab = ref(props.student ? 'study' : 'organization')
// Личная папка остаётся последней вкладкой; при открытых контактах меняется
// только подпись, поскольку они редактируются вместе со ссылкой на папку.
const tabs = computed(() => [
  ...(hasStudyFields.value ? [{ key: 'study', label: 'Обучение' }] : []),
  { key: 'access', label: 'Доступ к сайту' },
  { key: 'organization', label: 'Роли и подразделения' },
  ...(auth.canEditRolePermissions && isEditing.value && current.value?.account_visible ? [{ key: 'permissions', label: 'Личные права' }] : []),
  ...(canManageMessengerBindings.value ? [{ key: 'messengers', label: 'Мессенджеры' }] : []),
  { key: 'contacts', label: HIDE_PERSONAL_FIELDS ? 'Личная папка' : 'Контактные данные' },
])

function haveSameIds(left: number[], right: number[]): boolean {
  if (left.length !== right.length) return false
  const rightIds = new Set(right)
  return left.every((id) => rightIds.has(id))
}

const MAX_SIGNED_BIGINT = 9_223_372_036_854_775_807n

function showSaveError(message: string) {
  error.value = message
  // Баннер расположен над длинной формой и на нижних вкладках может оказаться за
  // пределами экрана. Toast гарантирует, что причина отказа видна сразу.
  toast.error(message)
}

function parseMessengerId(raw: string, label: string): string | null | undefined {
  const value = raw.trim()
  if (!value) return null
  if (!/^\d+$/.test(value) || BigInt(value) === 0n || BigInt(value) > MAX_SIGNED_BIGINT) {
    showSaveError(`${label} должен быть положительным целым числом не больше ${MAX_SIGNED_BIGINT}`)
    return undefined
  }
  // Убираем ведущие нули и оставляем строку: преобразование int64 в Number
  // способно незаметно изменить последние цифры MAX ID.
  return BigInt(value).toString()
}

/**
 * Привести подразделения существующего профиля к отмеченным в форме.
 *
 * Именно отдельными link-операциями, а не полем в `PUT /profiles/{id}`: у memberships
 * своё право и свой эндпоинт, и тело обновления профиля их не принимает — раньше
 * массив просто молча терялся, и подразделения у уже созданного пользователя не менялись.
 * Возвращает последний ответ сервера (или null, если менять было нечего).
 */
async function syncSubdivisions(id: number, before: number[], after: number[]): Promise<Profile | null> {
  const had = new Set(before)
  const wanted = new Set(after)
  let latest: Profile | null = null
  for (const subdivisionId of after) {
    if (!had.has(subdivisionId)) latest = await linkProfileSubdivision(id, subdivisionId)
  }
  for (const subdivisionId of before) {
    if (!wanted.has(subdivisionId)) latest = await unlinkProfileSubdivision(id, subdivisionId)
  }
  return latest
}

function resetFrom(profile: Profile | null) {
  current.value = profile
  form.surname = profile?.surname ?? ''
  form.first_name = profile?.first_name ?? ''
  form.patronymic = profile?.patronymic ?? ''
  form.max_user_id = profile?.max_user_id != null ? String(profile.max_user_id) : ''
  form.telegram_user_id = profile?.telegram_user_id != null ? String(profile.telegram_user_id) : ''
  form.is_active = profile?.is_active ?? true
  form.role_ids = profile ? profile.roles.map((r) => r.id) : []
  form.subdivision_ids = profile ? [...profile.subdivision_ids] : []
  form.contacts = profile ? profile.contacts.map((c) => ({ type: c.type, value: c.value })) : []
  form.personal_folder_url = profile?.personal_folder_url ?? ''
  form.birth_date = profile?.birth_date ?? ''
  form.personal_number = profile?.personal_number ?? ''
  form.funding_type = profile?.funding_type ?? ''
  form.study_group_id = profile?.study_group_id ?? null
  if (!profile && props.student) form.role_ids = authRoles.value.filter((r) => r.code === 'student').map((r) => r.id)
  acc.username = profile?.username ?? ''
  acc.password = ''
  acc.is_active = profile?.account_active ?? true
  passwordVisible.value = false
  showCreateAccount.value = false
}

function randomIndex(max: number): number {
  const value = new Uint32Array(1)
  crypto.getRandomValues(value)
  return value[0] % max
}

function generatePassword() {
  const groups = [
    'ABCDEFGHJKLMNPQRSTUVWXYZ',
    'abcdefghijkmnopqrstuvwxyz',
    '23456789',
    '!@#$%&*',
  ]
  const all = groups.join('')
  const chars = groups.map((group) => group[randomIndex(group.length)])
  while (chars.length < 10) chars.push(all[randomIndex(all.length)])
  for (let i = chars.length - 1; i > 0; i -= 1) {
    const j = randomIndex(i + 1)
    ;[chars[i], chars[j]] = [chars[j], chars[i]]
  }
  acc.password = chars.join('')
  passwordVisible.value = true
}

async function onUploadAvatar(file: File) {
  if (profileId.value === null) return
  current.value = await uploadProfileAvatar(profileId.value, file)
}

async function onRemoveAvatar() {
  if (profileId.value === null) return
  current.value = await deleteProfileAvatar(profileId.value)
}

/**
 * Роли, доступные редактору для назначения.
 *
 * Раньше здесь запрашивался весь каталог `/users/roles`, а он закрыт правом
 * `access.roles.view.global` — у руководства кафедры его нет, и страница
 * редактирования пользователя падала на загрузке целиком. `/roles/assignable`
 * спрашивает только `access.roles.assign.*` и сам сужает список до ролей ниже
 * ранга редактора.
 *
 * Отказ не фатален: без права назначать роли остальные поля карточки (ФИО,
 * аватар, личная папка) редактируются по-прежнему — просто блок ролей пуст.
 */
async function ensureRoles() {
  if (authRoles.value.length) return
  try {
    authRoles.value = (await fetchAssignableRoles()).items
  } catch {
    authRoles.value = []
  }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    await Promise.all([ensureRoles(), structure.ensureSubdivisionsLoaded(), ...(props.student ? [structure.ensureStudyGroupsLoaded()] : [])])
    resetFrom(profileId.value !== null ? await fetchProfile(profileId.value) : null)
    if (hasStudyFields.value) await structure.ensureStudyGroupsLoaded()
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось загрузить данные пользователя'
  } finally {
    loading.value = false
  }
}

async function submit() {
  if (!form.surname.trim() && !form.first_name.trim()) {
    showSaveError('Укажите фамилию и имя')
    return
  }
  // Пустое поле → null (снять привязку к этому боту); иначе положительное целое.
  // Привязки независимы: у человека может быть MAX, Telegram, оба или ничего.
  const maxUserId = canManageMessengerBindings.value
    ? parseMessengerId(form.max_user_id, 'MAX ID')
    : undefined
  if (canManageMessengerBindings.value && maxUserId === undefined) return
  const telegramUserId = canManageMessengerBindings.value
    ? parseMessengerId(form.telegram_user_id, 'Telegram ID')
    : undefined
  if (canManageMessengerBindings.value && telegramUserId === undefined) return
  // Тот же контракт, что и на бэкенде: пусто или абсолютный http(s)-адрес. Проверяем
  // здесь, чтобы вместо 422-й ошибки валидации человек увидел понятную подсказку.
  const folderUrl = form.personal_folder_url.trim()
  if (folderUrl && !/^https?:\/\//i.test(folderUrl)) {
    showSaveError('Ссылка на личную папку должна начинаться с http:// или https://')
    return
  }
  if (props.student && !isEditing.value && form.study_group_id === null) {
    showSaveError('Выберите учебную группу')
    return
  }
  saving.value = true
  error.value = ''
  const payload: ProfilePayload = {
    ...(hasStudyFields.value ? {
      funding_type: form.funding_type, study_group_id: form.study_group_id,
      ...(!HIDE_PERSONAL_FIELDS ? { birth_date: form.birth_date || null, personal_number: form.personal_number.trim() } : {}),
    } : {}),
    surname: form.surname.trim(),
    first_name: form.first_name.trim(),
    patronymic: form.patronymic.trim(),
    // Роли и подразделения принимает только POST (создание). У существующего профиля
    // у каждой из этих связей своё право и свой эндпоинт, и тело PUT их не примет.
    ...(isEditing.value
      ? { is_active: form.is_active }
      : { role_ids: [...form.role_ids], subdivision_ids: [...form.subdivision_ids] }),
    // Скрытые контакты форма не отправляет: она их не видела, и пустой список
    // стёр бы их в БД (`set_contacts` заменяет набор целиком).
    ...(HIDE_PERSONAL_FIELDS
      ? {}
      : {
          contacts: form.contacts
            .map((c) => ({ type: c.type, value: c.value.trim() }))
            .filter((c) => c.value),
        }),
    ...(canEditFolder.value ? { personal_folder_url: folderUrl } : {}),
  }
  try {
    let saved: Profile
    if (current.value) {
      saved = await updateProfile(current.value.id, payload)
      // String() сохраняет совместимость при поэтапном развёртывании: старый backend
      // ещё мог вернуть безопасные ID JSON-числом, новый всегда возвращает строку.
      const currentMaxUserId = current.value.max_user_id == null ? null : String(current.value.max_user_id)
      const currentTelegramUserId =
        current.value.telegram_user_id == null ? null : String(current.value.telegram_user_id)
      if (
        canManageMessengerBindings.value &&
        (maxUserId !== currentMaxUserId || telegramUserId !== currentTelegramUserId)
      ) {
        saved = await updateMessengerBindings(current.value.id, {
          max_user_id: maxUserId,
          telegram_user_id: telegramUserId,
        })
      }
      const previousRoleIds = current.value.roles.map((role) => role.id)
      if (!haveSameIds(form.role_ids, previousRoleIds)) {
        saved = await updateProfileRoles(current.value.id, [...form.role_ids])
      }
      const previousSubdivisionIds = [...current.value.subdivision_ids]
      if (!haveSameIds(form.subdivision_ids, previousSubdivisionIds)) {
        saved = (await syncSubdivisions(saved.id, previousSubdivisionIds, [...form.subdivision_ids])) ?? saved
      }
    } else {
      saved = await createProfile(payload)
      if (canManageMessengerBindings.value && (maxUserId !== null || telegramUserId !== null)) {
        saved = await updateMessengerBindings(saved.id, {
          max_user_id: maxUserId,
          telegram_user_id: telegramUserId,
        })
      }
    }
    toast.success(current.value ? 'Профиль обновлён' : 'Профиль создан')
    router.push(`${basePath.value}/${saved.id}`)
  } catch (e) {
    showSaveError(e instanceof Error ? e.message : 'Не удалось сохранить пользователя')
  } finally {
    saving.value = false
  }
}

async function saveAccount(mode: 'create' | 'update') {
  if (!current.value) return
  if (!acc.username.trim()) {
    toast.error('Укажите логин')
    return
  }
  if (mode === 'create' && acc.password.length < 8) {
    toast.error('Пароль не короче 8 символов')
    return
  }
  if (mode === 'update' && acc.password && acc.password.length < 8) {
    toast.error('Пароль не короче 8 символов')
    return
  }
  accSaving.value = true
  try {
    const updated =
      mode === 'create'
        ? await createProfileAccount(current.value.id, {
            username: acc.username.trim(),
            password: acc.password,
          })
        : await updateProfileAccount(current.value.id, {
            username: acc.username.trim(),
            ...(acc.password ? { password: acc.password } : {}),
            is_active: acc.is_active,
          })
    current.value = updated
    acc.password = ''
    passwordVisible.value = false
    showCreateAccount.value = false
    toast.success(mode === 'create' ? 'Логин создан' : 'Доступ обновлён')
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось сохранить доступ')
  } finally {
    accSaving.value = false
  }
}

async function removeAccount() {
  if (!current.value) return
  const ok = await confirm({
    title: 'Удалить логин',
    message: `Снять доступ к сайту у «${current.value.full_name}»? Профиль сохранится.`,
    danger: true,
    confirmLabel: 'Удалить логин',
  })
  if (!ok) return
  accSaving.value = true
  try {
    const updated = await deleteProfileAccount(current.value.id)
    current.value = updated
    acc.username = ''
    acc.password = ''
    passwordVisible.value = false
    toast.success('Логин удалён')
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось удалить логин')
  } finally {
    accSaving.value = false
  }
}

function cancel() {
  if (profileId.value !== null) router.push(`${basePath.value}/${profileId.value}`)
  else router.push(basePath.value)
}

watch(profileId, load)
onMounted(load)
</script>

<template>
  <div class="page stack">
    <PageHeader :title="title" description="Данные пользователя, роли, подразделения и личные права." />

    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <Skeleton v-if="loading" variant="table" :rows="6" />

    <template v-else>
      <section class="panel stack employee-main-panel">
        <div class="employee-identity" :class="{ 'employee-identity-create': !isEditing }">
          <AvatarEditor
            v-if="isEditing && current"
            variant="avatar"
            :has-avatar="!!current.avatar_url"
            :avatar-url="current.avatar_url"
            :full-name="editorFullName"
            :upload="onUploadAvatar"
            :remove="onRemoveAvatar"
          />
          <div v-else class="avatar-create-placeholder" aria-label="Аватар можно добавить после создания профиля">
            <Icon name="image" :size="30" />
            <span>Фото можно добавить после создания</span>
          </div>

          <div class="identity-fields">
            <label class="field">
              <span class="field-label">Фамилия</span>
              <input class="input" v-model="form.surname" autocomplete="off" />
            </label>
            <label class="field">
              <span class="field-label">Имя</span>
              <input class="input" v-model="form.first_name" autocomplete="off" />
            </label>
            <label class="field">
              <span class="field-label">Отчество</span>
              <input class="input" v-model="form.patronymic" autocomplete="off" />
            </label>
          </div>

          <label v-if="isEditing" class="field profile-status-field">
            <span class="field-label">Статус профиля</span>
            <SelectMenu v-model="form.is_active" :options="statusOptions" aria-label="Статус профиля" />
          </label>
        </div>
      </section>

      <TabNav v-model="activeTab" :tabs="tabs" />

      <ProfilePermissionsEditor
        v-if="current && auth.canEditRolePermissions && current.account_visible"
        v-show="activeTab === 'permissions'"
        :profile-id="current.id"
      />
      <section v-if="activeTab === 'study' && hasStudyFields" class="panel stack edit-tab-panel">
        <h3 class="edit-tab-title">Обучение</h3>
        <div class="field-grid">
          <label class="field"><span class="field-label">Учебная группа</span><SelectMenu v-model="form.study_group_id" :options="groupOptions" aria-label="Учебная группа" /></label>
          <label class="field"><span class="field-label">Вид затрат</span><SelectMenu v-model="form.funding_type" :options="fundingOptions" aria-label="Вид затрат" /></label>
          <template v-if="!HIDE_PERSONAL_FIELDS">
            <label class="field"><span class="field-label">Дата рождения</span><DatePicker v-model="form.birth_date" :max="today" aria-label="Дата рождения" /></label>
            <label class="field"><span class="field-label">Личный номер</span><input class="input" v-model="form.personal_number" /></label>
          </template>
        </div>
      </section>
      <section v-else-if="activeTab === 'contacts'" class="panel stack edit-tab-panel">
        <template v-if="!HIDE_PERSONAL_FIELDS">
          <h3 class="edit-tab-title">Контактные данные</h3>
          <ContactsEditor v-model="form.contacts" />
        </template>
        <!-- При скрытых контактах вкладка называется «Личная папка», и заголовок
             внутри неё дублировал бы её же подпись. -->
        <h3 v-if="!HIDE_PERSONAL_FIELDS" class="edit-tab-title">Личная папка</h3>
        <label v-if="canEditFolder" class="field folder-field">
          <span class="field-label">Ссылка на личную папку</span>
          <input
            class="input"
            v-model="form.personal_folder_url"
            type="url"
            inputmode="url"
            autocomplete="off"
            placeholder="https://cloud.mirea.ru/index.php/s/…"
          />
          <span class="table-note">Папка пользователя во внешнем облаке. Видна ему самому и тем, кто управляет его доступом.</span>
        </label>
        <p v-else class="table-note">У вас нет прав на просмотр и изменение ссылки на личную папку этого пользователя.</p>
      </section>

      <section v-else-if="activeTab === 'organization'" class="panel edit-tab-panel organization-panel">
        <div class="organization-column">
          <h3 class="edit-tab-title">Роли</h3>
          <div v-if="displayedRoles.length" class="check-column">
            <label v-for="role in displayedRoles" :key="role.id" class="check-row">
              <input type="checkbox" :value="role.id" v-model="form.role_ids" :disabled="!authRoles.some((r) => r.id === role.id) || !can.canAssignRoles()" />
              <span :title="role.description">{{ role.name }}</span>
            </label>
          </div>
          <p v-else class="table-note">Нет ролей, доступных вам для назначения.</p>
        </div>
        <div class="organization-column">
          <h3 class="edit-tab-title">Подразделения</h3>
          <div v-if="subdivisions.length" class="check-column">
            <label v-for="sub in subdivisions" :key="sub.id" class="check-row">
              <input
                type="checkbox"
                :value="sub.id"
                v-model="form.subdivision_ids"
                :disabled="!canEditSubdivisions"
              />
              <span>{{ sub.name }}</span>
            </label>
          </div>
          <p v-else class="table-note">Подразделения не найдены.</p>
          <p v-if="subdivisions.length && !canEditSubdivisions" class="table-note">
            У вас нет прав на изменение подразделений этого пользователя.
          </p>
        </div>
      </section>

      <!-- Доступ к сайту управляется отдельно: кнопки этой вкладки не сохраняют остальные поля. -->
      <section v-else-if="activeTab === 'access'" class="panel stack edit-tab-panel">
        <h3 class="edit-tab-title">Доступ к сайту</h3>

        <p v-if="!isEditing" class="table-note">Доступ можно настроить после создания профиля.</p>
        <p v-else-if="!canManageAccount" class="table-note">У вас нет прав на управление доступом этого пользователя.</p>

        <template v-else-if="hasAccount">
          <div class="field-grid">
            <label class="field">
              <span class="field-label">Логин</span>
              <input class="input" v-model="acc.username" autocomplete="off" />
            </label>
            <label class="field">
              <span class="field-label">Новый пароль</span>
              <span class="password-control">
                <input
                  class="input"
                  v-model="acc.password"
                  :type="passwordVisible ? 'text' : 'password'"
                  autocomplete="new-password"
                  placeholder="Оставьте пустым, чтобы не менять"
                />
                <button class="btn btn-secondary btn-sm" type="button" @click="generatePassword">Сгенерировать</button>
                <button
                  v-if="acc.password"
                  class="btn btn-ghost btn-sm"
                  type="button"
                  @click="passwordVisible = !passwordVisible"
                >{{ passwordVisible ? 'Скрыть' : 'Показать' }}</button>
              </span>
            </label>
            <label class="field">
              <span class="field-label">Статус доступа</span>
              <SelectMenu v-model="acc.is_active" :options="statusOptions" aria-label="Статус доступа" />
            </label>
          </div>
          <div class="button-row">
            <button class="btn btn-secondary" type="button" :disabled="accSaving" @click="saveAccount('update')">
              Обновить доступ
            </button>
            <button class="btn btn-danger" type="button" :disabled="accSaving" @click="removeAccount">
              Удалить логин
            </button>
          </div>
        </template>

        <template v-else>
          <button
            v-if="!showCreateAccount"
            class="btn btn-secondary"
            type="button"
            @click="showCreateAccount = true"
          >
            <Icon name="user-shield" :size="16" /><span>Создать логин</span>
          </button>
          <template v-else>
            <div class="field-grid">
              <label class="field">
                <span class="field-label">Логин</span>
                <input class="input" v-model="acc.username" autocomplete="off" />
              </label>
              <label class="field">
                <span class="field-label">Пароль</span>
                <span class="password-control">
                  <input
                    class="input"
                    v-model="acc.password"
                    :type="passwordVisible ? 'text' : 'password'"
                    autocomplete="new-password"
                  />
                  <button class="btn btn-secondary btn-sm" type="button" @click="generatePassword">Сгенерировать</button>
                  <button
                    v-if="acc.password"
                    class="btn btn-ghost btn-sm"
                    type="button"
                    @click="passwordVisible = !passwordVisible"
                  >{{ passwordVisible ? 'Скрыть' : 'Показать' }}</button>
                </span>
              </label>
            </div>
            <p class="table-note">Новый логин создаётся активным.</p>
            <div class="button-row">
              <button class="btn btn-primary" type="button" :disabled="accSaving" @click="saveAccount('create')">
                Создать логин
              </button>
              <button class="btn btn-secondary" type="button" @click="showCreateAccount = false">Отмена</button>
            </div>
          </template>
        </template>
      </section>

      <section v-else-if="activeTab === 'messengers' && canManageMessengerBindings" class="panel stack edit-tab-panel">
        <h3 class="edit-tab-title">Мессенджеры</h3>
        <div class="field-grid technical-fields">
          <label class="field">
            <span class="field-label">MAX ID</span>
            <input
              class="input"
              v-model="form.max_user_id"
              type="text"
              pattern="[0-9]+"
              inputmode="numeric"
              autocomplete="off"
              placeholder="Без бота"
            />
          </label>
          <label class="field">
            <span class="field-label">Telegram ID</span>
            <input
              class="input"
              v-model="form.telegram_user_id"
              type="text"
              pattern="[0-9]+"
              inputmode="numeric"
              autocomplete="off"
              placeholder="Без бота"
            />
          </label>
        </div>
      </section>

      <div v-if="activeTab !== 'permissions'" class="footer">
        <button class="btn btn-secondary" type="button" @click="cancel">Отмена</button>
        <button class="btn btn-primary" type="button" :disabled="saving" @click="submit">
          {{ saving ? 'Сохранение…' : isEditing ? 'Сохранить' : 'Создать' }}
        </button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.employee-main-panel {
  gap: 0;
}
.employee-identity {
  display: grid;
  grid-template-columns: 184px minmax(280px, 520px) minmax(190px, 1fr);
  align-items: stretch;
  gap: 24px;
}
.employee-identity-create {
  grid-template-columns: 184px minmax(280px, 520px);
}
.employee-identity :deep(.avatar-editor-avatar) {
  width: 100%;
  height: 100%;
  align-items: stretch;
  justify-content: space-between;
}
.employee-identity :deep(.avatar-editor-pick) {
  width: 100%;
  height: auto;
  aspect-ratio: 1;
}
.employee-identity :deep(.avatar-editor-remove) {
  justify-content: center;
}
.identity-fields,
.check-column {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.avatar-create-placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: 100%;
  height: 100%;
  min-height: 216px;
  padding: 14px;
  border: 1px dashed var(--border);
  border-radius: 50%;
  color: var(--muted);
  text-align: center;
  font-size: 0.72rem;
}
.profile-status-field {
  width: min(100%, 230px);
  justify-self: end;
  align-self: start;
}
.technical-fields {
  max-width: 760px;
}
.folder-field {
  max-width: 760px;
}
.edit-tab-panel {
  min-height: 190px;
}
.edit-tab-title {
  margin: 0;
  font-size: 1rem;
  color: var(--heading);
}
.organization-panel {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 28px;
}
.organization-column {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
.check-column {
  max-width: 680px;
}
.check-row {
  display: grid;
  grid-template-columns: auto 1fr;
  align-items: center;
  gap: 10px;
  padding: 6px 8px;
  border-radius: var(--radius-sm);
}
.check-row:hover {
  background: var(--accent-ghost);
}
.check-row input[type='checkbox'] {
  width: 18px;
  height: 18px;
  accent-color: var(--accent);
}
.password-control {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.password-control .input {
  flex: 1 1 220px;
}
@media (max-width: 980px) {
  .employee-identity {
    grid-template-columns: 184px minmax(0, 1fr);
  }
  .profile-status-field {
    grid-column: 2;
    width: 100%;
    justify-self: stretch;
  }
}
@media (max-width: 720px) {
  .employee-identity {
    grid-template-columns: 1fr;
  }
  .profile-status-field {
    grid-column: 1;
  }
  .employee-identity :deep(.avatar-editor-avatar),
  .avatar-create-placeholder {
    width: 184px;
    justify-self: center;
  }
  .organization-panel {
    grid-template-columns: 1fr;
  }
}
</style>
