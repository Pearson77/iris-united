<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { useToast } from '@/composables/useToast'
import { roleLabel } from '@/utils/roleLabel'
import {
  deleteMyAvatar,
  updateMyContacts,
  updateProfile,
  uploadMyAvatar,
  type ContactInput,
  type Profile,
} from '@/api/profiles'
import AvatarEditor from '@/components/ui/AvatarEditor.vue'
import ContactsEditor from '@/components/ui/ContactsEditor.vue'
import { HIDE_PERSONAL_FIELDS } from '@/config/privacy'
import ContactList from '@/components/ui/ContactList.vue'

// Вкладка «Общее»: фото, ФИО, организационные сведения и контакты.
//
// Три операции — три разных права, и у них разные ручки. Фото и контакты человек
// меняет себе сам (`/me/*`, права `*.self`), а ФИО остаётся административным полем:
// self-DTO его не выражает в принципе, поэтому форма
// показывается только тому, у кого есть `profiles.update.*`, и идёт через общий
// `PUT /profiles/{id}`. Само право ещё не гарантирует, что область достаёт до
// собственного профиля, — последнее слово за бэкендом, ошибку показываем как есть.
const props = defineProps<{ profile: Profile }>()
const emit = defineEmits<{ updated: [] }>()

const auth = useAuthStore()
const toast = useToast()

const canEditAvatar = computed(() => auth.canEditOwnAvatar)
const canEditName = computed(() => auth.canEditProfiles)
const canEditContacts = computed(() => auth.canEditOwnContacts)

// --- ФИО ---
const nameForm = reactive({ surname: '', first_name: '', patronymic: '' })
const nameSaving = ref(false)

// --- контакты ---
const contacts = ref<ContactInput[]>([])
const contactsSaving = ref(false)

// Профиль перечитывается оболочкой после каждого сохранения — формы следуют за ним.
watch(
  () => props.profile,
  (p) => {
    nameForm.surname = p.surname
    nameForm.first_name = p.first_name
    nameForm.patronymic = p.patronymic
    contacts.value = p.contacts.map((c) => ({ type: c.type, value: c.value }))
  },
  { immediate: true },
)

const subdivisionNames = computed(() => props.profile.subdivisions.map((s) => s.name))

async function saveName() {
  if (!nameForm.surname.trim() || !nameForm.first_name.trim()) {
    toast.error('Фамилия и имя обязательны')
    return
  }
  nameSaving.value = true
  try {
    // full_name бэкенд пересоберёт сам из трёх частей.
    await updateProfile(props.profile.id, {
      surname: nameForm.surname.trim(),
      first_name: nameForm.first_name.trim(),
      patronymic: nameForm.patronymic.trim(),
    })
    // Имя в шапке берётся из личности, а не из профиля, — перечитываем её.
    await auth.refreshPermissions()
    emit('updated')
    toast.success('ФИО сохранено')
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось сохранить ФИО')
  } finally {
    nameSaving.value = false
  }
}

async function saveContacts() {
  contactsSaving.value = true
  try {
    const payload = contacts.value
      .map((c) => ({ type: c.type, value: c.value.trim() }))
      .filter((c) => c.value.length > 0)
    await updateMyContacts(payload)
    emit('updated')
    toast.success('Контакты сохранены')
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось сохранить контакты')
  } finally {
    contactsSaving.value = false
  }
}

// Аватар в шапке живёт в сторе: без этого фото сменится только на этой странице.
function onAvatarChanged() {
  emit('updated')
  toast.success('Фото обновлено')
}

watch(
  () => props.profile.avatar_url,
  (url) => auth.setAvatarUrl(url),
)
</script>

<template>
  <section class="panel settings-card">
    <div class="identity-row">
      <AvatarEditor
        v-if="canEditAvatar"
        variant="avatar"
        :has-avatar="!!profile.avatar_url"
        :avatar-url="profile.avatar_url"
        :full-name="profile.full_name"
        :upload="uploadMyAvatar"
        :remove="deleteMyAvatar"
        @changed="onAvatarChanged"
      />
      <div v-else class="profile-avatar" aria-hidden="true">
        <img v-if="profile.avatar_url" :src="profile.avatar_url" alt="" />
        <template v-else>{{ auth.avatarInitials }}</template>
      </div>

      <div class="identity-copy">
        <h3 class="settings-title">{{ profile.full_name }}</h3>
        <p class="table-note">{{ roleLabel(profile.highest_role, profile.roles) || 'Сотрудник' }}</p>

        <template v-if="canEditName">
          <div class="field-grid name-grid">
            <label class="field">
              <span class="field-label">Фамилия</span>
              <input class="input" v-model="nameForm.surname" autocomplete="family-name" />
            </label>
            <label class="field">
              <span class="field-label">Имя</span>
              <input class="input" v-model="nameForm.first_name" autocomplete="given-name" />
            </label>
            <label class="field">
              <span class="field-label">Отчество</span>
              <input class="input" v-model="nameForm.patronymic" autocomplete="additional-name" />
            </label>
          </div>
          <div class="action-row">
            <button class="btn btn-primary btn-sm" type="button" :disabled="nameSaving" @click="saveName">
              {{ nameSaving ? 'Сохранение…' : 'Сохранить ФИО' }}
            </button>
          </div>
        </template>
        <p v-else class="table-note">Изменение персональных данных выполняется администратором.</p>
      </div>
    </div>
  </section>

  <section class="panel settings-card">
    <h3 class="settings-title">Сведения</h3>
    <template v-if="profile.roles.length">
      <span class="field-label">Роли</span>
      <div class="chip-list">
        <span v-for="r in profile.roles" :key="r.id" class="chip">{{ r.name }}</span>
      </div>
    </template>
    <span class="field-label">Подразделения</span>
    <div v-if="subdivisionNames.length" class="chip-list">
      <span v-for="name in subdivisionNames" :key="name" class="chip">{{ name }}</span>
    </div>
    <p v-else class="table-note">Подразделения не назначены.</p>
  </section>

  <!-- Блок контактов временно скрыт (HIDE_PERSONAL_FIELDS). Не просто спрятан
       редактор: бэкенд отвечает на PUT /me/contacts отказом, так что кнопка
       сохранения всё равно не сработала бы. -->
  <section v-if="!HIDE_PERSONAL_FIELDS" class="panel settings-card">
    <div class="settings-copy">
      <h3 class="settings-title">Мои контакты</h3>
      <p class="table-note">Телефоны и адреса электронной почты, видимые коллегам.</p>
    </div>
    <template v-if="canEditContacts">
      <ContactsEditor v-model="contacts" />
      <div class="action-row">
        <button class="btn btn-primary btn-sm" type="button" :disabled="contactsSaving" @click="saveContacts">
          {{ contactsSaving ? 'Сохранение…' : 'Сохранить контакты' }}
        </button>
      </div>
    </template>
    <ContactList v-else :contacts="profile.contacts" />
  </section>
</template>

<style scoped>
.settings-card {
  display: grid;
  gap: 12px;
}
.settings-title {
  margin: 0;
  color: var(--heading);
  font-size: 1.02rem;
}
.settings-copy {
  min-width: 0;
  display: grid;
  gap: 2px;
}
.identity-row {
  display: flex;
  align-items: flex-start;
  gap: 24px;
  flex-wrap: wrap;
}
.identity-copy {
  flex: 1 1 320px;
  min-width: 0;
  display: grid;
  gap: 10px;
  align-content: start;
}
.name-grid {
  margin-top: 4px;
}
@media (max-width: 640px) {
  .identity-row {
    gap: 16px;
  }
}
</style>
