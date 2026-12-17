import { postJson } from './client'
import type { Profile } from './profiles'
import type { StudyGroup } from './studyGroups'
import type { EventActivityRow } from './eventActivity'
export interface CuratorOption<T = number> { id: T; title: string }
export interface CuratorOptions { programs: CuratorOption[]; courses: CuratorOption<string>[]; groups: CuratorOption[]; academic_years: string[] }
export interface CuratorCapabilities { can_view_all_students: boolean; can_view_all_groups: boolean; can_view_scoped_students?: boolean; can_view_scoped_groups?: boolean; students_scope_label?: string; groups_scope_label?: string }
export interface CuratorQuery { scope: 'curated' | 'all'; search: string; program_ids: number[] | null; courses: string[] | null; group_ids: number[] | null; sort: string; order: 'asc' | 'desc'; page: number; page_size: number; academic_year?: string }
export interface CuratorResult<T> { items: T[]; total: number; page: number; page_size: number; options: CuratorOptions; capabilities: CuratorCapabilities }
export function queryCuratorStudents(body: CuratorQuery): Promise<CuratorResult<Profile>> { return postJson('/api/users/profiles/curator/students/query', body, { skipServerErrorRedirect: true }) }
export function queryCuratorWork(body: CuratorQuery): Promise<CuratorResult<EventActivityRow>> { return postJson('/api/users/profiles/curator/work/query', body, { skipServerErrorRedirect: true }) }
export function queryCuratorGroups(body: CuratorQuery): Promise<CuratorResult<StudyGroup>> { return postJson('/api/users/profiles/curator/groups/query', body, { skipServerErrorRedirect: true }) }
