import { getJson, postJson } from './client'
import type { DownloadPayload } from '@/utils/downloads'

export interface AcademicMetrics {
  attendance_percent: number | null
  attendance_points: number | null
  average_brs: number | null
  report_date: string
  study_group_id: number
  study_group_title: string
}

export interface AcademicMethodology {
  attendance_percent: string
  attendance_points: string
  average_brs: string
}

export interface AcademicGroupRow {
  profile_id: number
  full_name: string
  metrics: AcademicMetrics | null
  initiative_points: number | null
}

export interface AcademicGroupStatistics {
  items: AcademicGroupRow[]
  report: { report_date: string; source_name: string } | null
  cloud_folder_url: string
  report_folder_url: string
  methodology: AcademicMethodology
}

export interface AcademicStudentStatistics {
  items: AcademicMetrics[]
  initiative_points: number | null
  methodology: AcademicMethodology
}

export function fetchGroupAcademicStatistics(id: number): Promise<AcademicGroupStatistics> {
  return getJson(`/api/users/study-groups/${id}/academic-statistics`)
}

export function exportGroupAcademicReport(id: number): Promise<DownloadPayload> {
  return postJson(`/api/users/study-groups/${id}/academic-report/export`)
}

export function fetchStudentAcademicStatistics(id: number): Promise<AcademicStudentStatistics> {
  return getJson(`/api/users/profiles/${id}/academic-statistics`)
}
