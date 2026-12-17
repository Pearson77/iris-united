<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import {
  createInvites,
  INVITE_SKIP_REASONS,
  INVITE_TTL_DEFAULT,
  INVITE_TTL_OPTIONS,
  type Invite,
  type InviteSkipped,
} from '@/api/invites'
import { copyText } from '@/utils/clipboard'
import { formatDateTime } from '@/utils/datetime'
import { useToast } from '@/composables/useToast'
import Icon from '@/components/Icon.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'

// Массовая выдача ссылок регистрации — всем незарегистрированным студентам группы
// разом. Раздаются они потом поимённо, поэтому результат — список «ФИО — ссылка»,
// который целиком копируется одной кнопкой: по одной их переносить бессмысленно.
const props = defineProps<{
  open: boolean
  groupTitle: string
  /** Кого регистрируем: список уже отфильтрован вызывающим экраном. */
  candidates: Array<{ id: number; full_name: string }>
  /** Сколько человек группы уже привязали бота — им ссылка не нужна. */
  registeredCount: number
}>()

const emit = defineEmits<{ close: [] }>()

const toast = useToast()

const ttl = ref<number>(INVITE_TTL_DEFAULT)
const issuing = ref(false)
const error = ref('')
const issued = ref<Invite[] | null>(null)
const skipped = ref<InviteSkipped[]>([])
const modalPanel = ref<HTMLElement | null>(null)

const ttlOptions = computed<SelectOption<number>[]>(() =>
  INVITE_TTL_OPTIONS.map((option) => ({ value: option.value, label: option.label })),
)

// В Telegram ведёт основная ссылка; MAX идёт запасной, если бот там настроен.
function primaryLink(invite: Invite): string {
  return invite.links.telegram || invite.links.max || ''
}

const clipboardText = computed(() =>
  (issued.value ?? [])
    .map((invite) => `${invite.profile_name} — ${primaryLink(invite)}`)
    .join('\n'),
)

watch(
  () => props.open,
  async (open) => {
    if (!open) return
    ttl.value = INVITE_TTL_DEFAULT
    issued.value = null
    skipped.value = []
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
  if (issuing.value || !props.candidates.length) return
  issuing.value = true
  error.value = ''
  try {
    const result = await createInvites(
      props.candidates.map((c) => c.id),
      ttl.value,
    )
    issued.value = result.items
    skipped.value = result.skipped
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось создать ссылки'
  } finally {
    issuing.value = false
  }
}

async function copyAll() {
  if (await copyText(clipboardText.value)) toast.success('Список скопирован')
  else toast.error('Не удалось скопировать — выделите список вручную')
}

async function copyOne(invite: Invite) {
  if (await copyText(primaryLink(invite))) toast.success('Ссылка скопирована')
  else toast.error('Не удалось скопировать')
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="modal-overlay" @click.self="close" @keydown.esc="close">
      <section
        ref="modalPanel"
        class="modal-panel group-invites"
        role="dialog"
        aria-modal="true"
        aria-label="Ссылки для регистрации группы"
        tabindex="-1"
      >
        <header class="group-invites__head">
          <div>
            <h3 class="modal-title">Ссылки для регистрации</h3>
            <p class="table-note">{{ groupTitle }}</p>
          </div>
          <button class="icon-btn" type="button" aria-label="Закрыть" :disabled="issuing" @click="close">
            <Icon name="x" :size="18" />
          </button>
        </header>

        <template v-if="!issued">
          <p class="group-invites__lead">
            Ссылки получат {{ candidates.length }} студентов, ещё не зарегистрированных в боте.
            <template v-if="registeredCount">
              Остальные {{ registeredCount }} уже привязали бота, и им ссылка не нужна.
            </template>
          </p>
          <p v-if="!candidates.length" class="group-invites__warning">
            Регистрировать некого: все студенты группы уже привязали бота.
          </p>

          <label v-else class="field group-invites__ttl">
            <span class="field-label">Срок действия</span>
            <SelectMenu v-model="ttl" :options="ttlOptions" aria-label="Срок действия ссылок" />
          </label>

          <p v-if="candidates.length" class="table-note">
            Каждая ссылка одноразовая и работает только для того человека, которому выдана.
            Скопировать список можно будет один раз — показать его повторно нельзя.
          </p>
        </template>

        <template v-else>
          <p class="group-invites__lead">
            Создано ссылок: <strong>{{ issued.length }}</strong>.
            <template v-if="issued.length">
              Действуют до {{ formatDateTime(issued[0].expires_at) }}.
            </template>
            Скопируйте список — повторно он не откроется.
          </p>

          <div class="table-shell group-invites__table">
            <table class="data-table">
              <thead>
                <tr>
                  <th>ФИО</th>
                  <th>Ссылка</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="invite in issued" :key="invite.id">
                  <td>{{ invite.profile_name }}</td>
                  <td class="group-invites__url">{{ primaryLink(invite) || invite.token }}</td>
                  <td>
                    <button class="icon-btn" type="button" aria-label="Копировать ссылку" @click="copyOne(invite)">
                      <Icon name="copy" :size="16" />
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <p v-if="skipped.length" class="group-invites__warning">
            Без ссылки остались:
            {{ skipped.map((s) => `${s.full_name || s.profile_id} (${INVITE_SKIP_REASONS[s.reason]})`).join(', ') }}
          </p>
        </template>

        <p v-if="error" class="group-invites__error" role="alert">{{ error }}</p>

        <div class="action-row group-invites__actions">
          <button class="btn btn-ghost" type="button" :disabled="issuing" @click="close">
            {{ issued ? 'Закрыть' : 'Отмена' }}
          </button>
          <button
            v-if="issued"
            class="btn btn-primary"
            type="button"
            :disabled="!issued.length"
            @click="copyAll"
          >
            <Icon name="copy" :size="16" />
            <span>Скопировать список</span>
          </button>
          <button
            v-else
            class="btn btn-primary"
            type="button"
            :disabled="issuing || !candidates.length"
            @click="issue"
          >
            <Icon name="link" :size="16" />
            {{ issuing ? 'Создаём…' : `Создать ${candidates.length} ссылок` }}
          </button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.group-invites {
  max-width: 760px;
}
.group-invites__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}
.group-invites__lead {
  margin: 18px 0 0;
  color: var(--text);
}
.group-invites__warning {
  margin: 14px 0 0;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-muted);
  color: var(--text-muted);
  font-size: 0.88rem;
}
.group-invites__ttl {
  margin: 18px 0 14px;
  max-width: 260px;
}
.group-invites__table {
  margin-top: 14px;
  max-height: 46vh;
  overflow: auto;
}
/* Ссылка длинная и в узкой колонке ломает таблицу: рвём её по любому символу. */
.group-invites__url {
  font-size: 0.82rem;
  color: var(--text-muted);
  word-break: break-all;
}
.group-invites__error {
  margin: 12px 0 0;
  color: var(--danger);
}
.group-invites__actions {
  justify-content: flex-end;
  margin-top: 20px;
}
</style>
