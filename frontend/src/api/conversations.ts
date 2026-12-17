import type { AxiosResponse } from "axios"
import api from "./httpClient"
import type { Conversation } from "@/types"
import type { DownloadPayload } from "@/utils/downloads"

export interface ConversationsResponse {
  items: Conversation[]
}

export function fetchConversations(): Promise<AxiosResponse<ConversationsResponse>> {
  return api.get("/admin/conversations")
}

// Выгрузка видимых пользователю бесед: название, группа, направление,
// подразделение, число участников. Область та же, что и у списка — сервер
// выгружает ровно то, что человек видит на экране.
export function exportConversations(): Promise<AxiosResponse<DownloadPayload>> {
  return api.post("/admin/conversations/export")
}

export interface ChatSyncResult {
  discovered: number
  updated: number
  left: number
  errors?: number
}

export function createConversation(data: {
  name: string
  max_chat_id: string
  study_group_id?: number | null
}): Promise<AxiosResponse<Conversation>> {
  return api.post("/admin/conversations", data)
}

// Полная сверка всех бесед с MAX. Точечной сверки одного чата в интерфейсе нет:
// расхождения чинятся разом, а не по строке. Эндпоинт `/{id}/refresh` при этом
// живёт — сервис зовёт его сам при создании чата.
export function syncConversations(): Promise<AxiosResponse<ChatSyncResult>> {
  return api.post("/admin/conversations/sync", undefined, { timeout: 180000 })
}

export function bindConversationStudyGroup(
  id: number,
  studyGroupId: number | null,
): Promise<AxiosResponse<Conversation>> {
  return api.put("/admin/conversations/" + id + "/study-group", { study_group_id: studyGroupId })
}

export function updateConversation(
  id: number,
  data: { name?: string; max_chat_id?: string },
): Promise<AxiosResponse<unknown>> {
  return api.put("/admin/conversations/" + id, data)
}

export function deleteConversation(id: number): Promise<AxiosResponse<unknown>> {
  return api.delete("/admin/conversations/" + id)
}
