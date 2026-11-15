<script setup>
import { language, t } from './i18n.js'

defineProps({
  text: { type: String, required: true },
  values: { type: Object, default: () => ({}) },
})
</script>

<template>
  <span class="localized-text" :data-alternate="t(text, values, language === 'ru' ? 'en' : 'ru')">
    <span>{{ t(text, values) }}</span>
  </span>
</template>
