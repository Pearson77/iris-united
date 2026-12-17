import type { AxiosResponse } from "axios"
import api from './httpClient'
import type { Employee } from '../types'

export interface EmployeesResponse {
  items: Employee[]
  total: number
}

export type EmployeeUpdatePayload = Partial<Employee> & { role_ids?: number[] }
export type EmployeeCreatePayload = {
  full_name: string
  max_user_id: number
  surname?: string
  first_name?: string
  patronymic?: string
  role_ids?: number[]
}

export function fetchEmployees(search = '', limit = 100, offset = 0, role_id?: number): Promise<AxiosResponse<EmployeesResponse>> {
  return api.get('/admin/employees', { params: { role_id, search, limit, offset } })
}

export function fetchEmployee(id: number): Promise<AxiosResponse<Employee>> {
  return api.get('/admin/employees/' + id)
}

export function updateEmployee(id: number, data: EmployeeUpdatePayload): Promise<AxiosResponse<Employee>> {
  return api.put('/admin/employees/' + id, data)
}

export function createEmployee(data: EmployeeCreatePayload): Promise<AxiosResponse<Employee>> {
  return api.post('/admin/employees', data)
}

export function deleteEmployee(id: number): Promise<AxiosResponse<unknown>> {
  return api.delete('/admin/employees/' + id)
}

