import { deleteJson, getJson, postForm, putJson } from './client'
import type { BotChannel } from './webhooks'

export interface BotProfile {
  channel: BotChannel
  account: string
  name: string
  description: string
  avatar_url: string
}

export interface BotProfileUpdate {
  name: string
  description: string
}

export function fetchBotProfile(channel: BotChannel): Promise<BotProfile> {
  return getJson(`/api/bot/profiles/${channel}`, { skipServerErrorRedirect: true })
}

export function updateBotProfile(
  channel: BotChannel,
  payload: BotProfileUpdate,
): Promise<BotProfile> {
  return putJson(`/api/bot/profiles/${channel}`, payload)
}

export function uploadBotAvatar(channel: BotChannel, file: File): Promise<BotProfile> {
  const form = new FormData()
  form.append('file', file)
  return postForm(`/api/bot/profiles/${channel}/avatar`, form)
}

export function deleteBotAvatar(channel: BotChannel): Promise<BotProfile> {
  return deleteJson(`/api/bot/profiles/${channel}/avatar`)
}
