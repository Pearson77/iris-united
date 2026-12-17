import { getJson } from './client'
export interface WorkFolders {
  primary_work_folder_url?: string
  primary_work_folder_role?: 'educational_work_responsible' | 'curator' | ''
  curator_folder_url: string
  curator_folders: Array<{ subdivision_id: number; subdivision_name: string; url: string }>
  educational_work_folders: Array<{ subdivision_id: number; subdivision_name: string; url: string }>
}
export function fetchWorkFolders(profileId: number): Promise<WorkFolders> {
  return getJson(`/api/users/profiles/${profileId}/work-folders`, { skipServerErrorRedirect: true })
}
