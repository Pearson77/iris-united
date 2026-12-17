<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import {
  approveRegistrationRequest,
  rejectRegistrationRequest,
  type RegistrationRequest,
} from '@/api/registrationRequests'
import { fetchStudyGroups, fetchStudyGroupStudents, type StudyGroup } from '@/api/studyGroups'
import { FUNDING_TYPE_OPTIONS } from '@/utils/fundingType'
import { formatDateTime } from '@/utils/datetime'
import Icon from '@/components/Icon.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'

// Решение по заявке из бота.
//
// Всё, что назвал человек, показано рядом с полями: расхождение между «что написал» и
// «что утвердили» — главное, что администратор здесь проверяет. Одобрение создаёт
// профиль студента, поэтому окно не закрывается, пока решение не сохранено.
const props = defineProps<{ open: boolean; request: RegistrationRequest | null }>()

const emit = defineEmits<{
  close: []
  decided: [request: RegistrationRequest, notified: boolean]
}>()

const surname = ref('')
const firstName = ref('')
const patronymic = ref('')
const groupId = ref<number | null>(null)
const fundingType = ref('')
const personalNumber = ref('')
const linkExisting = ref(false)
const profileId = ref<number | null>(null)
const reason = ref('')
const rejecting = ref(false)

const groups = ref<StudyGroup[]>([])
const groupStudents = ref<{ id: number; full_name: string }[]>([])
const busy = ref(false)
const error = ref('')
const modalPanel = ref<HTMLElement | null>(null)

const groupOptions = computed<SelectOption<number | ''>[]>(() => [
  { value: '', label: 'Не выбрана' },
  ...groups.value.map((group) => ({ value: group.id, label: group.title })),
])

const fundingOptions = computed<SelectOption<string>[]>(() =>
  FUNDING_TYPE_OPTIONS.map((option) => ({ value: option.value, label: option.label })),
)

// Кандидаты на привязку — состав выбранной группы: бот промахивается из-за опечатки в
// ФИО, а группу человек называет верно, поэтому искать имеет смысл именно там.
const profileOptions = computed<SelectOption<number | ''>[]>(() => [
  { value: '', label: 'Не выбран' },
  ...groupStudents.value.map((student) => ({ value: student.id, label: student.full_name })),
])

/** Справочник группу не узнал — администратор выбирает её сам. */
const groupUnresolved = computed(
  () => props.request !== null && props.request.study_group_id === null,
)

const canApprove = computed(() => {
  if (busy.value) return false
  if (linkExisting.value) return profileId.value !== null
  return groupId.value !== null && !!surname.value.trim() && !!firstName.value.trim()
})

watch(
  () => props.open,
  async (open) => {
    if (!open || !props.request) return
    const request = props.request
    surname.value = request.surname
    firstName.value = request.first_name
    patronymic.value = request.patronymic
    groupId.value = request.study_group_id
    fundingType.value = ''
    personalNumber.value = ''
    linkExisting.value = false
    profileId.value = null
    reason.value = ''
    rejecting.value = false
    error.value = ''
    await loadGroups()
    await nextTick()
    modalPanel.value?.focus()
  },
  { immediate: true },
)

watch(groupId, async (value) => {
  groupStudents.value = []
  profileId.value = null
  if (value == null) return
  try {
    groupStudents.value = (await fetchStudyGroupStudents(value)).items
  } catch {
    // Состав группы — подсказка, а не условие решения: без неё остаётся создание
    // нового профиля, и ронять из-за этого всё окно незачем.
    groupStudents.value = []
  }
})

async function loadGroups() {
  if (groups.value.length) return
  try {
    groups.value = (await fetchStudyGroups()).items
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось загрузить учебные группы'
  }
}

function close() {
  if (!busy.value) emit('close')
}

async function approve() {
  if (!props.request || !canApprove.value) return
  busy.value = true
  error.value = ''
  try {
    const updated = await approveRegistrationRequest(props.request.id, {
      profile_id: linkExisting.value ? profileId.value : null,
      surname: surname.value.trim(),
      first_name: firstName.value.trim(),
      patronymic: patronymic.value.trim(),
      study_group_id: groupId.value,
      funding_type: fundingType.value,
      personal_number: personalNumber.value.trim(),
    })
    emit('decided', updated, updated.notified)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось одобрить заявку'
  } finally {
    busy.value = false
  }
}

async function reject() {
  if (!props.request) return
  busy.value = true
  error.value = ''
  try {
    const updated = await rejectRegistrationRequest(props.request.id, reason.value.trim())
    emit('decided', updated, updated.notified)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось отклонить заявку'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open && request" class="modal-overlay" @click.self="close" @keydown.esc="close">
      <section
        ref="modalPanel"
        class="modal-panel decision-modal"
        role="dialog"
        aria-modal="true"
        aria-label="Заявка на регистрацию"
        tabindex="-1"
      >
        <header class="decision-modal__head">
          <div>
            <h3 class="modal-title">Заявка на регистрацию</h3>
            <p class="table-note">
              {{ request.claimed_full_name }} · подана {{ formatDateTime(request.created_at) }}
            </p>
          </div>
          <button
            class="icon-btn"
            type="button"
            aria-label="Закрыть"
            :disabled="busy"
            @click="close"
          >
            <Icon name="x" :size="18" />
          </button>
        </header>

        <dl class="decision-modal__claim">
          <div>
            <dt>Назвал себя</dt>
            <dd>{{ request.claimed_full_name }}</dd>
          </div>
          <div>
            <dt>Группа со слов человека</dt>
            <dd>{{ request.group_query || '—' }}</dd>
          </div>
          <div v-if="request.messenger_name">
            <dt>Подпись в мессенджере</dt>
            <dd>{{ request.messenger_name }}</dd>
          </div>
        </dl>

        <p v-if="groupUnresolved" class="decision-modal__warning">
          Такой группы нет в справочнике — выберите её вручную.
        </p>

        <template v-if="!rejecting">
          <label class="field decision-modal__toggle">
            <input v-model="linkExisting" type="checkbox" :disabled="busy" />
            <span>Человек уже есть в системе — привязать к существующему профилю</span>
          </label>

          <div v-if="!linkExisting" class="decision-modal__grid">
            <label class="field">
              <span class="field-label">Фамилия</span>
              <input v-model="surname" class="input" type="text" :disabled="busy" />
            </label>
            <label class="field">
              <span class="field-label">Имя</span>
              <input v-model="firstName" class="input" type="text" :disabled="busy" />
            </label>
            <label class="field">
              <span class="field-label">Отчество</span>
              <input v-model="patronymic" class="input" type="text" :disabled="busy" />
            </label>
          </div>

          <label class="field decision-modal__group">
            <span class="field-label">Учебная группа</span>
            <SelectMenu
              :model-value="groupId ?? ''"
              :options="groupOptions"
              aria-label="Учебная группа"
              placeholder="Не выбрана"
              @update:model-value="(v) => (groupId = v === '' ? null : Number(v))"
            />
          </label>

          <label v-if="linkExisting" class="field decision-modal__group">
            <span class="field-label">Профиль из состава группы</span>
            <SelectMenu
              :model-value="profileId ?? ''"
              :options="profileOptions"
              aria-label="Профиль"
              placeholder="Не выбран"
              @update:model-value="(v) => (profileId = v === '' ? null : Number(v))"
            />
            <span class="table-note">
              Выберите группу, чтобы увидеть её состав. Профиль без привязанного
              мессенджера будет связан с этим аккаунтом.
            </span>
          </label>

          <div v-if="!linkExisting" class="decision-modal__grid">
            <label class="field">
              <span class="field-label">Вид затрат</span>
              <SelectMenu
                v-model="fundingType"
                :options="fundingOptions"
                aria-label="Вид затрат"
              />
            </label>
            <label class="field">
              <span class="field-label">Личный номер</span>
              <input v-model="personalNumber" class="input" type="text" :disabled="busy" />
            </label>
          </div>
        </template>

        <template v-else>
          <label class="field decision-modal__reason">
            <span class="field-label">Причина отказа</span>
            <textarea
              v-model="reason"
              class="input"
              rows="3"
              maxlength="500"
              :disabled="busy"
              placeholder="Например: не нашли вас в списках зачисленных"
            />
            <span class="table-note">
              Причину увидит человек в мессенджере — напишите так, чтобы ему было понятно,
              что делать дальше. Можно оставить пустой.
            </span>
          </label>
        </template>

        <p v-if="error" class="decision-modal__error" role="alert">{{ error }}</p>

        <div class="action-row decision-modal__actions">
          <button class="btn btn-ghost" type="button" :disabled="busy" @click="close">
            Отмена
          </button>
          <button
            v-if="!rejecting"
            class="btn btn-secondary"
            type="button"
            :disabled="busy"
            @click="rejecting = true"
          >
            Отклонить
          </button>
          <button
            v-else
            class="btn btn-secondary"
            type="button"
            :disabled="busy"
            @click="rejecting = false"
          >
            Назад
          </button>
          <button
            v-if="!rejecting"
            class="btn btn-primary"
            type="button"
            :disabled="!canApprove"
            @click="approve"
          >
            {{ busy ? 'Сохраняем…' : 'Одобрить' }}
          </button>
          <button
            v-else
            class="btn btn-primary"
            type="button"
            :disabled="busy"
            @click="reject"
          >
            {{ busy ? 'Сохраняем…' : 'Отклонить заявку' }}
          </button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.decision-modal {
  max-width: 680px;
}
.decision-modal__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}
.decision-modal__claim {
  display: grid;
  gap: 10px;
  margin: 18px 0 0;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-muted);
}
.decision-modal__claim div {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}
.decision-modal__claim dt {
  color: var(--text-muted);
  font-size: 0.86rem;
}
.decision-modal__claim dd {
  margin: 0;
  text-align: right;
}
.decision-modal__warning {
  margin: 12px 0 0;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-muted);
  color: var(--text-muted);
  font-size: 0.88rem;
}
.decision-modal__toggle {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 18px;
}
.decision-modal__grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
  margin-top: 16px;
}
.decision-modal__group,
.decision-modal__reason {
  display: block;
  margin-top: 16px;
}
.decision-modal__error {
  margin: 14px 0 0;
  color: var(--danger);
}
.decision-modal__actions {
  margin-top: 20px;
}
</style>
