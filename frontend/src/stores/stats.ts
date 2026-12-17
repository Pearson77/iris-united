import { defineStore } from 'pinia'
import {
  getComparison,
  getDailyRange,
  getDirectionDetail,
  getFinalPeriodDailyStats,
  getLatestDailyStats,
  getPaidFinalPeriodDailyStats,
  getPaidDailyRange,
  getPaidLatestDailyStats,
  type ComparisonResult,
  type DailySnapshot,
} from '../api/stats'

export const useStatsStore = defineStore('stats', {
  state: () => ({
    latest: null as DailySnapshot | null,
    range: [] as DailySnapshot[],
    finalRange: [] as DailySnapshot[],
    finalRangeTo: null as string | null,
    paidLatest: null as DailySnapshot | null,
    paidRange: [] as DailySnapshot[],
    paidFinalRange: [] as DailySnapshot[],
    paidFinalRangeTo: null as string | null,
    comparison: null as ComparisonResult | null,
    detail: null as { source_id: string; latest: DailySnapshot | null; items: DailySnapshot[] } | null,
    loading: false,
    error: null as string | null,
  }),
  actions: {
    async loadLatest() {
      this.loading = true
      this.error = null
      try {
        const result = await getLatestDailyStats()
        this.latest = result.snapshot
      } catch (error) {
        this.error = error instanceof Error ? error.message : 'Не удалось загрузить статистику'
      } finally {
        this.loading = false
      }
    },
    async loadRange(from?: string, to?: string, eduLevel?: number) {
      this.loading = true
      this.error = null
      try {
        const result = await getDailyRange(from, to, eduLevel)
        this.range = result.items
      } catch (error) {
        this.error = error instanceof Error ? error.message : 'Не удалось загрузить диапазон статистики'
      } finally {
        this.loading = false
      }
    },
    async loadFinalPeriod(eduLevel?: number) {
      this.loading = true
      this.error = null
      try {
        const result = await getFinalPeriodDailyStats(eduLevel)
        this.finalRange = result.items
        this.finalRangeTo = result.to
      } catch (error) {
        this.error = error instanceof Error ? error.message : 'Не удалось загрузить архивную статистику'
      } finally {
        this.loading = false
      }
    },
    async loadPaidLatest() {
      this.loading = true
      this.error = null
      try {
        const result = await getPaidLatestDailyStats()
        this.paidLatest = result.snapshot
      } catch (error) {
        this.error = error instanceof Error ? error.message : 'Не удалось загрузить статистику по платным местам'
      } finally {
        this.loading = false
      }
    },
    async loadPaidRange(from?: string, to?: string, eduLevel?: number) {
      this.loading = true
      this.error = null
      try {
        const result = await getPaidDailyRange(from, to, eduLevel)
        this.paidRange = result.items
      } catch (error) {
        this.error = error instanceof Error ? error.message : 'Не удалось загрузить диапазон статистики по платным местам'
      } finally {
        this.loading = false
      }
    },
    async loadPaidFinalPeriod(eduLevel?: number) {
      this.loading = true
      this.error = null
      try {
        const result = await getPaidFinalPeriodDailyStats(eduLevel)
        this.paidFinalRange = result.items
        this.paidFinalRangeTo = result.to
      } catch (error) {
        this.error = error instanceof Error ? error.message : 'Не удалось загрузить архивную статистику по платным местам'
      } finally {
        this.loading = false
      }
    },
    async loadComparison(date?: string, baselineYear?: number) {
      this.loading = true
      this.error = null
      try {
        this.comparison = await getComparison(date, baselineYear)
      } catch (error) {
        this.error = error instanceof Error ? error.message : 'Не удалось загрузить сравнение'
      } finally {
        this.loading = false
      }
    },
    async loadDetail(sourceId: string) {
      this.loading = true
      this.error = null
      try {
        this.detail = await getDirectionDetail(sourceId)
      } catch (error) {
        this.error = error instanceof Error ? error.message : 'Не удалось загрузить детали направления'
      } finally {
        this.loading = false
      }
    },
  },
})
