/** Server eligibility is authoritative; missing/unlinked groups fail closed. */
export function eligibleBroadcastConversations<T extends { id: number; study_group_id: number | null }>(
  conversations: T[],
  groups: { id: number; broadcast_eligible?: boolean }[],
): T[] {
  const allowed = new Set(groups.filter(group => group.broadcast_eligible === true).map(group => group.id))
  return conversations.filter(chat => chat.study_group_id != null && allowed.has(chat.study_group_id))
}

export function eligibleConversationTargets<T extends { type: string; ids: number[] }>(
  targets: T[], allowed: ReadonlySet<number>,
): T[] {
  return targets.map(target => target.type === 'conversation'
    ? { ...target, ids: target.ids.filter(id => allowed.has(id)) } : target)
    .filter(target => target.type !== 'conversation' || target.ids.length > 0)
}
