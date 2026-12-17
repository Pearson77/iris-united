<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  fetchProfile,
  fetchProfileSurvey,
  updateBirthdayGreetings,
  type Profile,
  type ProfileSurvey,
} from '@/api/profiles'
import { errorStatus } from '@/api/errors'
import { useStructureStore } from '@/stores/structure'
import { useCan } from '@/composables/useCan'
import { formatDate } from '@/utils/datetime'
import { fundingTypeLabel } from '@/utils/fundingType'
import { lastLoginLabel } from '@/utils/accountActivity'
import ProfileHeader from '@/components/ui/ProfileHeader.vue'
import RowActions, { type RowAction } from '@/components/ui/RowActions.vue'
import StatusPage from '@/components/ui/StatusPage.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import ContactList from '@/components/ui/ContactList.vue'
import RegistrationInviteModal from '@/components/profile/RegistrationInviteModal.vue'
import { HIDE_PERSONAL_FIELDS } from '@/config/privacy'
import { TELEGRAM_DIALOGS_ENABLED } from '@/config/channels'
import { useMaxProfileLink } from '@/composables/useMaxProfileLink'

import StudentPointsView from '@/views/proactive/StudentPointsView.vue'
import AcademicStudentPanel from '@/components/academic/AcademicStudentPanel.vue'

const route = useRoute()
const router = useRouter()
const structure = useStructureStore()
const can = useCan()
const maxProfileLink = useMaxProfileLink()

const profile = ref<Profile | null>(null)
const loading = ref(true)
const notFound = ref(false)
const forbidden = ref(false)
const error = ref('')
const birthdaySaving = ref(false)
const birthdayError = ref('')

async function saveBirthdayPreference(event: Event) {
  const input = event.target as HTMLInputElement
  const current = profile.value
  const enabled = input.checked
  // Keep the stored value until the server confirms the change.
  input.checked = current?.birthday_greetings_enabled === true
  if (!current?.can_edit_birthday_greetings || birthdaySaving.value) return
  birthdaySaving.value = true
  birthdayError.value = ''
  try {
    const saved = await updateBirthdayGreetings(current.id, enabled)
    if (profile.value?.id === current.id) {
      profile.value.birthday_greetings_enabled = saved.birthday_greetings_enabled
      input.checked = saved.birthday_greetings_enabled
    }
  } catch (e) {
    if (profile.value?.id === current.id) {
      birthdayError.value = e instanceof Error ? e.message : 'Не удалось сохранить настройку поздравления'
    }
  } finally {
    birthdaySaving.value = false
  }
}

type Tab = 'initiative' | 'overview' | 'study' | 'curators' | 'survey' | 'access'
const tabKeys: readonly Tab[] = ['overview', 'study', 'initiative', 'curators', 'survey', 'access']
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

// Опрос поступивших: бот задаёт вопросы сразу после регистрации студента. Грузится
// по открытию вкладки, а не вместе с карточкой -- смотрят его редко.
const survey = ref<ProfileSurvey | null>(null)
const surveyLoading = ref(false)
const surveyError = ref('')

async function loadSurvey() {
  if (survey.value || surveyLoading.value) return
  surveyLoading.value = true
  surveyError.value = ''
  try {
    survey.value = await fetchProfileSurvey(id.value)
  } catch (e) {
    surveyError.value = e instanceof Error ? e.message : 'Не удалось загрузить ответы'
  } finally {
    surveyLoading.value = false
  }
}

const id = computed(() => Number(route.params.id))
watch([tab, profile], ([value, currentProfile]) => {
  if (value === 'survey' && currentProfile) void loadSurvey()
})

const currentGroups = computed(() => profile.value?.current_study_groups?.length
  ? profile.value.current_study_groups : profile.value?.study_group ? [profile.value.study_group] : [])

const group = computed(() =>
  profile.value?.study_group_id
    ? structure.studyGroups.find((g) => g.id === profile.value!.study_group_id) ?? null
    : null,
)
const direction = computed(() =>
  group.value ? structure.directions.find((d) => d.id === group.value!.direction_id) ?? null : null,
)
const subdivisionName = computed(() => group.value?.subdivision_name || '—')

const tabs = computed(() => {
  const list: Array<{ key: Tab; label: string }> = [
    { key: 'overview', label: 'Обзор' },
    { key: 'study', label: 'Обучение' },
    { key: 'initiative', label: 'Инициативность' },
    { key: 'curators', label: 'Кураторы' },
    { key: 'survey', label: 'Опрос' },
  ]
  // Доступ — тем, кто вправе управлять этой учётной записью (как в карточке
  // сотрудника). Прежде вкладка пряталась у студента без учётки и привязок — то
  // есть ровно у того, кому нужна ссылка регистрации, а её выдают именно здесь.
  if (can.canSeeAccountDetails() && profile.value?.account_visible) {
    list.push({ key: 'access', label: 'Доступ' })
  }
  return list
})

// --- регистрация в боте ---------------------------------------------------------------
// Ссылка нужна тому, кто ещё не привязал ни один мессенджер: у привязанного
// регистрация уже позади.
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

const metaLines = computed(() => {
  const lines: string[] = []
  if (currentGroups.value.length) lines.push(currentGroups.value.map(g => g.title).join(", "))
  if (direction.value) lines.push(direction.value.name)
  return lines
})

// Действия над профилем в меню «⋯» — как в профиле сотрудника.
const profileActions = computed<RowAction[]>(() => {
  const actions: RowAction[] = []
  // Объектное решение сильнее общего права: заведующий кафедрой правит своих
  // людей, но не вышестоящих, и меню «Редактировать» у таких карточек нет.
  if (can.canEditStudent() && profile.value?.can_edit !== false) {
    actions.push({
      label: 'Редактировать',
      onSelect: () => router.push(`/structure/students/${id.value}/edit`),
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
  birthdayError.value = ''
  profile.value = null
  try {
    // Читатели отчётов сохраняют доступ к истории инициативности через её API.
    // Прав на справочник, контакты и учётную запись это не добавляет.
    if (!can.canViewStudents()) {
      forbidden.value = true
      return
    }
    const [p] = await Promise.all([
      fetchProfile(id.value),
      structure.ensureStudyGroupsLoaded(),
      structure.ensureDirectionsLoaded(),
    ])
    if (p.id !== id.value) {
      await router.replace({ path: '/structure/students/' + p.id, query: route.query })
      return
    }
    profile.value = p
  } catch (e) {
    // Статус берём из самой ошибки, а не из её текста: сообщения бэкенда русские.
    const status = errorStatus(e)
    if (status === 404) notFound.value = true
    else if (status === 403) forbidden.value = true
    else error.value = e instanceof Error ? e.message : 'Не удалось загрузить профиль'
  } finally {
    loading.value = false
  }
}

// При переходе на другой профиль сбрасываем активную вкладку на «Обзор»: вкладка
// не должна «запоминаться» между разными профилями (та же компонента
// переиспользуется роутером при смене :id).
watch(id, () => {
  tab.value = routeTab()
  survey.value = null
  surveyError.value = ''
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
    <StudentPointsView
      v-else-if="forbidden && tab === 'initiative' && can.canViewProactiveReports()"
    />
    <StatusPage
      v-else-if="forbidden"
      :code="403"
      title="Доступ запрещён"
      description="Этот студент не входит в ваши подразделения, поэтому его профиль недоступен."
      action="back"
    />
    <div v-else-if="error" class="empty-state">
      <p>{{ error }}</p>
      <button class="btn btn-secondary" type="button" @click="load">Повторить</button>
    </div>

    <template v-else-if="profile">
      <ProfileHeader
        :full-name="profile.full_name"
        subtitle="Студент"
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
          <!-- The API applies object permissions to this date and preference. -->
          <div v-if="profile.birth_date || profile.birthday_greetings_enabled != null">
            <dt>Дата рождения</dt>
            <dd>
              <span>{{ profile.birth_date ? formatDate(profile.birth_date) : 'Не указана' }}</span>
              <label v-if="profile.birthday_greetings_enabled != null" class="birthday-preference">
                <input
                  type="checkbox"
                  :checked="profile.birthday_greetings_enabled === true"
                  :disabled="!profile.can_edit_birthday_greetings || birthdaySaving"
                  @change="saveBirthdayPreference"
                />
                Поздравлять с днём рождения
              </label>
              <p v-if="profile.birthday_greetings_enabled != null" class="table-note">В 08:00 в чате учебной группы MAX.</p>
              <p v-if="birthdayError" class="table-note" role="alert">{{ birthdayError }}</p>
            </dd>
          </div>
          <div v-if="!HIDE_PERSONAL_FIELDS && profile.personal_number">
            <dt>Личный номер</dt><dd>{{ profile.personal_number }}</dd>
          </div>
          <div>
            <dt>Учебная группа</dt>
            <dd>
              <template v-for="(currentGroup, index) in currentGroups" :key="currentGroup.id">
                <span v-if="index">, </span>
                <RouterLink v-if="can.canViewStructure()" :to="`/structure/groups/${currentGroup.id}`" class="table-link">{{ currentGroup.title }}</RouterLink>
                <span v-else>{{ currentGroup.title }}</span>
              </template>
              <span v-if="!currentGroups.length">—</span>
            </dd>
          </div>
          <div><dt>Направление подготовки</dt><dd>{{ direction?.name || '—' }}</dd></div>
          <div><dt>Направленность (профиль)</dt><dd>{{ group?.profile_name || '—' }}</dd></div>
          <div><dt>Подразделение</dt><dd>{{ subdivisionName }}</dd></div>
          <div v-if="profile.funding_type">
            <dt>Вид затрат</dt><dd>{{ fundingTypeLabel(profile.funding_type) }}</dd>
          </div>
          <div><dt>Статус</dt><dd>{{ profile.is_active ? 'Активен' : 'Отключён' }}</dd></div>
        </dl>
        <template v-if="!HIDE_PERSONAL_FIELDS">
          <h3 class="profile-section-title">Контактные данные</h3>
          <ContactList :contacts="profile.contacts" />
        </template>
      </section>

      <section v-else-if="tab === 'initiative'" class="profile-section"><StudentPointsView embedded /></section>

    <section v-else-if="tab === 'study'" class="panel profile-section">
        <dl class="detail-grid">
          <div>
            <dt>Группа</dt>
            <dd>
              <template v-for="(currentGroup, index) in currentGroups" :key="currentGroup.id">
                <span v-if="index">, </span>
                <RouterLink v-if="can.canViewStructure()" :to="`/structure/groups/${currentGroup.id}`" class="table-link">{{ currentGroup.title }}</RouterLink>
                <span v-else>{{ currentGroup.title }}</span>
              </template>
              <span v-if="!currentGroups.length">—</span>
            </dd>
          </div>
          <div><dt>Направление подготовки</dt><dd>{{ direction?.name || '—' }}</dd></div>
          <div><dt>Направленность (профиль)</dt><dd>{{ group?.profile_name || '—' }}</dd></div>
          <div><dt>Вид затрат</dt><dd>{{ fundingTypeLabel(profile.funding_type) }}</dd></div>
          <div v-if="!HIDE_PERSONAL_FIELDS">
            <dt>Личный номер</dt><dd>{{ profile.personal_number || '—' }}</dd>
          </div>
        </dl>
        <AcademicStudentPanel :profile-id="profile.id" />
      </section>

      <section v-else-if="tab === 'curators'" class="panel profile-section">
        <h3 class="profile-section-title">Куратор-преподаватель</h3>
        <div v-if="group?.curators?.length" class="chip-list">
          <RouterLink
            v-for="c in group.curators"
            :key="c.id"
            :to="`/structure/employees/${c.id}`"
            class="chip"
          >
            {{ c.full_name }}
          </RouterLink>
        </div>
        <p v-else class="table-note">Кураторы не назначены.</p>

        <!-- Кураторы-студенты — сами обучающиеся, поэтому ведут в карточку
             студента, а не сотрудника. Блока нет, пока их не назначили. -->
        <template v-if="group?.student_curators?.length">
          <h3 class="profile-section-title">Куратор-студент</h3>
          <div class="chip-list">
            <RouterLink
              v-for="c in group.student_curators"
              :key="c.id"
              :to="`/structure/students/${c.id}`"
              class="chip"
            >
              {{ c.full_name }}
            </RouterLink>
          </div>
        </template>
      </section>

      <section v-else-if="tab === 'survey'" class="panel profile-section">
        <p v-if="surveyLoading" class="table-note">Загрузка…</p>
        <p v-else-if="surveyError" class="table-note">{{ surveyError }}</p>
        <template v-else-if="survey">
          <p class="table-note">
            Отвечено {{ survey.answered_count }} из {{ survey.total }}
          </p>
          <dl class="detail-grid survey-grid">
            <div v-for="item in survey.items" :key="item.question_id">
              <dt>{{ item.question }}</dt>
              <dd>
                <div v-if="item.options.length" class="chip-list">
                  <span v-for="option in item.options" :key="option" class="chip">{{ option }}</span>
                </div>
                <template v-else-if="item.text">{{ item.text }}</template>
                <span v-else class="table-note">
                  {{ item.answered ? (item.skipped ? 'Пропущен' : '—') : 'Нет ответа' }}
                </span>
              </dd>
            </div>
          </dl>
        </template>
      </section>

      <section v-else-if="tab === 'access'" class="panel profile-section">
        <dl class="detail-grid">
          <div><dt>Учётная запись</dt><dd>{{ profile.has_account ? (profile.username || 'есть') : 'нет' }}</dd></div>
          <div v-if="profile.has_account">
            <dt>Последний вход</dt>
            <dd>{{ lastLoginLabel(profile.last_login_at) }}</dd>
          </div>
          <div><dt>Регистрация в боте</dt><dd>{{ botStatusLabel }}</dd></div>
          <!-- Идентификаторы мессенджеров технические: бэкенд отдаёт их только
               системному администратору, остальным здесь пусто. -->
          <div v-if="profile.max_user_id"><dt>MAX ID</dt><dd>{{ profile.max_user_id }}</dd></div>
          <div v-if="profile.telegram_user_id"><dt>Telegram ID</dt><dd>{{ profile.telegram_user_id }}</dd></div>
        </dl>
        <template v-if="canInvite">
          <h3 class="profile-section-title">Ссылка для регистрации</h3>
          <p class="table-note">
            Одноразовая ссылка на бота: студент перейдёт по ней и будет зарегистрирован
            сразу, без ввода ФИО.
          </p>
          <button class="btn btn-secondary" type="button" @click="inviteOpen = true">
            Создать ссылку
          </button>
        </template>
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
.birthday-preference {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-left: 16px;
  flex-wrap: wrap;
}
/* Формулировки вопросов длинные — колонка в одну строку читается лучше сетки. */
.survey-grid {
  grid-template-columns: 1fr;
}
</style>
