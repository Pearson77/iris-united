<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useBotStore } from '@/stores/bot'
import { useAuthStore } from '@/stores/auth'
import { useAutoRefresh } from '@/composables/useAutoRefresh'
import Icon from '@/components/Icon.vue'
import PageHeader from '@/components/ui/PageHeader.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import type { BotSettings } from '@/api/bot'

// Настройки приёмной кампании: опрос сайта ПК, отчёты в MAX и их получатели.
// Получатели задаются ролями системы — конкретных людей и их MAX-аккаунты
// разворачивает бэкенд в момент отправки, поэтому новый сотрудник в роли
// начинает получать отчёты без правки этой страницы.
const reportFormatOptions: SelectOption<string>[] = [
  { value: 'png', label: 'PNG — картинка с таблицей' },
  { value: 'xlsx', label: 'XLSX — таблица Excel' },
]

const bot = useBotStore()
const auth = useAuthStore()
const canManage = computed(() => auth.canManageBots)

// Поля, которыми управляет страница. Остальные настройки (белые списки чатов,
// отметка последнего отчёта) остаются на бэкенде нетронутыми: PUT принимает
// частичный payload и сохраняет непереданные поля как есть.
type SettingsForm = Pick<
  BotSettings,
  | 'enabled'
  | 'schedule_enabled'
  | 'schedule_time'
  | 'sync_interval_seconds'
  | 'report_format'
  | 'report_role_ids'
  | 'report_on_site_update'
>

function formFrom(settings: BotSettings): SettingsForm {
  return {
    enabled: settings.enabled,
    schedule_enabled: settings.schedule_enabled,
    schedule_time: settings.schedule_time,
    sync_interval_seconds: settings.sync_interval_seconds,
    report_format: settings.report_format,
    report_role_ids: [...(settings.report_role_ids ?? [])],
    report_on_site_update: settings.report_on_site_update,
  }
}

const form = reactive<SettingsForm>(formFrom(bot.settings))
const baseline = ref(formFrom(bot.settings))

watch(
  () => bot.settings,
  (settings) => {
    const wasDirty = JSON.stringify(form) !== JSON.stringify(baseline.value)
    baseline.value = formFrom(settings)
    if (!wasDirty || bot.saving) Object.assign(form, baseline.value)
  },
  { immediate: true },
)

const dirty = computed(
  () => JSON.stringify(baseline.value) !== JSON.stringify({ ...form }),
)

const selectedRoles = computed(() =>
  bot.roles.filter((role) => form.report_role_ids.includes(role.id)),
)

// Роль могли удалить уже после того, как её выбрали получателем. Показываем её
// отдельно, чтобы выбор не исчезал молча при следующем сохранении.
const missingRoleIds = computed(() =>
  form.report_role_ids.filter((id) => !bot.roles.some((role) => role.id === id)),
)

function isSelected(roleId: number): boolean {
  return form.report_role_ids.includes(roleId)
}

function toggleRole(roleId: number) {
  if (!canManage.value) return
  form.report_role_ids = isSelected(roleId)
    ? form.report_role_ids.filter((id) => id !== roleId)
    : [...form.report_role_ids, roleId]
}

async function reload() {
  await Promise.all([bot.loadSettings(), bot.loadRoles()])
}

async function save() {
  await bot.saveSettings({ ...form, report_role_ids: [...form.report_role_ids] })
}

function reset() {
  Object.assign(form, formFrom(bot.settings))
}

onMounted(reload)
useAutoRefresh(async () => {
  if (!dirty.value && !bot.loading && !bot.saving) await reload()
}, { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <PageHeader
      title="Настройки системы"
      description="Опрос сайта приёмной комиссии, отчёты в MAX и их получатели."
    >
      <template #actions>
        <button
          class="btn btn-primary"
          type="button"
          :disabled="!canManage || bot.saving || bot.loading || !dirty"
          @click="save"
        >
          {{ bot.saving ? 'Сохранение…' : 'Сохранить' }}
        </button>
      </template>
    </PageHeader>

    <p v-if="bot.error" class="error">{{ bot.error }}</p>
    <p v-else-if="bot.actionMessage && !dirty" class="settings-saved">
      <Icon name="check" :size="15" />
      <span>{{ bot.actionMessage }}</span>
    </p>
    <p v-if="!canManage" class="table-note">
      У вас есть доступ на просмотр: изменять настройки может администратор с правом
      управления ботами.
    </p>

    <Skeleton v-if="bot.loading" variant="block" />

    <template v-else>
      <div v-if="dirty" class="settings-dirty">
        <span>Есть несохранённые изменения.</span>
        <button class="btn btn-ghost btn-sm" type="button" @click="reset">Отменить</button>
      </div>

      <!-- Синхронизация -->
      <section class="panel settings-card">
        <div class="settings-copy">
          <h3 class="settings-title">Синхронизация с сайтом приёмной комиссии</h3>
          <p v-if="!bot.syncEnabled" class="table-note">
            Приёмная кампания завершена. Плановые и ручные обновления отключены,
            сохранённая статистика работает в архивном режиме.
          </p>
          <p v-else class="table-note">
            Как часто система опрашивает сайт ПК за новыми срезами. Пусто — интервал из
            настроек сервера.
          </p>
        </div>
        <label v-if="bot.syncEnabled" class="field settings-field">
          <span class="field-label">Интервал синхронизации, сек</span>
          <input
            class="input"
            v-model.number="form.sync_interval_seconds"
            type="number"
            min="60"
            step="60"
            :disabled="!canManage"
            placeholder="по умолчанию из настроек сервера"
          />
        </label>
      </section>

      <!-- Отчёты -->
      <section class="panel settings-card">
        <div class="settings-copy">
          <h3 class="settings-title">Отчёты в MAX</h3>
          <p class="table-note">
            Когда бот отправляет выгрузки в личные сообщения. Общий выключатель гасит и
            отчёты, и ответы на команды бота.
          </p>
        </div>

        <div class="setting-rows">
          <div class="setting-row">
            <div class="setting-row-text">
              <span class="setting-row-title">Бот включён</span>
              <span class="setting-row-hint">
                Обработка команд и отправка любых отчётов.
              </span>
            </div>
            <label class="switch">
              <input v-model="form.enabled" type="checkbox" :disabled="!canManage" />
              <span class="switch-track"></span>
              <span class="switch-thumb"></span>
            </label>
          </div>

          <div class="setting-row">
            <div class="setting-row-text">
              <span class="setting-row-title">Отчёт после обновления сайта</span>
              <span class="setting-row-hint">
                {{ bot.syncEnabled
                  ? 'После изменения цифр на сайте получатели получают новую выгрузку.'
                  : 'При закрытой кампании автоматические отчёты по изменению приостановлены.' }}
              </span>
            </div>
            <label class="switch">
              <input
                v-model="form.report_on_site_update"
                type="checkbox"
                :disabled="!canManage || !bot.syncEnabled"
              />
              <span class="switch-track"></span>
              <span class="switch-thumb"></span>
            </label>
          </div>

          <div class="setting-row">
            <div class="setting-row-text">
              <span class="setting-row-title">Отчёт по расписанию</span>
              <span class="setting-row-hint">
                {{ bot.syncEnabled ? 'Ежедневная выгрузка в указанное время.' : 'При закрытой кампании плановые выгрузки приостановлены.' }}
              </span>
            </div>
            <label class="switch">
              <input
                v-model="form.schedule_enabled"
                type="checkbox"
                :disabled="!canManage || !bot.syncEnabled"
              />
              <span class="switch-track"></span>
              <span class="switch-thumb"></span>
            </label>
          </div>
        </div>

        <div class="settings-grid">
          <label class="field">
            <span class="field-label">Время запуска</span>
            <input
              class="input"
              v-model="form.schedule_time"
              type="time"
              :disabled="!canManage || !bot.syncEnabled || !form.schedule_enabled"
            />
          </label>
          <label class="field">
            <span class="field-label">Формат отчёта по умолчанию</span>
            <SelectMenu
              v-model="form.report_format"
              :options="reportFormatOptions"
              :disabled="!canManage"
              aria-label="Формат отчёта"
            />
          </label>
        </div>
      </section>

      <!-- Получатели -->
      <section class="panel settings-card">
        <div class="settings-copy">
          <h3 class="settings-title">Получатели отчётов</h3>
          <p class="table-note">
            Отчёты уходят в личные сообщения всем пользователям выбранных ролей, у кого
            привязан аккаунт MAX. Список получателей собирается в момент отправки, поэтому
            новый человек в роли начинает получать отчёты сам собой.
          </p>
        </div>

        <p v-if="bot.rolesError" class="error roles-error">
          <span>{{ bot.rolesError }}</span>
          <button class="btn btn-secondary btn-sm" type="button" @click="bot.loadRoles()">
            Повторить
          </button>
        </p>

        <template v-else>
          <div class="roles-summary">
            <template v-if="selectedRoles.length || missingRoleIds.length">
              <div class="chip-list">
                <span v-for="role in selectedRoles" :key="role.id" class="chip">
                  {{ role.name }}
                </span>
                <span v-for="id in missingRoleIds" :key="`missing-${id}`" class="chip chip-muted">
                  Роль #{{ id }} — удалена
                </span>
              </div>
            </template>
            <p v-else class="table-note">
              <Icon name="bell" :size="15" />
              Роли не выбраны — отчёты в личные сообщения не уходят.
            </p>
          </div>

          <div v-if="bot.roles.length" class="roles-grid">
            <label
              v-for="role in bot.roles"
              :key="role.id"
              class="role-option"
              :class="{ 'role-option-active': isSelected(role.id) }"
            >
              <input
                type="checkbox"
                :checked="isSelected(role.id)"
                :disabled="!canManage"
                @change="toggleRole(role.id)"
              />
              <span class="role-name">{{ role.name }}</span>
            </label>
          </div>
          <p v-else class="table-note">Роли системы не найдены.</p>
        </template>
      </section>
    </template>
  </div>
</template>

<style scoped>
.settings-card {
  display: grid;
  gap: 16px;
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

.settings-field {
  max-width: 320px;
}

/* Строки-тумблеры делят одну рамку: разделители рисует .setting-row. */
.setting-rows {
  display: grid;
}

.settings-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.settings-saved {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  color: var(--success);
  font-size: 0.88rem;
}

.settings-dirty {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--accent-ghost);
  color: var(--text);
  font-size: 0.88rem;
}

.roles-error {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.roles-summary .table-note {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.chip-muted {
  background: var(--code-bg);
  color: var(--muted);
}

.roles-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
}

.role-option {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  cursor: pointer;
  transition:
    border-color 0.18s ease,
    background-color 0.18s ease;
}

.role-option:hover {
  border-color: var(--accent);
}

.role-option-active {
  border-color: var(--accent);
  background: var(--accent-ghost);
}

.role-option:has(input:disabled) {
  cursor: default;
  opacity: 0.7;
}

.role-option input[type='checkbox'] {
  width: 18px;
  height: 18px;
  accent-color: var(--accent);
  cursor: pointer;
  flex-shrink: 0;
}

.role-name {
  min-width: 0;
  color: var(--heading);
  font-weight: 600;
  overflow-wrap: anywhere;
}

@media (max-width: 720px) {
  .settings-grid {
    grid-template-columns: 1fr;
  }
}
</style>
