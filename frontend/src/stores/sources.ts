import { defineStore } from 'pinia'
import { importLinks, listSources, testSourceFetch, type SourceRecord } from '../api/sources'
import { getSyncStatus, runAllSyncs, runSourceSync, type SyncRunAllResponse, type SyncRunSourceResponse } from '../api/sync'

export const useSourcesStore = defineStore('sources', {
  state: () => ({
    items: [] as SourceRecord[],
    lastImport: null as { imported: number; items: Array<{ id: string; name: string; slug: string; source_type: string }> } | null,
    loading: false,
    error: null as string | null,
    syncEnabled: false,
  }),
  actions: {
    async loadSources() {
      this.loading = true
      this.error = null
      try {
        this.items = await listSources()
      } catch (error) {
        this.error = error instanceof Error ? error.message : 'Не удалось загрузить источники'
      } finally {
        this.loading = false
      }
    },
    async loadSyncStatus() {
      try {
        const status = await getSyncStatus()
        this.syncEnabled = status.sync_enabled
      } catch {
        // При недоступном статусе действуем безопасно: не показываем запускающие
        // внешнее обновление элементы управления.
        this.syncEnabled = false
      }
    },
    async refreshFromLinks() {
      this.loading = true
      this.error = null
      try {
        this.lastImport = await importLinks()
        await this.loadSources()
      } catch (error) {
        this.error = error instanceof Error ? error.message : 'Не удалось импортировать ссылки'
      } finally {
        this.loading = false
      }
    },
    async syncAll(eduLevel?: number): Promise<SyncRunAllResponse> {
      return runAllSyncs(eduLevel)
    },
    async syncOne(sourceId: string): Promise<SyncRunSourceResponse> {
      return runSourceSync(sourceId)
    },
    async testFetch(sourceId: string): Promise<{ error?: string; entrant_count?: number; http_status?: number }> {
      return testSourceFetch(sourceId)
    },
  },
})
