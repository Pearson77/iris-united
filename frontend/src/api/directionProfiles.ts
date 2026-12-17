import { getJson } from './client'

export interface DirectionProfile {
  id: number
  source_id: number | null
  name: string
  direction_code: string
  direction_name: string
  education_level_id: number | null
}

export async function fetchDirectionProfiles(): Promise<{ items: DirectionProfile[] }> {
  return getJson('/api/users/direction-profiles')
}
