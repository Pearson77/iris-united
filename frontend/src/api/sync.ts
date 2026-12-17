import { getJson, postJson } from './client'

export type SyncRunAllResponse = {
  queued: boolean
  task_id?: string | null
  requested_at?: string
}

export type SyncRunSourceResponse = {
  snapshot?: {
    total_applications?: number
  }
}

export type SyncStatusResponse = {
  sync_enabled: boolean
  latest_snapshot_at?: string | null
  snapshot_count?: number
}

export async function getSyncStatus(): Promise<SyncStatusResponse> {
  return getJson('/api/priem/sync/status')
}

export async function runAllSyncs(eduLevel?: number): Promise<SyncRunAllResponse> {
  const suffix = eduLevel !== undefined ? `?edu_level=${encodeURIComponent(eduLevel)}` : ''
  return postJson(`/api/priem/sync/run${suffix}`)
}

export async function runSourceSync(sourceId: string): Promise<SyncRunSourceResponse> {
  return postJson(`/api/priem/sync/run/${encodeURIComponent(sourceId)}`)
}
