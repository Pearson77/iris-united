import { defineStore } from 'pinia'
import {
  getBotReportRoles,
  getBotSettings,
  updateBotSettings,
  type BotReportRole,
  type BotSettings,
} from '../api/bot'

function defaultSettings(): BotSettings {
  return {
    enabled: true,
    schedule_enabled: false,
    schedule_time: '23:55',
    sync_interval_seconds: null,
    report_format: 'png',
    report_role_ids: [],
    report_on_site_update: true,
    send_on_failed_sync: false,
  }
}

export const useBotStore = defineStore('bot', {
  state: () => ({
    settings: defaultSettings() as BotSettings,
    syncEnabled: false,
    // Каталог ролей системы для выбора получателей отчётов.
    roles: [] as BotReportRole[],
    rolesError: null as string | null,
    loading: false,
    saving: false,
    error: null as string | null,
    actionMessage: null as string | null,
  }),
  actions: {
    async loadSettings() {
      this.loading = true
      this.error = null
      try {
        const result = await getBotSettings()
        this.settings = { ...result.settings }
        this.syncEnabled = result.sync_enabled
      } catch (error) {
        this.error = error instanceof Error ? error.message : 'Не удалось загрузить настройки бота'
      } finally {
        this.loading = false
      }
    },
    // Каталог ролей живёт в users-service, поэтому его недоступность — отдельная
    // ошибка: остальные настройки при ней остаются рабочими.
    async loadRoles() {
      this.rolesError = null
      try {
        const result = await getBotReportRoles()
        this.roles = result.items
      } catch (error) {
        this.rolesError = error instanceof Error ? error.message : 'Не удалось загрузить роли'
      }
    },
    async saveSettings(payload: Partial<BotSettings>) {
      this.saving = true
      this.error = null
      this.actionMessage = null
      try {
        const result = await updateBotSettings(payload)
        this.settings = { ...result.settings }
        this.syncEnabled = result.sync_enabled
        this.actionMessage = 'Настройки сохранены'
      } catch (error) {
        this.error = error instanceof Error ? error.message : 'Не удалось сохранить настройки бота'
      } finally {
        this.saving = false
      }
    },
  },
})
