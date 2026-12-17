import { defineStore } from "pinia"
import { computed, ref } from "vue"
import { fetchAdminUsers, type AdminUser } from "@/api/adminUsers"
import {
  bindConversationStudyGroup,
  createConversation,
  deleteConversation,
  fetchConversations,
  syncConversations,
  updateConversation,
} from "@/api/conversations"
import {
  createEmployee,
  deleteEmployee,
  fetchEmployee,
  fetchEmployees,
  updateEmployee,
  type EmployeeCreatePayload,
  type EmployeeUpdatePayload,
} from "@/api/employees"
import { createRole, deleteRole, fetchRoles, updateRole } from "@/api/roles"
import type { Conversation, Employee, Role } from "@/types"

export const useDirectoryStore = defineStore("directory", () => {
  const employees = ref<Employee[]>([])
  const employeeDetails = ref<Record<number, Employee>>({})
  const employeeTotal = ref(0)
  const employeeSearch = ref("")
  const roles = ref<Role[]>([])
  const conversations = ref<Conversation[]>([])
  const adminUsers = ref<AdminUser[]>([])

  const hasLoadedEmployees = ref(false)
  const hasLoadedRoles = ref(false)
  const hasLoadedConversations = ref(false)
  const hasLoadedAdminUsers = ref(false)
  const lastEmployeeRoleId = ref<number | undefined>(undefined)

  const employeesLoading = ref(false)
  const rolesLoading = ref(false)
  const conversationsLoading = ref(false)
  const adminUsersLoading = ref(false)

  let employeesPromise: Promise<void> | null = null
  let rolesPromise: Promise<void> | null = null
  let conversationsPromise: Promise<void> | null = null
  let adminUsersPromise: Promise<void> | null = null
  const employeeDetailPromises = new Map<number, Promise<Employee>>()

  const employeeMap = computed(() =>
    employees.value.reduce<Record<number, Employee>>((acc, employee) => {
      acc[employee.id] = employee
      return acc
    }, {}),
  )

  async function ensureEmployeesLoaded(force = false, roleId?: number) {
    if (roleId !== lastEmployeeRoleId.value) {
      hasLoadedEmployees.value = false
    }
    if (employeesPromise && !force && roleId === lastEmployeeRoleId.value) return employeesPromise
    if (hasLoadedEmployees.value && !force) return

    const promise = (async () => {
      employeesLoading.value = true
      try {
        const res = await fetchEmployees("", 1000, 0, roleId)
        employees.value = res.data.items
        employeeTotal.value = res.data.total
        hasLoadedEmployees.value = true
        lastEmployeeRoleId.value = roleId
      } finally {
        employeesLoading.value = false
      }
    })()

    employeesPromise = promise
    try {
      await promise
    } finally {
      if (employeesPromise === promise) {
        employeesPromise = null
      }
    }
  }

  async function searchEmployees(search: string) {
    employeeSearch.value = search
  }

  async function ensureEmployeeLoaded(id: number, force = false) {
    if (employeeDetails.value[id] && !force) {
      return employeeDetails.value[id]
    }
    if (employeeDetailPromises.has(id) && !force) {
      return employeeDetailPromises.get(id)!
    }

    const promise = (async () => {
      const res = await fetchEmployee(id)
      employeeDetails.value[id] = res.data
      return res.data
    })()

    employeeDetailPromises.set(id, promise)
    try {
      return await promise
    } finally {
      if (employeeDetailPromises.get(id) === promise) {
        employeeDetailPromises.delete(id)
      }
    }
  }

  async function ensureRolesLoaded(force = false) {
    if (rolesPromise && !force) return rolesPromise
    if (hasLoadedRoles.value && !force) return

    const promise = (async () => {
      rolesLoading.value = true
      try {
        const res = await fetchRoles()
        roles.value = res.data.items
        hasLoadedRoles.value = true
      } finally {
        rolesLoading.value = false
      }
    })()

    rolesPromise = promise
    try {
      await promise
    } finally {
      if (rolesPromise === promise) {
        rolesPromise = null
      }
    }
  }

  async function ensureConversationsLoaded(force = false) {
    if (conversationsPromise && !force) return conversationsPromise
    if (hasLoadedConversations.value && !force) return

    const promise = (async () => {
      conversationsLoading.value = true
      try {
        const res = await fetchConversations()
        conversations.value = res.data.items
        hasLoadedConversations.value = true
      } finally {
        conversationsLoading.value = false
      }
    })()

    conversationsPromise = promise
    try {
      await promise
    } finally {
      if (conversationsPromise === promise) {
        conversationsPromise = null
      }
    }
  }

  async function ensureAdminUsersLoaded(force = false) {
    if (adminUsersPromise && !force) return adminUsersPromise
    if (hasLoadedAdminUsers.value && !force) return

    const promise = (async () => {
      adminUsersLoading.value = true
      try {
        const res = await fetchAdminUsers()
        adminUsers.value = res.items
        hasLoadedAdminUsers.value = true
      } finally {
        adminUsersLoading.value = false
      }
    })()

    adminUsersPromise = promise
    try {
      await promise
    } finally {
      if (adminUsersPromise === promise) {
        adminUsersPromise = null
      }
    }
  }

  async function saveEmployee(id: number | null, payload: EmployeeCreatePayload | EmployeeUpdatePayload) {
    if (id !== null) {
      await updateEmployee(id, payload as EmployeeUpdatePayload)
      delete employeeDetails.value[id]
    } else {
      await createEmployee(payload as EmployeeCreatePayload)
    }
    await ensureEmployeesLoaded(true)
  }

  async function removeEmployee(id: number) {
    await deleteEmployee(id)
    delete employeeDetails.value[id]
    await ensureEmployeesLoaded(true)
  }

  async function saveEmployeeRoles(id: number, roleIds: number[]) {
    await updateEmployee(id, { role_ids: roleIds })
    delete employeeDetails.value[id]
    await Promise.all([ensureEmployeesLoaded(true), ensureEmployeeLoaded(id, true)])
  }

  async function saveRole(id: number | null, name: string) {
    if (id !== null) {
      await updateRole(id, name)
    } else {
      await createRole(name)
    }
    employeeDetails.value = {}
    await ensureRolesLoaded(true)
    if (hasLoadedEmployees.value) {
      await ensureEmployeesLoaded(true)
    }
  }

  async function removeRole(id: number) {
    await deleteRole(id)
    employeeDetails.value = {}
    await ensureRolesLoaded(true)
    if (hasLoadedEmployees.value) {
      await ensureEmployeesLoaded(true)
    }
  }

  async function saveConversation(
    id: number | null,
    payload: { name: string; max_chat_id?: string; study_group_id?: number | null },
  ) {
    if (id !== null) {
      await updateConversation(id, { name: payload.name, max_chat_id: payload.max_chat_id })
      if (payload.study_group_id !== undefined) {
        await bindConversationStudyGroup(id, payload.study_group_id)
      }
    } else {
      await createConversation({
        name: payload.name,
        max_chat_id: payload.max_chat_id || "",
        study_group_id: payload.study_group_id ?? null,
      })
    }
    await ensureConversationsLoaded(true)
  }

  async function removeConversation(id: number) {
    await deleteConversation(id)
    await ensureConversationsLoaded(true)
  }

  async function syncChats() {
    const res = await syncConversations()
    await ensureConversationsLoaded(true)
    return res.data
  }

  async function bindChatStudyGroup(id: number, studyGroupId: number | null) {
    await bindConversationStudyGroup(id, studyGroupId)
    await ensureConversationsLoaded(true)
  }

  return {
    employees,
    employeeDetails,
    employeeTotal,
    employeeSearch,
    roles,
    conversations,
    adminUsers,
    hasLoadedEmployees,
    hasLoadedRoles,
    hasLoadedConversations,
    hasLoadedAdminUsers,
    employeesLoading,
    rolesLoading,
    conversationsLoading,
    adminUsersLoading,
    employeeMap,
    ensureEmployeesLoaded,
    searchEmployees,
    ensureEmployeeLoaded,
    ensureRolesLoaded,
    ensureConversationsLoaded,
    ensureAdminUsersLoaded,
    saveEmployee,
    removeEmployee,
    saveEmployeeRoles,
    saveRole,
    removeRole,
    saveConversation,
    removeConversation,
    syncChats,
    bindChatStudyGroup,
  }
})


