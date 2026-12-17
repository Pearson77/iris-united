import type { AxiosResponse } from "axios"
import api from './httpClient'
import type { Role } from '../types'

export interface RolesResponse {
  items: Role[]
}

export function fetchRoles(): Promise<AxiosResponse<RolesResponse>> {
  return api.get('/admin/roles')
}

export function createRole(name: string): Promise<AxiosResponse<Role>> {
  return api.post('/admin/roles', { name })
}

export function updateRole(id: number, name: string): Promise<AxiosResponse<unknown>> {
  return api.put('/admin/roles/' + id, { name })
}

export function deleteRole(id: number): Promise<AxiosResponse<unknown>> {
  return api.delete('/admin/roles/' + id)
}
