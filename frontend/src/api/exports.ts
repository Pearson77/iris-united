import { postJson } from './client'

export type ExportFileResponse = {
  report_type: string
  format: string
  file_path: string
  created_at: string
  snapshot_date: string
  file_name: string
  content_base64: string
}

export async function createDailyExport(format = 'xlsx', date?: string, eduLevel?: number): Promise<ExportFileResponse> {
  const params = new URLSearchParams({ format })
  if (date) params.set('date', date)
  if (eduLevel !== undefined) params.set('edu_level', String(eduLevel))
  return postJson(`/api/priem/exports/daily?${params.toString()}`)
}

export async function createPaidDailyExport(format = 'xlsx', date?: string, eduLevel?: number): Promise<ExportFileResponse> {
  const params = new URLSearchParams({ format })
  if (date) params.set('date', date)
  if (eduLevel !== undefined) params.set('edu_level', String(eduLevel))
  return postJson(`/api/priem/exports/paid/daily?${params.toString()}`)
}

export async function createComparisonExport(format = 'xlsx', date?: string, baselineYear?: number): Promise<ExportFileResponse> {
  const params = new URLSearchParams({ format })
  if (date) params.set('date', date)
  if (baselineYear !== undefined) params.set('baseline_year', String(baselineYear))
  return postJson(`/api/priem/exports/comparison?${params.toString()}`)
}

export async function createPaidComparisonExport(format = 'xlsx', date?: string, baselineYear?: number): Promise<ExportFileResponse> {
  const params = new URLSearchParams({ format })
  if (date) params.set('date', date)
  if (baselineYear !== undefined) params.set('baseline_year', String(baselineYear))
  return postJson(`/api/priem/exports/paid/comparison?${params.toString()}`)
}
