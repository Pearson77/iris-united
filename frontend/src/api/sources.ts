import { getJson, postJson } from './client'

export type SourceRecord = {
  id: string
  name: string
  slug: string
  source_url: string
  source_type: string
  competition_id?: string | null
  edu_level?: number | null
  edu_form_id?: number | null
  org_unit_id?: string | null
  enabled: boolean
  sort_order: number
}

export async function listSources(): Promise<SourceRecord[]> {
  return getJson('/api/priem/sources')
}

export async function importLinks(): Promise<{ imported: number; items: Array<{ id: string; name: string; slug: string; source_type: string }> }> {
  return postJson('/api/priem/sources/import-links')
}

export async function testSourceFetch(sourceId: string): Promise<{ error?: string; entrant_count?: number; http_status?: number }> {
  return postJson(`/api/priem/sources/${encodeURIComponent(sourceId)}/test-fetch`)
}
