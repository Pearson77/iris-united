<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { fetchMyProfile, type Profile } from '@/api/profiles'
import { roleLabel } from '@/utils/roleLabel'
import { formatDate } from '@/utils/datetime'
import { fundingTypeLabel } from '@/utils/fundingType'
import ProfileHeader from '@/components/ui/ProfileHeader.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import ContactList from '@/components/ui/ContactList.vue'
import WorkFolders from '@/components/profile/WorkFolders.vue'
import { HIDE_PERSONAL_FIELDS } from '@/config/privacy'
import Icon from '@/components/Icon.vue'

// «Мой профиль» переиспользует представление профиля, но получает человека из
// текущей сессии. Учётная запись может быть не связана с профилем — тогда
// показываем понятное пустое состояние.
const auth = useAuthStore()
const router = useRouter()
const profile = ref<Profile | null>(null)
const loading = ref(true)
const error = ref('')

const unlinked = computed(() => auth.profileId == null)
// Все изменения профиля, включая фото, выполняются на отдельной странице редактора.
const canEdit = computed(() => auth.canEditProfiles && auth.profileId != null)

function editProfile() {
  if (auth.profileId != null) router.push(`/structure/employees/${auth.profileId}/edit`)
}

const metaLines = computed(() => {
  const p = profile.value
  if (!p) return []
  const lines: string[] = []
  const subs = p.subdivisions.map((s) => s.name).join(', ')
  if (subs) lines.push(subs)
  if (p.study_group) lines.push(p.study_group.title)
  return lines
})

async function load() {
  if (auth.profileId == null) {
    loading.value = false
    return
  }
  loading.value = true
  error.value = ''
  try {
    profile.value = await fetchMyProfile()
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось загрузить профиль'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="page profile-page">
    <Skeleton v-if="loading" variant="profile" />

    <div v-else-if="unlinked" class="panel profile-section">
      <h1 class="page-title">Мой профиль</h1>
      <p class="table-note">
        Ваша учётная запись <strong>{{ auth.username }}</strong> ещё не связана с профилем человека.
        Обратитесь к администратору, чтобы привязать профиль — тогда здесь появятся ваши
        персональные и организационные данные.
      </p>
    </div>

    <div v-else-if="error" class="empty-state">
      <p>{{ error }}</p>
      <button class="btn btn-secondary" type="button" @click="load">Повторить</button>
    </div>

    <template v-else-if="profile">
      <ProfileHeader
        :full-name="profile.full_name"
        :subtitle="roleLabel(profile.highest_role, profile.roles) || 'Сотрудник'"
        :meta="metaLines"
        :avatar-url="profile.avatar_url"
      >
        <template #actions>
          <button v-if="canEdit" class="btn btn-secondary" type="button" @click="editProfile">
            <Icon name="edit" :size="16" />
            <span>Редактировать</span>
          </button>
        </template>
      </ProfileHeader>
      <section class="panel profile-section">
        <dl class="detail-grid">
          <div><dt>ФИО</dt><dd>{{ profile.full_name }}</dd></div>
          <div><dt>Логин</dt><dd>{{ profile.username || auth.username }}</dd></div>
          <div><dt>Роль</dt><dd>{{ roleLabel(profile.highest_role, profile.roles) || '—' }}</dd></div>
          <div><dt>Подразделение</dt><dd>{{ profile.subdivisions.map((s) => s.name).join(', ') || '—' }}</dd></div>
          <!-- Данные обучающегося: у сотрудника их нет, поэтому строки появляются
               только заполненными. Свои поля человек видит, но не правит — они
               приезжают из учебных ведомостей. Пока действует HIDE_PERSONAL_FIELDS,
               они скрыты и в своей карточке: сокрытие идёт по данным, а не по правам. -->
          <div v-if="!HIDE_PERSONAL_FIELDS && profile.birth_date">
            <dt>Дата рождения</dt><dd>{{ formatDate(profile.birth_date) }}</dd>
          </div>
          <div v-if="!HIDE_PERSONAL_FIELDS && profile.personal_number">
            <dt>Личный номер</dt><dd>{{ profile.personal_number }}</dd>
          </div>
          <div v-if="profile.funding_type">
            <dt>Вид затрат</dt><dd>{{ fundingTypeLabel(profile.funding_type) }}</dd>
          </div>
        </dl>
        <template v-if="!HIDE_PERSONAL_FIELDS">
          <h3 class="profile-section-title">Контактные данные</h3>
          <ContactList :contacts="profile.contacts" />
        </template>
        <WorkFolders :profile-id="profile.id" :account-visible="profile.account_visible" :curator-folder-url="profile.personal_folder_url" />
        <p v-if="!canEdit" class="table-note">
          Изменение персональных данных выполняется администратором.
        </p>
      </section>
    </template>
  </div>
</template>
