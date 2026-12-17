<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { getEventParticipantGroupCatalog, patchEventParticipantGroup, type EventParticipant } from '@/api/events'
import { HttpError } from '@/api/errors'
import { useToast } from '@/composables/useToast'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
const props = defineProps<{ eventId: number; participant: EventParticipant; canEdit: boolean; disabled?: boolean }>()
const emit = defineEmits<{ saved: []; saving: [value: boolean] }>()
const toast = useToast()
const open = ref(false), loading = ref(false), saving = ref(false)
const groups = ref<Array<{ id: number; title: string }>>([])
const groupId = ref(''), title = ref(''), fullName = ref('')
const groupOptions = computed<SelectOption<string>[]>(() => [{ value: '', label: 'Указать историческую группу вручную' }, ...groups.value.map(group => ({ value: String(group.id), label: group.title }))])
let request = 0
const label = computed(() => props.participant.group_source === 'profile_current' ? 'Из текущего профиля' : props.participant.group_source === 'manual_event' ? (props.participant.group_source_kind === 'document' ? 'Уточнено по документу' : props.participant.group_source_kind === 'excel' ? 'Уточнено по Excel' : 'Уточнено для мероприятия') : '')
const canUseProfile = computed(() => {
  if (props.participant.group_source === 'manual_event' || props.participant.group_source === 'profile_current') return false
  const raw = (props.participant.source_study_group_title || '').trim()
  return Boolean(!props.participant.source_study_group_id && (['', '—', '-', 'нет данных', 'н/д', 'неизвестно'].includes(raw.toLowerCase()) || /[*_?]/.test(raw)))
})
watch(() => [props.eventId, props.participant.id, props.participant.group_override_version], () => { request++; open.value = false })
async function edit() {
  if (props.disabled || !props.canEdit || !props.participant.group_override_version) return
  const token = ++request, eventId = props.eventId, participantId = props.participant.id
  open.value = true; loading.value = true
  try {
    const response = await getEventParticipantGroupCatalog(eventId)
    if (token !== request || eventId !== props.eventId || participantId !== props.participant.id) return
    groups.value = response.items
    if (props.participant.study_group_id && !groups.value.some(g => g.id === props.participant.study_group_id)) groups.value.push({ id: props.participant.study_group_id, title: props.participant.study_group_title })
    groupId.value = props.participant.study_group_id ? String(props.participant.study_group_id) : ''
    title.value = props.participant.study_group_title || ''
    fullName.value = props.participant.full_name
  } catch (err) { if (token === request) { open.value = false; toast.error(err instanceof HttpError ? err.message : 'Не удалось загрузить группы') } }
  finally { if (token === request) loading.value = false }
}
async function save(mode: 'manual' | 'profile_current' | 'profile_verified' | 'reset') {
  const version = props.participant.group_override_version
  if (!version || saving.value || loading.value) return
  const token = request, eventId = props.eventId, participantId = props.participant.id
  saving.value = true; emit('saving', true)
  try {
    await patchEventParticipantGroup(eventId, participantId, { expected_version: version, mode,
      group_id: groupId.value ? Number(groupId.value) : null, group_title: title.value.trim(), full_name: fullName.value.trim(),
      confirm_same_student: mode === 'profile_verified', source_note: mode === 'profile_verified' ? 'Пользователь подтвердил личность студента и уточнение сведений по текущему профилю' : '' })
    if (token !== request || eventId !== props.eventId || participantId !== props.participant.id) return
    open.value = false; toast.success('ФИО и группа сохранены только для этого мероприятия'); emit('saved')
  } catch (err) { if (token === request) toast.error(err instanceof HttpError ? err.message : 'Не удалось сохранить группу') }
  finally { saving.value = false; emit('saving', false) }
}
</script>

<template>
  <span class="event-group-value">{{ participant.study_group_title || '—' }}</span>
  <small v-if="label" class="event-group-source">{{ label }}</small>
  <small v-if="participant.event_group_status === 'text_only'" class="event-group-source">Группа указана текстом, без привязки к справочнику</small>
  <button v-if="canEdit && participant.group_override_version" type="button" class="btn btn-ghost btn-sm" :disabled="disabled" @click="edit">Уточнить ФИО и группу</button>
  <Teleport to="body">
    <div v-if="open" class="modal-overlay" @click.self="!saving && (open = false)">
      <section class="modal-panel modal-panel-sm" role="dialog" aria-modal="true" aria-label="ФИО и группа участника мероприятия">
        <h3>ФИО и группа участника мероприятия</h3>
        <p>Исходное ФИО: {{ participant.source_full_name || participant.full_name }}</p>
        <p>Уточняется только участие в этом мероприятии. Группа из исходного документа: {{ participant.source_study_group_title || 'не указана' }}.</p>
        <p v-if="loading" role="status">Загружаем группы…</p>
        <form v-else @submit.prevent="save('manual')">
          <label class="field"><span>Полное ФИО в этом мероприятии</span><input v-model="fullName" class="input" maxlength="512" :disabled="saving"></label>
          <div class="field"><span>Учебная группа</span><SelectMenu v-model="groupId" :options="groupOptions" aria-label="Учебная группа" :disabled="saving" /></div>
          <label class="field"><span>Группа вручную</span><input v-model="title" class="input" maxlength="255" :disabled="saving || !!groupId" placeholder="Например, ЭНБО-01-25"></label>
          <p v-if="!groupId" class="event-group-source">Для подтверждения куратору выберите группу из справочника. Произвольное название сохраняется в отчёте без привязки к куратору.</p>
          <div class="event-group-actions">
            <button type="submit" class="btn btn-primary" :disabled="saving || !fullName.trim() || (!groupId && !title.trim() && fullName.trim() === participant.full_name)">Сохранить</button>
            <button v-if="canUseProfile" type="button" class="btn btn-secondary" :disabled="saving" @click="save('profile_current')">Подставить текущую группу профиля</button>
            <button type="button" class="btn btn-secondary" :disabled="saving" @click="save('profile_verified')">Подтверждаю личность: уточнить ФИО и группу по профилю</button>
            <button v-if="label" type="button" class="btn btn-secondary" :disabled="saving" @click="save('reset')">Вернуть исходные данные</button>
            <button type="button" class="btn btn-ghost" :disabled="saving" @click="open = false">Отмена</button>
          </div>
        </form>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.event-group-value { display: block; }
.event-group-source { display: block; color: var(--muted); white-space: normal; }
.event-group-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 16px; }
</style>
