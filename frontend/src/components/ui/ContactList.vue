<script setup lang="ts">
import { computed } from 'vue'
import type { ProfileContact } from '@/api/profiles'
import type { ContactType } from '@/api/profiles'
import { CONTACT_GROUP_LABELS, CONTACT_TYPE_ICONS, contactHref, contactsByType, isWorkEmail } from '@/utils/contacts'
import Icon from '@/components/Icon.vue'

// Отображение всех поддерживаемых контактов отдельными группами.
const props = withDefaults(
  defineProps<{
    contacts: ProfileContact[]
    emptyText?: string
  }>(),
  { emptyText: 'Контактные данные не указаны.' },
)

const typeOrder: ContactType[] = ['phone', 'telegram', 'vk']
const groups = computed(() => [
  { key: 'work-email', type: 'email' as ContactType, label: 'Рабочая почта', contacts: contactsByType(props.contacts, 'email').filter(isWorkEmail) },
  { key: 'personal-email', type: 'email' as ContactType, label: 'Личная почта', contacts: contactsByType(props.contacts, 'email').filter((c) => !isWorkEmail(c)) },
  ...typeOrder.map((type) => ({ key: type, type, label: CONTACT_GROUP_LABELS[type], contacts: contactsByType(props.contacts, type) }))]
  .filter((group) => group.contacts.length > 0))
const isEmpty = computed(() => props.contacts.length === 0)
</script>

<template>
  <p v-if="isEmpty" class="table-note">{{ emptyText }}</p>
  <div v-else class="contact-groups">
    <div v-for="group in groups" :key="group.key" class="contact-group">
      <span class="contact-group-label">{{ group.label }}</span>
      <ul class="contact-list">
        <li v-for="c in group.contacts" :key="c.id" class="contact-item">
          <Icon :name="CONTACT_TYPE_ICONS[group.type]" :size="16" />
          <a
            :href="contactHref(c)"
            class="contact-link"
            :target="group.type === 'telegram' || group.type === 'vk' ? '_blank' : undefined"
            :rel="group.type === 'telegram' || group.type === 'vk' ? 'noopener noreferrer' : undefined"
          >{{ c.value }}</a>
        </li>
      </ul>
    </div>
  </div>
</template>

<style scoped>
.contact-groups {
  display: grid;
  gap: 16px;
}
.contact-group {
  display: grid;
  gap: 6px;
}
.contact-group-label {
  font-size: 12px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--text-muted);
}
.contact-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 6px;
}
.contact-item {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-muted);
}
.contact-link {
  color: var(--text);
  text-decoration: none;
}
.contact-link:hover {
  color: var(--accent-text);
  text-decoration: underline;
}
</style>
