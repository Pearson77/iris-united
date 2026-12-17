<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  exportStudyGroupStudents,
  fetchStudyGroupStudents,
  type StudyGroup,
  type StudyGroupStudent,
} from '@/api/studyGroups'
import { useStructureStore } from '@/stores/structure'
import { useAuthStore } from '@/stores/auth'
import { useCan } from '@/composables/useCan'
import { useToast } from '@/composables/useToast'
import { courseLabel, educationLevelLabel } from '@/utils/course'
import { HIDE_PERSONAL_FIELDS } from '@/config/privacy'
import { triggerBase64Download } from '@/utils/downloads'
import PageHeader from '@/components/ui/PageHeader.vue'
import TabNav from '@/components/ui/TabNav.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import AcademicGroupPanel from '@/components/academic/AcademicGroupPanel.vue'
import { fetchGroupAcademicStatistics, type AcademicGroupStatistics } from '@/api/academicStatistics'
import { academicCloudUrl } from '@/utils/academicStatistics'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import GroupInvitesModal from '@/components/profile/GroupInvitesModal.vue'
import EventActivityPanel from '@/components/profile/EventActivityPanel.vue'

const route = useRoute()
const router = useRouter()
const store = useStructureStore()
const auth = useAuthStore()
const can = useCan()
// Ошибки действий — уведомлением справа снизу; баннер вверху остаётся за загрузкой.
const toast = useToast()

const id = computed(() => Number(route.params.id))
const loading = ref(true)
const error = ref('')
const academic = ref<AcademicGroupStatistics | null>(null)
const academicLoading = ref(false)
const academicError = ref('')
const cloudFolder = computed(() => academicCloudUrl(academic.value?.cloud_folder_url))
let academicRequest = 0

async function loadAcademic() {
  const token = ++academicRequest
  const groupId = id.value
  academic.value = null
  academicLoading.value = true
  academicError.value = ''
  try {
    const result = await fetchGroupAcademicStatistics(groupId)
    if (token === academicRequest && groupId === id.value) academic.value = result
  } catch (e) {
    if (token === academicRequest && groupId === id.value) {
      academicError.value = e instanceof Error ? e.message : 'Не удалось загрузить успеваемость'
    }
  } finally {
    if (token === academicRequest && groupId === id.value) academicLoading.value = false
  }
}
onUnmounted(() => { academicRequest++ })

const group = computed<StudyGroup | undefined>(() => store.studyGroups.find((g) => g.id === id.value))
const curator = computed(() => group.value?.curators[0] ?? null)
// Кураторы-студенты — отдельной строкой под преподавателем: они «младшие»
// кураторы группы, а не замена куратору.
const studentCurators = computed(() => group.value?.student_curators ?? [])
const headman = computed(() => group.value?.headman ?? null)
const subdivisionLabel = computed(() => {
  const subdivision = store.subdivisions.find((item) => item.id === group.value?.subdivision_id)
  return subdivision?.short_name.trim() || group.value?.subdivision_name || '—'
})

const students = ref<StudyGroupStudent[]>([])
type RosterRow = StudyGroupStudent & { row_number: number }
const rosterRows = computed<RosterRow[]>(() =>
  students.value.map((student, index) => ({ ...student, row_number: index + 1 })),
)

const tab = ref('overview')
// Состав группы — отдельной вкладкой: вместе с общей информацией он растягивал
// страницу так, что до кураторов и старосты приходилось долистывать.
const tabs = [
  { key: 'overview', label: 'Общая информация' },
  { key: 'roster', label: 'Список группы' },
  { key: 'performance', label: 'Успеваемость и инициативность' },
  { key: 'events', label: 'Мероприятия' },
]

// Подзаголовок карточки: курс с уровнем образования и направление подготовки.
const subtitle = computed(() => {
  const g = group.value
  if (!g) return undefined
  const parts = [educationLevelLabel(g.education_level), courseLabel(g.course)].filter(
    (p) => p && p !== '—',
  )
  if (g.direction_name) parts.push(g.direction_name)
  if (g.profile_name) parts.push(g.profile_name)
  return parts.join(' · ') || undefined
})

// Личный номер временно скрыт (HIDE_PERSONAL_FIELDS) — колонки просто нет, а не
// пустой столбец: бэкенд отдаёт номер пустым, и заголовок ни о чём не говорил бы.
const columns: Column<RosterRow>[] = [
  { key: 'row_number', label: '№', align: 'center', width: '64px' },
  { key: 'full_name', label: 'ФИО', mobile: 'primary' },
  ...(HIDE_PERSONAL_FIELDS
    ? []
    : [{ key: 'personal_number', label: 'Личный номер' } as Column<RosterRow>]),
]

function openStudent(s: StudyGroupStudent) {
  if (auth.canViewStudents) router.push(`/structure/students/${s.id}`)
}

// --- ссылки регистрации всей группе ---------------------------------------------------
// Ссылка нужна только тем, кто ещё не привязал бота: у остальных регистрация позади.
// Кого именно, известно из состава группы (`has_bot`), поэтому список собирается
// здесь, а не запрашивается отдельно.
const invitesOpen = ref(false)
const inviteCandidates = computed(() =>
  students.value.filter((s) => !s.has_bot).map((s) => ({ id: s.id, full_name: s.full_name })),
)
const registeredCount = computed(() => students.value.filter((s) => s.has_bot).length)

// Рассылка по группе: конструктор открывается с уже выбранной ЦА «По учебной группе».
function openBroadcast() {
  router.push({
    name: 'broadcast-create',
    query: { target_type: 'study_group', target_ids: String(id.value) },
  })
}

// --- Выгрузка состава группы ------------------------------------------------------------
// Файл собирает users-service: там же, где живут вид затрат и справочники, и под той
// же областью доступа, что и сам состав.
const downloadingRoster = ref(false)

async function downloadRoster() {
  if (downloadingRoster.value) return
  downloadingRoster.value = true
  try {
    triggerBase64Download(await exportStudyGroupStudents(id.value))
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось скачать список группы')
  } finally {
    downloadingRoster.value = false
  }
}

// --- Назначение старосты (только для управляющих структурой) ---
// Староста выбирается из состава группы — бэкенд отвергает профиль из другой группы.
const savingHeadman = ref(false)
const headmanOptions = computed<SelectOption<number | null>[]>(() => [
  { value: null, label: '— не назначен —' },
  ...students.value.map((s) => ({ value: s.id, label: s.full_name })),
])

async function setHeadman(value: number | null) {
  if (value === (headman.value?.id ?? null)) return
  savingHeadman.value = true
  error.value = ''
  try {
    await store.saveStudyGroup(id.value, { headman_profile_id: value })
    students.value = (await fetchStudyGroupStudents(id.value)).items
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось назначить старосту')
  } finally {
    savingHeadman.value = false
  }
}

// --- Ссылка на чат группы в MAX ---------------------------------------------------------
// Хранится у группы (users-service), а не у беседы: беседа заводится только там, где
// уже есть бот, а ссылку бот отправляет первокурснику в конце опроса и подставляет в
// рассылки как `{chat_link}`. Массово их заливает скрипт импорта, здесь — правка руками.
const chatLinkDraft = ref('')
const editingChatLink = ref(false)
const savingChatLink = ref(false)

function startChatLinkEdit() {
  chatLinkDraft.value = group.value?.max_chat_link || ''
  editingChatLink.value = true
}

async function saveChatLink() {
  const link = chatLinkDraft.value.trim()
  if (link === (group.value?.max_chat_link || '')) {
    editingChatLink.value = false
    return
  }
  savingChatLink.value = true
  try {
    await store.saveStudyGroup(id.value, { max_chat_link: link })
    editingChatLink.value = false
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось сохранить ссылку на чат')
  } finally {
    savingChatLink.value = false
  }
}

const mailingEmailDraft = ref('')
const editingMailingEmail = ref(false)
const savingMailingEmail = ref(false)

function startMailingEmailEdit() {
  mailingEmailDraft.value = group.value?.mailing_email || ''
  editingMailingEmail.value = true
}

async function saveMailingEmail() {
  savingMailingEmail.value = true
  try {
    await store.saveStudyGroup(id.value, { mailing_email: mailingEmailDraft.value.trim() })
    editingMailingEmail.value = false
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось сохранить почту группы')
  } finally {
    savingMailingEmail.value = false
  }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    await Promise.all([
      store.ensureStudyGroupsLoaded(),
      store.ensureDirectionsLoaded(),
      store.ensureSubdivisionsLoaded(),
    ])
    students.value = group.value ? (await fetchStudyGroupStudents(id.value)).items : []
    if (group.value) void loadAcademic()
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось загрузить учебную группу'
  } finally {
    loading.value = false
  }
}

watch(id, () => {
  academicRequest++
  academic.value = null
  academicError.value = ''
  tab.value = 'overview'
  load()
})

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="detail-topbar">
      <button class="btn btn-ghost btn-sm" type="button" @click="router.push('/structure/groups')">
        <Icon name="arrow-left" :size="16" /><span>К учебным группам</span>
      </button>
    </div>

    <Skeleton v-if="loading" variant="profile" />
    <ErrorBanner v-else-if="error && !group" :message="error" @retry="load" />
    <div v-else-if="!group" class="empty-state"><p>Учебная группа не найдена.</p></div>

    <template v-else>
      <PageHeader :title="group.title" :description="subtitle">
        <template #actions>
          <button v-if="can.canCreateBroadcast()" class="btn btn-primary" type="button" @click="openBroadcast">
            Рассылка по группе
          </button>
          <button
            v-if="can.canIssueRegistrationInvite()"
            class="btn btn-secondary"
            type="button"
            :disabled="loading"
            @click="invitesOpen = true"
          >
            Ссылки для регистрации
          </button>
          <button
            class="btn btn-secondary"
            type="button"
            :disabled="downloadingRoster || loading"
            @click="downloadRoster"
          >
            {{ downloadingRoster ? 'Готовим файл…' : 'Скачать список' }}
          </button>
        </template>
      </PageHeader>

      <ErrorBanner v-if="error" :message="error" @retry="load" />

      <TabNav v-model="tab" :tabs="tabs" />

      <template v-if="tab === 'overview'">
        <section class="panel">
          <dl class="detail-grid detail-grid-single">
            <div><dt>Группа</dt><dd>{{ group.title }}</dd></div>
            <div>
              <dt>Направление</dt>
              <dd>
                <RouterLink
                  v-if="group.direction_id"
                  :to="`/structure/directions/${group.direction_id}`"
                  class="table-link"
                >{{ group.direction_name || '—' }}</RouterLink>
                <span v-else class="table-note">—</span>
              </dd>
            </div>
            <div><dt>Шифр направления</dt><dd>{{ group.direction_code || '—' }}</dd></div>
            <div><dt>Направленность (профиль)</dt><dd>{{ group.profile_name || '—' }}</dd></div>
            <div>
              <dt>Кафедра</dt>
              <dd>
                <RouterLink
                  v-if="group.subdivision_id"
                  :to="`/structure/subdivisions/${group.subdivision_id}`"
                  class="table-link"
                >{{ subdivisionLabel }}</RouterLink>
                <span v-else class="table-note">—</span>
              </dd>
            </div>
            <div><dt>Курс</dt><dd>{{ courseLabel(group.course) }}</dd></div>
            <div><dt>Уровень образования</dt><dd>{{ educationLevelLabel(group.education_level) || '—' }}</dd></div>
            <div>
              <dt>Папка учебной группы</dt>
              <dd>
                <a v-if="cloudFolder" :href="cloudFolder" class="table-link" target="_blank" rel="noopener noreferrer">Открыть папку на облаке</a>
                <span v-else class="table-note">{{ academicLoading ? 'Загрузка…' : academicError ? 'Не удалось загрузить ссылку' : 'Не задана' }}</span>
              </dd>
            </div>
            <div>
              <dt>Ссылка на чат в MAX</dt>
              <dd>
                <div v-if="editingChatLink" class="chat-link-edit">
                  <input
                    class="input"
                    v-model="chatLinkDraft"
                    type="url"
                    placeholder="https://max.ru/join/..."
                    :disabled="savingChatLink"
                    @keyup.enter="saveChatLink"
                  />
                  <button
                    class="btn btn-primary btn-sm"
                    type="button"
                    :disabled="savingChatLink"
                    @click="saveChatLink"
                  >Сохранить</button>
                  <button
                    class="btn btn-ghost btn-sm"
                    type="button"
                    :disabled="savingChatLink"
                    @click="editingChatLink = false"
                  >Отмена</button>
                </div>
                <template v-else>
                  <a
                    v-if="group.max_chat_link"
                    class="table-link chat-link-value"
                    :href="group.max_chat_link"
                    target="_blank"
                    rel="noopener noreferrer"
                  >{{ group.max_chat_link }}</a>
                  <span v-else class="table-note">Не задана</span>
                  <button
                    v-if="can.canManageStructure()"
                    class="btn btn-ghost btn-sm chat-link-edit-button"
                    type="button"
                    @click="startChatLinkEdit"
                  >{{ group.max_chat_link ? 'Изменить' : 'Добавить' }}</button>
                </template>
              </dd>
            </div>
            <div>
              <dt>Почта для рассылки</dt>
              <dd>
                <div v-if="editingMailingEmail" class="chat-link-editor">
                  <input v-model="mailingEmailDraft" class="input" type="email" maxlength="254"
                    aria-label="Почта для рассылки" :disabled="savingMailingEmail" @keyup.enter="saveMailingEmail" />
                  <button class="btn btn-primary btn-sm" type="button" :disabled="savingMailingEmail" @click="saveMailingEmail">Сохранить</button>
                  <button class="btn btn-ghost btn-sm" type="button" :disabled="savingMailingEmail" @click="editingMailingEmail = false">Отмена</button>
                </div>
                <template v-else>
                  <a v-if="group.mailing_email" class="table-link chat-link-value" :href="`mailto:${group.mailing_email}`">{{ group.mailing_email }}</a>
                  <span v-else class="table-note">Не задана</span>
                  <button v-if="can.canManageStructure()" class="btn btn-ghost btn-sm chat-link-edit-button" type="button" @click="startMailingEmailEdit">{{ group.mailing_email ? 'Изменить' : 'Добавить' }}</button>
                </template>
              </dd>
            </div>
            <div v-if="group.reference_notes">
              <dt>Сведения из источников</dt>
              <dd style="white-space: pre-line">{{ group.reference_notes }}</dd>
            </div>
          </dl>
        </section>
      </template>

      <template v-else-if="tab === 'roster'">
        <section class="panel">
          <!-- Кураторы и староста живут рядом с составом: это те же люди
               группы, и старосту назначают, глядя на список. -->
          <dl class="detail-grid detail-grid-people">
            <div>
              <dt>Куратор</dt>
              <dd>
                <RouterLink
                  v-if="curator && auth.canViewEmployees"
                  :to="`/structure/employees/${curator.id}`"
                  class="table-link"
                >{{ curator.full_name }}</RouterLink>
                <template v-else-if="curator">{{ curator.full_name }}</template>
                <span v-else class="table-note">не назначен</span>
              </dd>
            </div>
            <div v-if="studentCurators.length">
              <dt>{{ studentCurators.length > 1 ? 'Кураторы-студенты' : 'Куратор-студент' }}</dt>
              <dd>
                <span v-for="(sc, i) in studentCurators" :key="sc.id">
                  <template v-if="i">, </template>
                  <RouterLink
                    v-if="auth.canViewStudents"
                    :to="`/structure/students/${sc.id}`"
                    class="table-link"
                  >{{ sc.full_name }}</RouterLink>
                  <template v-else>{{ sc.full_name }}</template>
                </span>
              </dd>
            </div>
            <div>
              <dt>Староста</dt>
              <dd>
                <SelectMenu
                  v-if="can.canManageStructure()"
                  :model-value="headman?.id ?? null"
                  :options="headmanOptions"
                  :disabled="savingHeadman || !students.length"
                  aria-label="Староста"
                  placeholder="— не назначен —"
                  @update:model-value="(v) => setHeadman(v === null ? null : Number(v))"
                />
                <RouterLink
                  v-else-if="headman && auth.canViewStudents"
                  :to="`/structure/students/${headman.id}`"
                  class="table-link"
                >{{ headman.full_name }}</RouterLink>
                <template v-else-if="headman">{{ headman.full_name }}</template>
                <span v-else class="table-note">не назначен</span>
              </dd>
            </div>
          </dl>
        </section>

        <DataTable
          :columns="columns"
          :rows="rosterRows"
          empty-message="В группе нет студентов"
          :clickable="auth.canViewStudents"
          @row-click="openStudent"
        >
          <template #cell-full_name="{ row }">
            <RouterLink
              v-if="auth.canViewStudents"
              :to="`/structure/students/${row.id}`"
              class="table-link"
              @click.stop
            >{{ row.full_name }}</RouterLink>
            <template v-else>{{ row.full_name }}</template>
            <span v-if="row.is_headman" class="badge-pass roster-badge">Староста</span>
          </template>
        </DataTable>
      </template>

      <AcademicGroupPanel v-else-if="tab === 'performance'" :group-id="id" :data="academic"
        :loading="academicLoading" :error="academicError" @retry="loadAcademic" />
      <EventActivityPanel v-else-if="tab === 'events'" scope="group" :subject-id="id" />

      <GroupInvitesModal
        :open="invitesOpen"
        :group-title="group.title"
        :candidates="inviteCandidates"
        :registered-count="registeredCount"
        @close="invitesOpen = false"
      />
    </template>
  </div>
</template>

<style scoped>
.roster-badge {
  margin-left: 8px;
}
/* Правка ссылки на чат — поле и кнопки одной строкой. */
.chat-link-edit {
  display: flex;
  gap: 8px;
  align-items: center;
}
.chat-link-edit .input {
  min-width: 0;
}
/* Адрес приглашения — сплошная строка без пробелов: без переноса он растянул бы
   колонку и утащил за собой всю сетку. */
.chat-link-value {
  overflow-wrap: anywhere;
}
.chat-link-edit-button {
  margin-left: 8px;
}
/* Общая информация — в столбик: поле под полем, как в карточке человека. */
.detail-grid-single {
  grid-template-columns: 1fr;
}
/* Куратор и староста — над составом группы, по одному полю в строке. */
.detail-grid-people {
  grid-template-columns: 1fr;
}
/* Поля не растягиваем на всю ширину панели — селектор старосты остаётся
   такой же ширины, как в общей информации. */
.detail-grid-people > div {
  max-width: 360px;
}
</style>
