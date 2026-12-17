import { getJson } from './client'

export type SiteUpdateSource = {
  id: string
  name: string
}

export type SiteUpdateRecord = {
  id: number
  detected_at: string
  source_updated_at: string | null
  snapshot_date: string | null
  changed_sources: SiteUpdateSource[]
  file_name: string
  max_notification?: {
    sent: boolean
    stub?: boolean
    chat_id?: string
  }
}

export type SiteUpdateDownload = {
  id: number
  file_name: string
  format: string
  content_base64: string
  error?: string
}

export async function listSiteUpdates(): Promise<SiteUpdateRecord[]> {
  return getJson('/api/priem/site-updates')
}

export async function downloadSiteUpdatePng(updateId: number): Promise<SiteUpdateDownload> {
  return getJson(`/api/priem/site-updates/${updateId}/download`)
}
