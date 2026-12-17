<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import {
  createInvite,
  INVITE_TTL_DEFAULT,
  INVITE_TTL_OPTIONS,
  type Invite,
} from '@/api/invites'
import { copyText } from '@/utils/clipboard'
import { formatDateTime } from '@/utils/datetime'
import { useToast } from '@/composables/useToast'
import Icon from '@/components/Icon.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'

// Выдача одноразовой ссылки регистрации одному человеку.
//
// Ссылка показывается ровно здесь и один раз: в базе лежит только хеш токена, и
// «посмотреть выданную» нельзя — можно выдать новую, которая погасит прежнюю.
// Поэтому окно не закрывается само после выдачи и настойчиво предлагает скопировать.
const props = defineProps<{
  open: boolean
  profileId: number
  profileName: string
  /** Привязан ли уже мессенджер — предупреждаем, что ссылка сработает не везде. */
  boundTelegram?: boolean
  boundMax?: boolean
}>()

const emit = defineEmits<{ close: [] }>()

const toast = useToast()

const ttl = ref<number>(INVITE_TTL_DEFAULT)
const issuing = ref(false)
const error = ref('')
const invite = ref<Invite | null>(null)
const modalPanel = ref<HTMLElement | null>(null)

const ttlOptions = computed<SelectOption<number>[]>(() =>
  INVITE_TTL_OPTIONS.map((option) => ({ value: option.value, label: option.label })),
)

// Каналы показываем в порядке «сначала Telegram»: ссылку чаще всего шлют туда.
const channelLabels: Record<string, string> = { telegram: 'Telegram', max: 'MAX' }
const links = computed(() =>
  (['telegram', 'max'] as const)
    .map((channel) => ({ channel, label: channelLabels[channel], url: invite.value?.links[channel] ?? '' }))
    .filter((item) => item.url),
)

const boundNote = computed(() => {
  const bound = [props.boundTelegram ? 'Telegram' : null, props.boundMax ? 'MAX' : null].filter(Boolean)
  if (!bound.length) return ''
  return `У профиля уже привязан ${bound.join(' и ')} — в этом мессенджере ссылка не сработает.`
})

watch(
  () => props.open,
  async (open) => {
    if (!open) return
    ttl.value = INVITE_TTL_DEFAULT
    invite.value = null
    error.value = ''
    await nextTick()
    modalPanel.value?.focus()
  },
  { immediate: true },
)

function close() {
  if (!issuing.value) emit('close')
}

async function issue() {
  if (issuing.value) return
  issuing.value = true
  error.value = ''
  try {
    invite.value = await createInvite(props.profileId, ttl.value)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось создать ссылку'
  } finally {
    issuing.value = false
  }
}

async function copy(url: string) {
  if (await copyText(url)) toast.success('Ссылка скопирована')
  else toast.error('Не удалось скопировать — выделите ссылку вручную')
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="modal-overlay" @click.self="close" @keydown.esc="close">
      <section
        ref="modalPanel"
        class="modal-panel invite-modal"
        role="dialog"
        aria-modal="true"
        aria-label="Ссылка для регистрации"
        tabindex="-1"
      >
        <header class="invite-modal__head">
          <div>
            <h3 class="modal-title">Ссылка для регистрации</h3>
            <p class="table-note">{{ profileName }}</p>
          </div>
          <button class="icon-btn" type="button" aria-label="Закрыть" :disabled="issuing" @click="close">
            <Icon name="x" :size="18" />
          </button>
        </header>

        <template v-if="!invite">
          <p class="invite-modal__lead">
            По ссылке человек попадёт в бота и будет зарегистрирован сразу, без ввода ФИО.
            Ссылка одноразовая: после первого перехода она перестаёт работать.
          </p>
          <p v-if="boundNote" class="invite-modal__warning">{{ boundNote }}</p>

          <label class="field invite-modal__ttl">
            <span class="field-label">Срок действия</span>
            <SelectMenu v-model="ttl" :options="ttlOptions" aria-label="Срок действия ссылки" />
          </label>

          <p class="table-note">
            Прежняя действующая ссылка этого человека, если она была, перестанет работать.
          </p>
        </template>

        <template v-else>
          <p class="invite-modal__lead">
            Ссылка создана и действует до <strong>{{ formatDateTime(invite.expires_at) }}</strong>.
            Скопируйте её сейчас — показать повторно нельзя.
          </p>
          <div v-for="item in links" :key="item.channel" class="invite-modal__link">
            <span class="field-label">{{ item.label }}</span>
            <div class="invite-modal__link-row">
              <input class="input" type="text" readonly :value="item.url" @focus="($event.target as HTMLInputElement).select()" />
              <button class="btn btn-secondary" type="button" @click="copy(item.url)">
                <Icon name="copy" :size="16" />
                <span>Копировать</span>
              </button>
            </div>
          </div>
          <p v-if="!links.length" class="invite-modal__warning">
            Имя бота не настроено, поэтому ссылку собрать не из чего. Токен: {{ invite.token }}
          </p>
        </template>

        <p v-if="error" class="invite-modal__error" role="alert">{{ error }}</p>

        <div class="action-row invite-modal__actions">
          <button class="btn btn-ghost" type="button" :disabled="issuing" @click="close">
            {{ invite ? 'Закрыть' : 'Отмена' }}
          </button>
          <button v-if="!invite" class="btn btn-primary" type="button" :disabled="issuing" @click="issue">
            <Icon name="link" :size="16" />
            {{ issuing ? 'Создаём…' : 'Создать ссылку' }}
          </button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.invite-modal {
  max-width: 620px;
}
.invite-modal__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}
.invite-modal__lead {
  margin: 18px 0 0;
  color: var(--text);
}
.invite-modal__warning {
  margin: 12px 0 0;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-muted);
  color: var(--text-muted);
  font-size: 0.88rem;
}
.invite-modal__ttl {
  margin-top: 18px;
  max-width: 260px;
}
.invite-modal__link {
  margin-top: 16px;
}
.invite-modal__link-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
}
.invite-modal__link-row .input {
  flex: 1;
  min-width: 0;
}
.invite-modal__error {
  margin: 12px 0 0;
  color: var(--danger);
}
.invite-modal__actions {
  justify-content: flex-end;
  margin-top: 22px;
}
@media (max-width: 620px) {
  .invite-modal__link-row {
    flex-wrap: wrap;
  }
}
</style>
