<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { getBotHealth, type BotChannelHealth } from '@/api/bot'
import {
  deleteBotAvatar,
  fetchBotProfile,
  updateBotProfile,
  uploadBotAvatar,
  type BotProfile,
} from '@/api/botProfiles'
import type { BotChannel } from '@/api/webhooks'
import AvatarEditor from '@/components/ui/AvatarEditor.vue'
import { useAutoRefresh } from '@/composables/useAutoRefresh'
import { useAuthStore } from '@/stores/auth'
import { httpErrorMessage } from '@/api/errors'

const props = defineProps<{ channel: BotChannel }>()

const auth = useAuthStore()
const canManage = computed(() => auth.canManageBots)
const profile = ref<BotProfile | null>(null)
const channelHealth = ref<BotChannelHealth | null>(null)
const serviceStatus = ref<'checking' | 'ok' | 'down'>('checking')
const loading = ref(true)
const busy = ref(false)
const error = ref('')
const message = ref('')
const name = ref('')
const description = ref('')
let profileVersion = 0
let loadVersion = 0

const account = computed(
  () => profile.value?.account || channelHealth.value?.bot_username || '',
)
const dirty = computed(
  () =>
    !!profile.value &&
    (name.value.trim() !== profile.value.name ||
      description.value.trim() !== profile.value.description),
)
const webhookStatus = computed(() => {
  const webhook = channelHealth.value?.webhook
  if (!webhook?.configured) return 'Не настроен'
  if (webhook.last_status === 'error') return 'Ошибка регистрации'
  if (webhook.last_status === 'ok') return 'Зарегистрирован'
  return 'Настроен, но не регистрировался'
})
const webhookTone = computed(() => {
  const webhook = channelHealth.value?.webhook
  if (webhook?.last_status === 'error') return 'down'
  if (webhook?.configured && webhook.last_status === 'ok') return 'ok'
  return ''
})

function applyProfile(next: BotProfile) {
  profile.value = next
  name.value = next.name
  description.value = next.description
}

async function load(silent = false) {
  if (silent && (loading.value || busy.value)) return
  const version = ++loadVersion
  const mutationVersion = profileVersion
  if (!silent) {
    loading.value = true
    error.value = ''
    message.value = ''
    serviceStatus.value = 'checking'
  }
  const [healthResult, profileResult] = await Promise.allSettled([
    getBotHealth(),
    fetchBotProfile(props.channel),
  ])
  if (version !== loadVersion) return
  if (healthResult.status === 'fulfilled') {
    channelHealth.value = healthResult.value.channels[props.channel]
    serviceStatus.value = healthResult.value.status === 'ok' ? 'ok' : 'down'
  } else {
    channelHealth.value = null
    serviceStatus.value = 'down'
  }
  if (profileResult.status === 'fulfilled') {
    if (mutationVersion === profileVersion && (!silent || !dirty.value)) {
      applyProfile(profileResult.value)
      error.value = ''
    }
  } else if (!silent) {
    profile.value = null
    error.value =
      profileResult.reason instanceof Error
        ? profileResult.reason.message
        : 'Не удалось загрузить профиль бота'
  }
  if (!silent && version === loadVersion) loading.value = false
}

async function save() {
  if (!dirty.value || !name.value.trim()) return
  busy.value = true
  error.value = ''
  message.value = ''
  profileVersion += 1
  try {
    applyProfile(
      await updateBotProfile(props.channel, {
        name: name.value.trim(),
        description: description.value.trim(),
      }),
    )
    message.value = 'Профиль бота обновлён'
  } catch (e) {
    error.value = e instanceof Error ? e.message : httpErrorMessage(undefined)
  } finally {
    busy.value = false
  }
}

async function uploadAvatar(file: File) {
  profileVersion += 1
  applyProfile(await uploadBotAvatar(props.channel, file))
}

async function removeAvatar() {
  profileVersion += 1
  applyProfile(await deleteBotAvatar(props.channel))
}

onMounted(load)
useAutoRefresh(() => load(true), { intervalMs: 30_000 })
</script>

<template>
  <section class="panel settings-card">
    <header class="section-head">
      <h3>Общая информация</h3>
    </header>

    <p v-if="loading" class="muted">Загрузка...</p>
    <template v-else>
      <div class="bot-summary">
        <div class="bot-summary-item">
          <span class="status-dot" :class="`status-dot-${serviceStatus}`"></span>
          <div>
            <span class="setting-row-title">Аккаунт бота</span>
            <span class="setting-row-hint">{{ account ? `@${account}` : 'Неизвестно' }}</span>
          </div>
        </div>
        <div class="bot-summary-item">
          <span class="status-dot" :class="webhookTone ? `status-dot-${webhookTone}` : ''"></span>
          <div>
            <span class="setting-row-title">Статус вебхука</span>
            <span class="setting-row-hint">{{ webhookStatus }}</span>
            <span v-if="channelHealth?.webhook.last_error" class="field-hint profile-error">
              {{ channelHealth.webhook.last_error }}
            </span>
          </div>
        </div>
      </div>

      <div v-if="profile" class="profile-editor">
        <AvatarEditor
          v-if="canManage"
          variant="avatar"
          accept="image/png,image/jpeg"
          :has-avatar="!!profile.avatar_url"
          :avatar-url="profile.avatar_url"
          :full-name="name"
          :upload="uploadAvatar"
          :remove="removeAvatar"
        />
        <div v-else class="profile-avatar-readonly">
          <img v-if="profile.avatar_url" :src="profile.avatar_url" alt="Аватар бота" />
          <span v-else>{{ name.slice(0, 1).toUpperCase() || '—' }}</span>
        </div>

        <div class="profile-fields">
          <label class="field">
            <span class="field-label">Имя бота</span>
            <input
              v-model="name"
              class="input"
              maxlength="64"
              :disabled="!canManage || busy"
            />
          </label>
          <label class="field">
            <span class="field-label">Описание бота</span>
            <textarea
              v-model="description"
              class="input profile-description"
              :maxlength="channel === 'telegram' ? 512 : 16000"
              :disabled="!canManage || busy"
            ></textarea>
          </label>
          <div v-if="canManage" class="button-row">
            <button
              class="btn btn-primary"
              :disabled="busy || !dirty || !name.trim()"
              @click="save"
            >
              Сохранить профиль
            </button>
          </div>
          <p v-else class="muted">Изменение профиля доступно только с правом управления ботами.</p>
        </div>
      </div>

      <p v-if="error" class="error profile-load-error">
        <span>{{ error }}</span>
        <button v-if="!profile" class="btn btn-secondary btn-sm" type="button" @click="load()">
          Повторить
        </button>
      </p>
      <p v-else-if="message" class="muted">{{ message }}</p>
    </template>
  </section>
</template>

<style scoped>
.bot-summary {
  display: grid;
  gap: 16px;
  margin-bottom: 20px;
}

.profile-load-error {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.bot-summary-item {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.bot-summary-item > div {
  display: grid;
  gap: 2px;
}

.status-dot {
  width: 14px;
  height: 14px;
  margin-top: 3px;
  border-radius: 50%;
  flex-shrink: 0;
  background: var(--muted);
}

.status-dot-ok {
  background: var(--success);
  box-shadow: 0 0 0 4px color-mix(in srgb, var(--success) 25%, transparent);
}

.status-dot-down {
  background: var(--danger);
  box-shadow: 0 0 0 4px color-mix(in srgb, var(--danger) 25%, transparent);
}

.status-dot-checking {
  background: var(--warning);
}

.profile-editor {
  display: grid;
  grid-template-columns: 148px minmax(0, 1fr);
  gap: 22px;
  align-items: start;
}

.profile-fields {
  display: grid;
  gap: 14px;
}

.profile-description {
  min-height: 112px;
  resize: vertical;
}

.profile-avatar-readonly {
  display: grid;
  place-items: center;
  width: 132px;
  height: 132px;
  overflow: hidden;
  border-radius: 50%;
  background: var(--accent-soft);
  color: var(--accent-text);
  font-size: 2rem;
  font-weight: 700;
}

.profile-avatar-readonly img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.profile-error {
  color: var(--danger);
}

@media (max-width: 720px) {
  .profile-editor {
    grid-template-columns: 1fr;
  }
}
</style>
