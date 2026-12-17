<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { fetchProfile, type Profile } from '@/api/profiles'
import { errorStatus } from '@/api/errors'
import { type StudyGroup } from '@/api/studyGroups'
import { roleLabel } from '@/utils/roleLabel'
import { permissionLabel } from '@/utils/permissionLabel'
import { lastLoginLabel } from '@/utils/accountActivity'
import { useCan } from '@/composables/useCan'
import { useStructureStore } from '@/stores/structure'
import ProfileHeader from '@/components/ui/ProfileHeader.vue'
import StatusPage from '@/components/ui/StatusPage.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import ContactList from '@/components/ui/ContactList.vue'
import WorkFolders from '@/components/profile/WorkFolders.vue'
import { HIDE_PERSONAL_FIELDS } from '@/config/privacy'
import { TELEGRAM_DIALOGS_ENABLED } from '@/config/channels'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import RowActions, { type RowAction } from '@/components/ui/RowActions.vue'
import RegistrationInviteModal from '@/components/profile/RegistrationInviteModal.vue'
import { useMaxProfileLink } from '@/composables/useMaxProfileLink'
import { groupByCourseSection } from '@/utils/course'

import EmployeeInitiative from '@/views/proactive/EmployeeInitiative.vue'
import EventActivityPanel from '@/components/profile/EventActivityPanel.vue'

const route = useRoute()
const router = useRouter()
const can = useCan()
const structure = useStructureStore()
const maxProfileLink = useMaxProfileLink()

const profile = ref<Profile | null>(null)
const loading = ref(true)
const notFound = ref(false)
const forbidden = ref(false)
const error = ref('')

type Tab = 'initiative' | 'overview' | 'roles' | 'groups' | 'curated' | 'curator-work' | 'broadcasts' | 'access'
const tabKeys: readonly Tab[] = ['overview', 'initiative', 'roles', 'groups', 'curated', 'curator-work', 'broadcasts', 'access']
function routeTab(): Tab {
  const value = route.query.tab
  return typeof value === 'string' && tabKeys.includes(value as Tab) ? value as Tab : 'overview'
}
const tab = ref<Tab>(routeTab())
watch(() => route.query.tab, () => { tab.value = routeTab() })
watch(tab, value => {
  const queryTab = value === 'overview' ? undefined : value
  if (route.query.tab !== queryTab) void router.replace({ query: { ...route.query, tab: queryTab } })
})

const id = computed(() => Number(route.params.id))

// Курируемые группы сотрудника: учебные группы, где id профиля числится среди
// кураторов. Совпадает с логикой «Мои группы» — id куратора это id профиля.
const curatedGroups = computed(() => {
  const pid = profile.value?.id
  if (pid == null) return []
  return structure.studyGroups.filter((g) => g.curators.some((c) => c.id === pid))
})

// Курируемые группы показываем таблицей: группа и её направление подготовки.
const curatedColumns: Column<StudyGroup>[] = [
  // Каждая секция курса — отдельная таблица, поэтому браузер иначе вычисляет
  // ширину этой колонки по содержимому секции и сдвигает колонку направления.
  { key: 'title', label: 'Группа', width: '30%', mobile: 'primary' },
  { key: 'direction_name', label: 'Направление подготовки', format: (g) => g.direction_name || '—', mobile: 'block' },
  { key: 'profile_name', label: 'Профиль', format: (g) => g.profile_name || '—', mobile: 'block' },
]

// Разбивка курируемых групп по уровню образования и курсу (секции с заголовками
// вида «Бакалавриат: 1 курс»). Группы без курса — в секции в конце.
const curatedByCourse = computed(() => groupByCourseSection(curatedGroups.value))

const tabs = computed(() => {
  const list: Array<{ key: Tab; label: string }> = [
    { key: 'overview', label: 'Обзор' },
    { key: 'initiative', label: 'Инициативность' },
    { key: 'curator-work', label: 'Кураторская работа' },
    { key: 'roles', label: 'Подразделения и роли' },
  ]
  if (profile.value?.study_group || profile.value?.current_study_groups?.length) list.push({ key: 'groups', label: 'Учебные группы' })
  if (curatedGroups.value.length) list.push({ key: 'curated', label: 'Курируемые группы' })
  // Вкладка адресована тем, кто разбирает чужие рассылки, а не всем, кто умеет
  // их создавать: `canViewBroadcasts` истинно и при `broadcasts.create.curated`,
  // и куратор видел здесь вкладку, которой ему нечего показать. Порог —
  // `broadcasts.view.unit|global`, то есть зам. заведующего и выше.
  if (can.canViewAllBroadcasts()) list.push({ key: 'broadcasts', label: 'Рассылки' })
  // Вкладка «Доступ» только когда служебные поля действительно пришли: у заведующего
  // есть право управлять людьми, но профиль вышестоящего он видит без данных учётки.
  if (can.canSeeAccountDetails() && profile.value?.account_visible) {
    list.push({ key: 'access', label: 'Доступ' })
  }
  return list
})

const subtitle = computed(
  () => roleLabel(profile.value?.highest_role, profile.value?.roles) || profile.value?.roles[0]?.name || 'Сотрудник',
)
const metaLines = computed(() => {
  const p = profile.value
  if (!p) return []
  const lines: string[] = []
  const subs = p.subdivisions.map((s) => s.name).join(', ')
  if (subs) lines.push(subs)
  if (p.max_user_id) lines.push(`MAX ID: ${p.max_user_id}`)
  if (p.telegram_user_id) lines.push(`Telegram ID: ${p.telegram_user_id}`)
  return lines
})

// Разрешения показываем человекочитаемыми описаниями, а не техническими кодами.
const permissionDescriptions = computed(() => (profile.value?.permissions ?? []).map(permissionLabel))

// --- регистрация в боте ---------------------------------------------------------------
const inviteOpen = ref(false)
const boundTelegram = computed(() => profile.value?.has_telegram_binding === true)
const boundMax = computed(() => profile.value?.has_max_binding === true)
const canInvite = computed(
  () => can.canIssueRegistrationInvite() && profile.value?.account_visible === true,
)
const botStatusLabel = computed(() => {
  const bound = [boundTelegram.value ? 'Telegram' : null, boundMax.value ? 'MAX' : null].filter(Boolean)
  return bound.length ? `Привязан: ${bound.join(', ')}` : 'Не зарегистрирован'
})

// Действия над профилем собраны в меню «⋯»: их больше одного, а шапку профиля они
// перегружают. Пункты фильтруются по правам — меню без пунктов не показываем.
const profileActions = computed<RowAction[]>(() => {
  const actions: RowAction[] = []
  // Объектное решение сильнее общего права: заведующий кафедрой правит своих
  // людей, но не вышестоящих, и меню «Редактировать» у таких карточек нет.
  if (can.canEditEmployee() && profile.value?.can_edit !== false) {
    actions.push({
      label: 'Редактировать',
      onSelect: () => router.push(`/structure/employees/${id.value}/edit`),
    })
  }
  if (can.canWriteDialogs() && boundMax.value) {
    actions.push({
      label: 'Написать в MAX',
      onSelect: () => router.push(`/dialogs?channel=max&profile_id=${id.value}`),
    })
  }
  if (can.canWriteDialogs() && boundTelegram.value && TELEGRAM_DIALOGS_ENABLED) {
    actions.push({
      label: 'Написать в Telegram',
      onSelect: () => router.push(`/dialogs?channel=telegram&profile_id=${id.value}`),
    })
  }
  // Область у ссылки своя и шире переписки: её берёт куратор-преподаватель, у
  // которого раздела «Диалоги» нет. Считает её бэкенд -- куратору доступны
  // только его студенты, а курируемые группы фронтенду не приходят.
  if (profile.value?.max_profile_available === true) {
    actions.push({
      label: 'Профиль в MAX',
      onSelect: () => void maxProfileLink.deliver(id.value),
      disabled: maxProfileLink.sendingProfileId.value !== null,
    })
  }
  if (canInvite.value) {
    actions.push({
      label: 'Ссылка для регистрации',
      onSelect: () => (inviteOpen.value = true),
    })
  }
  return actions
})

async function load() {
  loading.value = true
  notFound.value = false
  forbidden.value = false
  error.value = ''
  try {
    // Учебные группы нужны для вычисления курируемых сотрудником групп. Ошибку
    // их загрузки глушим — она не должна ломать отображение основного профиля.
    const groupsLoad = structure.ensureStudyGroupsLoaded().catch(() => {})
    profile.value = await fetchProfile(id.value)
    if (profile.value.id !== id.value) {
      await router.replace({ path: '/structure/employees/' + profile.value.id, query: route.query })
      return
    }
    await groupsLoad
  } catch (e) {
    // Статус берём из самой ошибки, а не разбираем её текст: сообщения бэкенда
    // русскоязычные и меняются, а 403/404 здесь означают разные экраны.
    const status = errorStatus(e)
    if (status === 404) notFound.value = true
    else if (status === 403) forbidden.value = true
    else error.value = e instanceof Error ? e.message : 'Не удалось загрузить профиль'
  } finally {
    loading.value = false
  }
}

// При переходе на другой профиль сбрасываем активную вкладку на «Обзор»: вкладка
// не должна «запоминаться» между разными пользователями (та же компонента
// переиспользуется роутером при смене :id).
watch(id, () => {
  tab.value = routeTab()
  load()
})
onMounted(load)
</script>

<template>
  <div class="page profile-page">
    <Skeleton v-if="loading" variant="profile" />

    <StatusPage
      v-else-if="notFound"
      :code="404"
      title="Не найдено"
      description="Такого профиля не существует или он был удалён."
      action="back"
    />
    <StatusPage
      v-else-if="forbidden"
      :code="403"
      title="Доступ запрещён"
      description="Этот сотрудник не входит в ваши подразделения, поэтому его профиль недоступен."
      action="back"
    />
    <div v-else-if="error" class="empty-state">
      <p>{{ error }}</p>
      <button class="btn btn-secondary" type="button" @click="load">Повторить</button>
    </div>

    <template v-else-if="profile">
      <ProfileHeader
        :full-name="profile.full_name"
        :subtitle="subtitle"
        :meta="metaLines"
        :avatar-url="profile.avatar_url"
      >
        <template #actions>
          <RowActions v-if="profileActions.length" :actions="profileActions" icon="more-vertical" />
        </template>
        <template #tabs>
          <button
            v-for="t in tabs"
            :key="t.key"
            class="profile-tab"
            :class="{ 'profile-tab-active': tab === t.key }"
            type="button"
            @click="tab = t.key"
          >
            {{ t.label }}
          </button>
        </template>
      </ProfileHeader>

      <section v-if="tab === 'overview'" class="panel profile-section">
        <dl class="detail-grid">
          <div><dt>ФИО</dt><dd>{{ profile.full_name }}</dd></div>
          <div><dt>Должность / роль</dt><dd>{{ subtitle }}</dd></div>
          <div><dt>Подразделение</dt><dd>{{ profile.subdivisions.map((s) => s.name).join(', ') || '—' }}</dd></div>
          <div><dt>Статус</dt><dd>{{ profile.is_active ? 'Активен' : 'Отключён' }}</dd></div>
        </dl>
        <template v-if="!HIDE_PERSONAL_FIELDS">
          <h3 class="profile-section-title">Контактные данные</h3>
          <ContactList :contacts="profile.contacts" />
        </template>
        <!-- Ссылка приходит непустой только тем, кому её видно (маска учётки на
             бэкенде), поэтому отдельной проверки прав здесь не нужно. -->
        <WorkFolders :profile-id="profile.id" :account-visible="profile.account_visible" :curator-folder-url="profile.personal_folder_url" />
      </section>

      <section v-else-if="tab === 'initiative'" class="profile-section"><EmployeeInitiative :profile-id="id" /></section>
      <EventActivityPanel v-else-if="tab === 'curator-work'" scope="curator" :subject-id="id" />

    <section v-else-if="tab === 'roles'" class="panel profile-section">
        <template v-if="profile.staff_appointments?.length">
          <h3 class="profile-section-title">Должности по штатному расписанию</h3>
          <ul class="perm-desc-list">
            <li v-for="(appointment, index) in profile.staff_appointments" :key="index">
              {{ appointment.position }} · {{ appointment.subdivision_name }}
            </li>
          </ul>
        </template>
        <h3 class="profile-section-title">Подразделения</h3>
        <div v-if="profile.subdivisions.length" class="chip-list">
          <span v-for="s in profile.subdivisions" :key="s.id" class="chip">{{ s.name }}</span>
        </div>
        <p v-else class="table-note">Подразделения не назначены.</p>
        <h3 class="profile-section-title">Роли</h3>
        <div v-if="profile.roles.length" class="chip-list">
          <span v-for="r in profile.roles" :key="r.id" class="chip">{{ r.name }}</span>
        </div>
        <!-- Пустой список без флага видимости — два разных случая, и раньше оба
             читались как «ролей нет». -->
        <p v-else-if="!profile.roles_visible" class="table-note">Роли недоступны для просмотра.</p>
        <p v-else class="table-note">Роли не назначены.</p>
      </section>

      <section v-else-if="tab === 'groups'" class="panel profile-section">
        <template v-if="profile.current_study_groups?.length || profile.study_group">
          <p v-for="currentGroup in (profile.current_study_groups?.length ? profile.current_study_groups : [profile.study_group!])" :key="currentGroup.id">
            Учебная группа: <RouterLink :to="`/structure/groups/${currentGroup.id}`" class="table-link">{{ currentGroup.title }}</RouterLink>
          </p>
        </template>
        <p v-else class="table-note">Связей с учебными группами нет.</p>
      </section>

      <div v-else-if="tab === 'curated'">
        <section v-for="section in curatedByCourse" :key="section.key" class="course-section">
          <h3 class="course-section-title">{{ section.label }}</h3>
          <DataTable :columns="curatedColumns" :rows="section.rows">
            <template #cell-title="{ row }">
              <RouterLink :to="`/structure/groups/${row.id}`" class="table-link">
                <strong>{{ row.title }}</strong>
              </RouterLink>
            </template>
          </DataTable>
        </section>
      </div>

      <section v-else-if="tab === 'broadcasts'" class="panel profile-section">
        <p class="table-note">Рассылки, связанные с сотрудником, доступны в разделе «Коммуникации».</p>
        <RouterLink to="/communications/broadcasts" class="btn btn-ghost btn-sm">Открыть рассылки</RouterLink>
      </section>

      <section v-else-if="tab === 'access'" class="panel profile-section">
        <!-- Служебные данные учётной записи — только для менеджеров людей; поля
             фильтруются бэкендом, здесь только отображение того, что пришло. -->
        <dl class="detail-grid">
          <div><dt>Учётная запись</dt><dd>{{ profile.has_account ? (profile.username || 'есть') : 'нет' }}</dd></div>
          <div v-if="profile.has_account">
            <dt>Статус доступа</dt>
            <dd>{{ profile.account_active ? 'Активен' : 'Отключён' }}</dd>
          </div>
          <div v-if="profile.has_account">
            <dt>Последний вход</dt>
            <dd>{{ lastLoginLabel(profile.last_login_at) }}</dd>
          </div>
          <div><dt>Регистрация в боте</dt><dd>{{ botStatusLabel }}</dd></div>
        </dl>
        <template v-if="canInvite">
          <h3 class="profile-section-title">Ссылка для регистрации</h3>
          <p class="table-note">
            Одноразовая ссылка на бота: сотрудник перейдёт по ней и будет зарегистрирован
            сразу, без ввода ФИО.
          </p>
          <button class="btn btn-secondary" type="button" @click="inviteOpen = true">
            Создать ссылку
          </button>
        </template>
        <h3 class="profile-section-title">Разрешения</h3>
        <ul v-if="permissionDescriptions.length" class="perm-desc-list">
          <li v-for="(desc, i) in permissionDescriptions" :key="i">{{ desc }}</li>
        </ul>
        <p v-else class="table-note">Разрешений нет.</p>
      </section>

      <RegistrationInviteModal
        :open="inviteOpen"
        :profile-id="profile.id"
        :profile-name="profile.full_name"
        :bound-telegram="boundTelegram"
        :bound-max="boundMax"
        @close="inviteOpen = false"
      />
    </template>
  </div>
</template>

<style scoped>
.perm-desc-list {
  margin: 0;
  padding-left: 18px;
  display: grid;
  gap: 4px;
  color: var(--text);
}
.perm-desc-list li {
  color: var(--text);
}
/* Вкладка «Курируемые группы» оформлена как вкладка учебных групп направления:
   секции без объединяющего контейнера, каждая со своим заголовком и таблицей. */
.course-section + .course-section {
  margin-top: 22px;
}
.course-section-title {
  margin: 0 0 10px;
  font-size: 0.95rem;
  font-weight: 600;
  color: var(--text-muted);
}
</style>
