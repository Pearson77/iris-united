<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { confirmExcelRoster, type ExcelRosterPreview, type ExcelRosterDecision } from '@/api/events'
import { HttpError } from '@/api/errors'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
const props = defineProps<{ eventId: number; preview: ExcelRosterPreview | null; departments: Array<{ id: number; name: string; short_name?: string }> }>()
const emit = defineEmits<{ close: []; saved: [] }>()
const decisions = ref<Array<{ row_number: number; choice: string; full_name: string; group_title: string }>>([])
const host = ref(0), saving = ref(false), error = ref('')
let generation = 0
watch(() => [props.preview?.token, props.eventId], () => {
  generation++; error.value = ''; host.value = props.departments.length === 1 ? props.departments[0]!.id : 0
  decisions.value = props.preview?.rows.map(row => ({ row_number: row.row_number, choice: row.suggestion ? `base:${row.suggestion.profile_id}` : '', full_name: row.original_full_name, group_title: row.original_group_title })) || []
}, { immediate: true })
const hostOptions = computed<SelectOption<number>[]>(() => [{ value: 0, label: 'Выберите кафедру' }, ...props.departments.map(unit => ({ value: unit.id, label: unit.short_name || unit.name }))])
type PreviewRow = ExcelRosterPreview['rows'][number]
function choiceOptions(row: PreviewRow): SelectOption<string>[] {
  return [
    { value: '', label: 'Требуется решение' },
    { value: 'original', label: 'Оставить как в Excel, без привязки к студенту' },
    ...row.candidates.map(candidate => ({
      value: `base:${candidate.profile_id}`,
      label: `${candidate.full_name} · ${row.historical_group_priority ? row.original_group_title : (candidate.study_group_title || 'Группа не указана')}${row.historical && !row.historical_group_priority ? ' (текущая группа, требуется явный выбор)' : ''}`,
    })),
    { value: 'manual', label: 'Уточнить ФИО и группу вручную' },
  ]
}
const valid = computed(() => !!host.value && !!decisions.value.length && decisions.value.every(row => !!row.choice && (row.choice !== 'manual' || !!row.full_name.trim())))
function leaveOriginal() { for (const row of decisions.value) if (!row.choice) row.choice = 'original' }
async function save() {
  const preview = props.preview
  if (!preview || !valid.value || saving.value) return
  const current = generation, id = props.eventId
  saving.value = true; error.value = ''
  try {
    const rows: ExcelRosterDecision[] = decisions.value.map(row => row.choice.startsWith('base:') ? { row_number: row.row_number, action: 'base', profile_id: Number(row.choice.slice(5)) } : row.choice === 'manual' ? { row_number: row.row_number, action: 'manual', full_name: row.full_name.trim(), group_title: row.group_title.trim() } : { row_number: row.row_number, action: 'original' })
    await confirmExcelRoster(id, { token: preview.token, expected_version: preview.version, memo_subdivision_id: host.value, rows })
    if (current === generation && id === props.eventId) emit('saved')
  } catch (cause) { if (current === generation) error.value = cause instanceof HttpError ? cause.message : 'Не удалось сохранить проверенный список' }
  finally { saving.value = false }
}
</script>

<template>
  <Teleport to="body"><div v-if="preview" class="modal-overlay" @click.self="!saving && emit('close')">
    <section class="modal-panel excel-roster-dialog" role="dialog" aria-modal="true" aria-label="Проверка Excel перед заполнением СЗ">
      <h3>Проверка Excel перед заполнением СЗ</h3>
      <p>Проверьте ФИО и группы. После сохранения список попадёт в проект Word. Участие подтвердится по отчётному документу.</p>
      <p v-if="preview.rows.some(row => row.historical)">Для прошлых учебных лет сохраняем историческую группу из Excel. Если её нет, текущую группу профиля можно выбрать только явно; она не считается подтверждённой на дату мероприятия.</p>
      <p>Подтверждённый профиль студента включается в СЗ один раз; исходные строки Excel сохраняются.</p>
      <p v-if="!preview.matching_available" role="status">Справочник временно недоступен. Можно оставить исходные строки Excel или уточнить их вручную.</p>
      <div class="field"><span>Кафедра автора СЗ</span><SelectMenu v-model="host" :options="hostOptions" aria-label="Кафедра автора СЗ" :disabled="saving" /></div>
      <button type="button" class="btn btn-secondary btn-sm" :disabled="saving" @click="leaveOriginal">Оставить как в Excel все строки без решения</button>
      <div class="ev-table-wrap"><table class="ev-table"><thead><tr><th>Строка Excel</th><th>Исходные ФИО и группа</th><th>Данные для проекта СЗ</th></tr></thead><tbody>
        <tr v-for="(row,index) in preview.rows" :key="row.row_number"><td>{{ row.row_number }}</td><td>{{ row.original_full_name }}<br>{{ row.original_group_title || 'Группа не указана' }}<small v-if="row.original_group_id">Группа точно найдена в справочнике</small></td><td>
          <SelectMenu v-if="decisions[index]" v-model="decisions[index]!.choice" :options="choiceOptions(row)" :aria-label="`Решение по строке ${row.row_number}`" :disabled="saving" />
          <small v-if="row.temporal_warning" role="status">{{ row.temporal_warning }}</small>
          <small v-if="row.status === 'exact'">ФИО точно сопоставлено с единственным профилем</small><small v-else>Автоматическая привязка не выполнена; подтвердите вариант</small>
          <div v-if="decisions[index]?.choice === 'manual'"><input v-model="decisions[index]!.full_name" class="input" maxlength="512" aria-label="ФИО для проекта СЗ" :disabled="saving"><input v-model="decisions[index]!.group_title" class="input" maxlength="255" aria-label="Группа для проекта СЗ" :disabled="saving"></div>
        </td></tr>
      </tbody></table></div>
      <p v-if="error" role="alert">{{ error }}</p>
      <div class="excel-roster-actions"><button class="btn btn-primary" :disabled="!valid || saving" @click="save">{{ saving ? 'Сохранение…' : 'Сохранить в проект СЗ' }}</button><button class="btn btn-ghost" :disabled="saving" @click="emit('close')">Отмена</button></div>
    </section>
  </div></Teleport>
</template>
<style scoped>
.excel-roster-dialog { width: min(1100px, calc(100vw - 32px)); max-height: 90vh; overflow: auto; }
.excel-roster-actions { display: flex; gap: 8px; margin-top: 16px; }
.excel-roster-dialog small { display: block; white-space: normal; }
</style>
