<script setup lang="ts">
import { RouterLink } from 'vue-router'
import PageHeader from '@/components/ui/PageHeader.vue'
import Icon from '@/components/Icon.vue'
</script>

<template>
  <div class="page">
    <PageHeader title="Мои рассылки" description="Быстрый доступ к разделу рассылок." />
    <section class="panel profile-section">
      <p class="table-note">
        Полный список рассылок с фильтрами и созданием находится в разделе «Коммуникации».
        Персональная фильтрация по автору будет добавлена вместе с серверной поддержкой.
      </p>
      <div class="action-row">
        <RouterLink to="/communications/broadcasts" class="btn btn-primary">
          <Icon name="megaphone" :size="16" />
          <span>Открыть рассылки</span>
        </RouterLink>
        <RouterLink to="/communications/broadcasts/new" class="btn btn-secondary">
          <Icon name="arrow-right" :size="16" />
          <span>Создать рассылку</span>
        </RouterLink>
      </div>
    </section>
  </div>
</template>
