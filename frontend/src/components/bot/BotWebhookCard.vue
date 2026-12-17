<script setup lang="ts">
// Карточка «Вебхук» — одна на оба бота. Отличаются они только адресом по умолчанию и
// формой ответа мессенджера о текущей подписке, поэтому дублировать экран незачем.
//
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '@/stores/auth'
import {
  CHANNEL_LABELS,
  deleteRemoteWebhook,
  fetchRemoteWebhook,
  fetchWebhooks,
  registerWebhook,
  saveWebhook,
  suggestedWebhookUrl,
  telegramUrlWarning,
  type BotChannel,
  type RemoteWebhookState,
  type WebhookConfig,
  type WebhookSubscription,
} from '@/api/webhooks'
import { formatDateTime } from '@/utils/datetime'

const props = defineProps<{ channel: BotChannel }>()

const auth = useAuthStore()
const canManage = computed(() => auth.canManageBots)

const config = ref<WebhookConfig | null>(null)
const remote = ref<RemoteWebhookState | null>(null)
const subscriptions = ref<WebhookSubscription[]>([])
const loading = ref(true)
const remoteLoading = ref(true)
const remoteError = ref('')
const busy = ref(false)
const error = ref('')
const message = ref('')
const showCreate = ref(false)
// Хранилище настроек недоступно: текущие значения читаются из окружения, но создать
// подписку нельзя — об этом честнее сказать до открытия формы.
const storageError = ref('')

// Секрет всегда начинается пустым: сервер его не отдаёт, а пустое поле при создании
// значит «сохранить уже установленный секрет канала».
const url = ref('')
const secret = ref('')

const suggestion = computed(() => suggestedWebhookUrl(props.channel))
const label = computed(() => CHANNEL_LABELS[props.channel])
const urlValid = computed(() => /^https:\/\/\S+$/.test(url.value.trim()))
// Требования Telegram к адресу проверяются заранее: иначе о нарушении узнаёшь только из
// ответа на регистрацию, а он говорит про DNS даже тогда, когда дело в порту.
const urlWarning = computed(() =>
  props.channel === 'telegram' && urlValid.value ? telegramUrlWarning(url.value) : '',
)
const statusText = computed(() => {
  const status = config.value?.last_status
  if (status === 'ok') {
    const at = config.value?.last_registered_at
    return at ? `Зарегистрирован ${formatDateTime(at)}` : 'Зарегистрирован'
  }
  if (status === 'error') return 'Последняя регистрация не удалась'
  return 'Ещё не регистрировался'
})

const statusTone = computed(() => {
  const status = config.value?.last_status
  if (status === 'ok') return 'ok'
  if (status === 'error') return 'down'
  return ''
})

// Telegram отдаёт getWebhookInfo с диагностикой — именно она объясняет «настроен, но
// молчит». У MAX аналога нет, там показываем сам список подписок как есть.
const telegramInfo = computed(() => {
  if (props.channel !== 'telegram' || !remote.value) return null
  return remote.value as {
    url: string
    pending_update_count: number
    last_error_date: string | null
    last_error_message: string
    ip_address: string
  }
})

// getWebhookInfo хранит последнюю ошибку доставки и после восстановления вебхука.
// Активной проблемой она становится только пока Telegram ещё не доставил очередь:
// после успешных повторов pending_update_count обнуляется, а старый текст (например,
// про 504 во время перезапуска) не должен выглядеть как текущая авария.
const telegramDeliveryError = computed(() => {
  const info = telegramInfo.value
  if (!info?.last_error_message || info.pending_update_count <= 0) return ''
  const at = info.last_error_date ? `, ${formatDateTime(info.last_error_date)}` : ''
  return `Ошибка доставки Telegram${at}: ${info.last_error_message}`
})

function activeSubscriptionError(subscription: WebhookSubscription): string {
  if (props.channel === 'telegram' && subscription.pending_update_count <= 0) return ''
  return subscription.last_error
}

function applyConfig(next: WebhookConfig) {
  config.value = next
  url.value = next.url
  secret.value = ''
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await fetchWebhooks()
    storageError.value = res.storage_error || ''
    const found = res.items.find((item) => item.channel === props.channel)
    if (found) applyConfig(found)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось загрузить настройки вебхука'
  } finally {
    loading.value = false
  }
  void loadRemote()
}

async function loadRemote() {
  // Сетевой вызов к мессенджеру: карточка уже отрисована, эта часть догружается.
  remote.value = null
  subscriptions.value = []
  remoteLoading.value = true
  remoteError.value = ''
  try {
    const res = await fetchRemoteWebhook(props.channel)
    remote.value = res.remote
    subscriptions.value = res.subscriptions
  } catch (e) {
    // Недоступность мессенджера — не ошибка страницы: сохранённые настройки видны,
    // а причина всё равно окажется в last_error после следующей регистрации.
    remoteError.value = e instanceof Error ? e.message : 'Не удалось получить подписки'
  } finally {
    remoteLoading.value = false
  }
}

function openCreate() {
  url.value = ''
  secret.value = ''
  error.value = ''
  message.value = ''
  showCreate.value = true
}

function cancelCreate() {
  showCreate.value = false
  if (config.value) applyConfig(config.value)
}

async function createSubscription() {
  if (!urlValid.value) return
  busy.value = true
  error.value = ''
  message.value = ''
  try {
    const saved = await saveWebhook(props.channel, {
      url: url.value.trim(),
      // Пустое поле сохраняет уже установленный секрет канала.
      ...(secret.value ? { secret: secret.value } : {}),
    })
    config.value = saved
    applyConfig(await registerWebhook(props.channel))
    showCreate.value = false
    message.value = `Подписка зарегистрирована в ${label.value}`
    await loadRemote()
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось создать подписку'
  } finally {
    busy.value = false
  }
}

async function removeSubscription(subscription: WebhookSubscription) {
  busy.value = true
  error.value = ''
  message.value = ''
  try {
    const res = await deleteRemoteWebhook(props.channel, subscription.url)
    remote.value = res.remote
    subscriptions.value = res.subscriptions
    message.value = `Подписка удалена из ${label.value}`
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось удалить подписку'
  } finally {
    busy.value = false
  }
}

function useSuggestion() {
  url.value = suggestion.value
}

onMounted(load)
</script>

<template>
  <section class="panel settings-card">
    <header class="settings-card-head">
      <h3>Управление вебхуками</h3>
    </header>

    <p v-if="loading" class="muted">Загрузка...</p>

    <template v-else>
      <p v-if="storageError" class="error wh-storage">
        Настройки только для чтения: {{ storageError }}
      </p>

      <div class="wh-status">
        <span class="status-dot" :class="statusTone ? `status-dot-${statusTone}` : ''"></span>
        <div class="wh-status-text">
          <span class="setting-row-title">{{ statusText }}</span>
          <span v-if="config?.last_error" class="setting-row-hint wh-error">{{ config.last_error }}</span>
          <span v-else-if="telegramInfo" class="setting-row-hint">
            {{ telegramInfo.url || 'В Telegram вебхук не задан' }}
            <template v-if="telegramInfo.url">
              · в очереди {{ telegramInfo.pending_update_count }}
            </template>
          </span>
          <span v-if="telegramDeliveryError" class="setting-row-hint wh-error">
            {{ telegramDeliveryError }}
          </span>
        </div>
      </div>

      <section class="subscriptions-block">
        <div class="subscriptions-head">
          <div>
            <span class="setting-row-title">Текущие подписки</span>
            <span class="setting-row-hint">Фактически зарегистрированы у {{ label }}</span>
          </div>
          <div class="button-row subscriptions-actions">
            <button
              v-if="canManage && !showCreate"
              class="btn btn-secondary btn-sm"
              :disabled="busy || !!storageError"
              @click="openCreate"
            >
              Создать
            </button>
          </div>
        </div>
        <p v-if="remoteLoading" class="muted">Загрузка подписок...</p>
        <p v-else-if="remoteError" class="error">{{ remoteError }}</p>
        <p v-else-if="!subscriptions.length" class="muted">Активных подписок нет.</p>
        <div v-else class="subscription-list">
          <div v-for="subscription in subscriptions" :key="subscription.url" class="subscription-row">
            <div class="subscription-copy">
              <span class="subscription-url">{{ subscription.url }}</span>
              <span class="field-hint">
                {{ subscription.update_types.length ? subscription.update_types.join(', ') : 'Все поддерживаемые события' }}
                <template v-if="subscription.pending_update_count">
                  · в очереди {{ subscription.pending_update_count }}
                </template>
              </span>
              <span v-if="activeSubscriptionError(subscription)" class="field-hint wh-error">
                {{ activeSubscriptionError(subscription) }}
              </span>
            </div>
            <button
              v-if="canManage"
              class="btn btn-ghost btn-sm subscription-delete"
              :disabled="busy"
              @click="removeSubscription(subscription)"
            >
              Удалить
            </button>
          </div>
        </div>
      </section>

      <p v-if="error" class="error">{{ error }}</p>
      <p v-else-if="message" class="muted">{{ message }}</p>

      <section v-if="showCreate" class="create-subscription">
        <h4>Новая подписка</h4>
        <div class="wh-form">
          <label class="field">
            <span class="field-label">Адрес вебхука</span>
            <input
              class="input"
              v-model="url"
              :disabled="busy"
              placeholder="https://example.ru/api/bot/webhook"
            />
            <span v-if="url && !urlValid" class="wh-error field-hint">Адрес должен начинаться с https://</span>
            <span v-else-if="urlWarning" class="wh-error field-hint">{{ urlWarning }}</span>
            <span v-else-if="url.trim() !== suggestion" class="field-hint">
              Подставить адрес, по которому открыта админка —
              <button type="button" class="wh-link" @click="useSuggestion">{{ suggestion }}</button>
            </span>
          </label>

          <label class="field">
            <span class="field-label">Секрет</span>
            <input
              class="input"
              type="password"
              v-model="secret"
              autocomplete="new-password"
              :disabled="busy"
              :placeholder="config?.secret_set ? 'Сохранён — введите новый, чтобы заменить' : 'Не задан'"
            />
            <span class="field-hint">
              Без секрета подпись входящих запросов не проверяется.
            </span>
          </label>
        </div>
        <div class="button-row">
          <button
            class="btn btn-primary"
            :disabled="busy || !urlValid || !!storageError"
            @click="createSubscription"
          >
            Создать подписку
          </button>
          <button class="btn btn-ghost" :disabled="busy" @click="cancelCreate">Отмена</button>
        </div>
      </section>
    </template>
  </section>
</template>

<style scoped>
.settings-card-head {
  margin-bottom: 10px;
}

.settings-card-head h3 {
  margin: 0;
  font-size: 1.1rem;
  color: var(--heading);
}

.wh-status {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  margin-bottom: 16px;
}

.wh-status-text {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.status-dot {
  width: 14px;
  height: 14px;
  border-radius: 50%;
  flex-shrink: 0;
  margin-top: 3px;
  background: var(--muted);
}

/* Статус вебхука — успех/ошибка, а не бренд: индикатор «работает» раньше был
   на --accent и сливался со ссылками и активной навигацией. */
.status-dot-ok {
  background: var(--success);
  box-shadow: 0 0 0 4px color-mix(in srgb, var(--success) 25%, transparent);
}

.status-dot-down {
  background: var(--danger);
  box-shadow: 0 0 0 4px color-mix(in srgb, var(--danger) 25%, transparent);
}

.wh-form {
  display: grid;
  gap: 14px;
  margin-bottom: 12px;
}

.subscriptions-block {
  display: grid;
  gap: 10px;
  margin-bottom: 20px;
  padding-bottom: 20px;
  border-bottom: 1px solid var(--border);
}

.subscriptions-head,
.subscription-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.subscriptions-head > div,
.subscription-copy {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.subscriptions-actions {
  flex-shrink: 0;
}

.subscription-list {
  display: grid;
  gap: 8px;
}

.subscription-row {
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface-muted);
}

.subscription-url {
  overflow-wrap: anywhere;
  font-size: 0.88rem;
  color: var(--heading);
}

.subscription-delete {
  color: var(--danger);
  flex-shrink: 0;
}

.create-subscription {
  display: grid;
  gap: 14px;
  margin-top: 16px;
  padding-top: 20px;
  border-top: 1px solid var(--border);
}

.create-subscription h4 {
  margin: 0;
  color: var(--heading);
  font-size: 1rem;
}

.field-hint {
  font-size: 0.78rem;
  color: var(--muted);
}

.wh-link {
  border: 0;
  background: none;
  padding: 0;
  color: var(--accent);
  cursor: pointer;
  font: inherit;
  text-decoration: underline;
}

.wh-error {
  color: var(--danger);
}

.wh-storage {
  margin: 0 0 14px;
}
</style>
