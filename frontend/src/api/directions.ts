// Academic directions (направления) within a subdivision — users-service.
import { getJson, postJson, putJson } from './client'
import type { DownloadPayload } from '@/utils/downloads'

export interface Direction {
  subdivision_ids?: number[]
  id: number
  name: string
  profile_name: string
  profile_id: number | null
  /** Федеральный шифр направления, напр. «09.03.02». */
  code: string
  group_prefix: string
  slug: string
  subdivision_id: number
  subdivision_name: string | null
}

export interface DirectionPayload {
  name: string
  code?: string
  group_prefix?: string
  subdivision_id: number
  slug?: string
  profile_id?: number | null
}

export async function fetchDirections(subdivisionId?: number): Promise<{ items: Direction[] }> {
  const query = subdivisionId != null ? `?subdivision_id=${subdivisionId}` : ''
  return getJson(`/api/users/directions${query}`)
}

/** Перечень направлений одним XLSX: id видимых строк в порядке таблицы, так
 *  что в файл попадают применённые фильтры и сортировка. */
export async function exportDirections(ids: number[], kind: 'profiles' | 'directions' = 'profiles'): Promise<DownloadPayload> {
  return postJson('/api/users/directions/export', { ids, kind })
}

export async function createDirection(data: DirectionPayload): Promise<Direction> {
  return postJson('/api/users/directions', data)
}

export async function updateDirection(id: number, data: Partial<DirectionPayload>): Promise<Direction> {
  return putJson(`/api/users/directions/${id}`, data)
}

