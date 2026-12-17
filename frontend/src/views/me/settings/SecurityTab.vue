<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { useToast } from '@/composables/useToast'
import { useConfirm } from '@/composables/useConfirm'
import { deviceLabel, describeUserAgent } from '@/utils/userAgent'
import {
  changeMyPassword,
  fetchMySessions,
  revokeMySession,
  revokeMySessions,
  updateProfileAccount,
  type MySession,
  type Profile,
} from '@/api/profiles'
import Icon from '@/components/Icon.vue'

// Вкладка «Безопасность»: логин, пароль и устройства, вошедшие под учётной записью.
//
// Логин — административное поле (self-DTO его не выражает), поэтому форма доступна
// только с `accounts.manage.*`; пароль и сессии человек ведёт себе сам по
// `accounts.manage.self`. Это разные права, и одно другого не подразумевает.
const props = defineProps<{ profile: Profile }>()
const emit = defineEmits<{ updated: [] }>()

const auth = useAuthStore()
const toast = useToast()
const { confirm } = useConfirm()

const canEditLogin = computed(() => auth.canManageAccounts && props.profile.has_account)
const canManageAccount = computed(() => auth.canManageOwnAccount)

// --- учётная запись ---
const login = ref('')
const loginSaving = ref(false)

// --- пароль ---
const passwordForm = reactive({ current: '', next: '', repeat: '' })
const passwordSaving = ref(false)

// --- сессии ---
const sessions = ref<MySession[]>([])
const sessionsLoading = ref(false)
const revoking = ref<string | null>(null)

watch(
  () => props.profile,
  (p) => {
    login.value = p.username || auth.username || ''
  },
  { immediate: true },
)

async function saveLogin() {
  const next = login.value.trim()
  if (!next) {
    toast.error('Логин не может быть пустым')
    return
  }
  loginSaving.value = true
  try {
    await updateProfileAccount(props.profile.id, { username: next })
    // Логин показан в шапке и в этой же форме — перечитываем свою личность.
    await auth.refreshPermissions()
    emit('updated')
    toast.success('Логин изменён')
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось изменить логин')
  } finally {
    loginSaving.value = false
  }
}

async function savePassword() {
  if (passwordForm.next !== passwordForm.repeat) {
    toast.error('Новый пароль и подтверждение не совпадают')
    return
  }
  if (passwordForm.next.length < 8) {
    toast.error('Новый пароль должен быть не короче 8 символов')
    return
  }
  passwordSaving.value = true
  try {
    await changeMyPassword(passwordForm.current, passwordForm.next)
    passwordForm.current = ''
    passwordForm.next = ''
    passwordForm.repeat = ''
    await loadSessions()
    toast.success('Пароль изменён. Остальные сессии завершены.')
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось изменить пароль')
  } finally {
    passwordSaving.value = false
  }
}

async function loadSessions() {
  if (!canManageAccount.value) return
  sessionsLoading.value = true
  try {
    sessions.value = (await fetchMySessions()).items
  } catch {
    sessions.value = []
  } finally {
    sessionsLoading.value = false
  }
}

async function revokeOne(session: MySession) {
  const ok = await confirm({
    title: 'Завершить сеанс',
    message: `Устройство «${deviceLabel(session.user_agent)}» будет разлогинено.`,
    confirmLabel: 'Завершить',
    danger: true,
  })
  if (!ok) return
  revoking.value = session.id
  try {
    await revokeMySession(session.id)
    await loadSessions()
    toast.success('Сеанс завершён')
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось завершить сеанс')
  } finally {
    revoking.value = null
  }
}

async function revokeOthers() {
  const ok = await confirm({
    title: 'Завершить остальные сеансы',
    message: 'Все входы, кроме текущего, будут завершены.',
    confirmLabel: 'Завершить',
    danger: true,
  })
  if (!ok) return
  try {
    const result = await revokeMySessions(true)
    await loadSessions()
    toast.success(`Завершено сессий: ${result.removed}`)
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось завершить сессии')
  }
}

function formatDateTime(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('ru-RU')
}

function sessionIcon(session: MySession): string {
  return describeUserAgent(session.user_agent).kind === 'mobile' ? 'smartphone' : 'monitor'
}

// Что известно о сеансе помимо устройства: адрес и время. Пустые поля (сессии,
// выданные до появления этих данных) просто не показываем.
function sessionDetails(session: MySession): string[] {
  const parts: string[] = []
  if (session.ip) parts.push(session.ip)
  if (session.created_at) parts.push(`вход: ${formatDateTime(session.created_at)}`)
  if (session.last_seen_at) parts.push(`активность: ${formatDateTime(session.last_seen_at)}`)
  return parts
}

onMounted(loadSessions)
</script>

<template>
  <section class="panel settings-card">
    <div class="settings-copy">
      <h3 class="settings-title">Учётная запись</h3>
      <p class="table-note">Логин, под которым вы входите на портал.</p>
    </div>
    <template v-if="canEditLogin">
      <div class="field-grid field-column">
        <label class="field">
          <span class="field-label">Логин</span>
          <input class="input" v-model="login" autocomplete="username" />
        </label>
      </div>
      <div class="action-row">
        <button class="btn btn-primary btn-sm" type="button" :disabled="loginSaving" @click="saveLogin">
          {{ loginSaving ? 'Сохранение…' : 'Сохранить логин' }}
        </button>
      </div>
    </template>
    <template v-else>
      <dl class="detail-grid">
        <div><dt>Логин</dt><dd>{{ profile.username || auth.username || '—' }}</dd></div>
        <div><dt>Статус</dt><dd>{{ profile.is_active ? 'Активна' : 'Отключена' }}</dd></div>
      </dl>
      <p class="table-note">Логин меняет администратор.</p>
    </template>
  </section>

  <section v-if="canManageAccount" class="panel settings-card">
    <div class="settings-copy">
      <h3 class="settings-title">Смена пароля</h3>
      <p class="table-note">
        Потребуется текущий пароль. Все остальные ваши сессии будут завершены — текущая вкладка
        останется авторизованной.
      </p>
    </div>
    <div class="field-grid field-column">
      <label class="field">
        <span class="field-label">Текущий пароль</span>
        <input class="input" type="password" v-model="passwordForm.current" autocomplete="current-password" />
      </label>
      <label class="field">
        <span class="field-label">Новый пароль</span>
        <input class="input" type="password" v-model="passwordForm.next" autocomplete="new-password" />
      </label>
      <label class="field">
        <span class="field-label">Повторите новый пароль</span>
        <input class="input" type="password" v-model="passwordForm.repeat" autocomplete="new-password" />
      </label>
    </div>
    <div class="action-row">
      <button class="btn btn-primary btn-sm" type="button" :disabled="passwordSaving" @click="savePassword">
        {{ passwordSaving ? 'Сохранение…' : 'Изменить пароль' }}
      </button>
    </div>
  </section>

  <section v-if="canManageAccount" class="panel settings-card">
    <div class="settings-row">
      <div class="settings-copy">
        <h3 class="settings-title">Активные сессии</h3>
        <p class="table-note">Устройства, с которых выполнен вход под вашей учётной записью.</p>
      </div>
      <button
        v-if="sessions.length > 1"
        class="btn btn-secondary btn-sm"
        type="button"
        @click="revokeOthers"
      >
        Завершить остальные
      </button>
    </div>

    <p v-if="sessionsLoading" class="table-note">Загрузка…</p>
    <ul v-else-if="sessions.length" class="session-list">
      <li v-for="session in sessions" :key="session.id" class="session-item">
        <Icon :name="sessionIcon(session)" :size="20" class="session-icon" />
        <div class="session-copy">
          <div class="session-title">
            <span>{{ deviceLabel(session.user_agent) }}</span>
            <span v-if="session.current" class="badge-pass">текущая</span>
          </div>
          <p class="table-note">{{ sessionDetails(session).join(' · ') || 'Данные о входе недоступны' }}</p>
        </div>
        <button
          v-if="!session.current"
          class="btn btn-ghost btn-sm session-revoke"
          type="button"
          :disabled="revoking === session.id"
          @click="revokeOne(session)"
        >
          {{ revoking === session.id ? 'Завершение…' : 'Завершить' }}
        </button>
      </li>
    </ul>
    <p v-else class="table-note">Активных сессий не найдено.</p>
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
/* Пароли и логин — в столбик: поля одной формы, которые заполняют подряд, не
   должны разъезжаться по двум колонкам. Ширину ограничиваем, чтобы поле пароля
   не растягивалось на всю карточку. */
.field-column {
  grid-template-columns: minmax(0, 360px);
}
.settings-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.session-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 8px;
}
.session-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
}
.session-icon {
  flex: none;
  color: var(--muted);
}
.session-copy {
  flex: 1 1 auto;
  min-width: 0;
  display: grid;
  gap: 2px;
}
.session-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  color: var(--heading);
  font-weight: 600;
}
.session-revoke {
  flex: none;
  color: var(--danger);
}
</style>
