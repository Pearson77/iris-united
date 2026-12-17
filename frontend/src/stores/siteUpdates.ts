import { defineStore } from 'pinia'
import { downloadSiteUpdatePng, listSiteUpdates, type SiteUpdateRecord } from '../api/siteUpdates'
import { triggerBase64Download } from '../utils/downloads'

export const useSiteUpdatesStore = defineStore('siteUpdates', {
  state: () => ({
    items: [] as SiteUpdateRecord[],
    loading: false,
    error: null as string | null,
  }),
  actions: {
    async loadUpdates() {
      this.loading = true
      this.error = null
      try {
        this.items = await listSiteUpdates()
      } catch (error) {
        this.error = error instanceof Error ? error.message : 'Не удалось загрузить историю обновлений'
      } finally {
        this.loading = false
      }
    },
    async fetchPng(updateId: number) {
      const payload = await downloadSiteUpdatePng(updateId)
      if (payload.error) {
        throw new Error(payload.error)
      }
      return payload
    },
    async downloadPng(updateId: number) {
      const payload = await this.fetchPng(updateId)
      triggerBase64Download(payload)
      return payload
    },
  },
})
