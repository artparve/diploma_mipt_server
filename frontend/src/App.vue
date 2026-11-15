<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { language, languageUrl, setLanguage, t } from './i18n.js'
import { api } from './api.js'
import Account from './Account.vue'
import Expert from './Expert.vue'
import Admin from './Admin.vue'

const user = ref(null)
const stats = ref(null)
const route = ref(location.hash.slice(1) || 'home')
const ready = ref(false)
const navError = ref('')
const allowed = ['home', 'stats', 'login', 'register', 'expert', 'admin', 'password']
const cabinet = computed(() => user.value?.role === 'admin' ? 'admin' : 'expert')
const page = computed(() => {
  const requested = allowed.includes(route.value) ? route.value : 'home'
  if (user.value?.must_change && !['home', 'stats'].includes(requested)) return 'password'
  if (['expert', 'admin', 'password'].includes(requested) && !user.value) return 'login'
  if (['expert', 'admin', 'login', 'register'].includes(requested) && user.value) return cabinet.value
  return requested
})

async function refreshStats() {
  try { stats.value = await api('/stats') } catch { stats.value = null }
}

async function handleRoute() {
  route.value = location.hash.slice(1) || 'home'
  navError.value = ''
  if (['home', 'stats'].includes(route.value)) refreshStats()
  await nextTick()
  document.querySelector('#content')?.focus({ preventScroll: true })
  window.scrollTo(0, 0)
}

function focusContent() { document.querySelector('#content')?.focus() }

function signedIn(account) {
  user.value = account
  location.hash = account.must_change ? 'password' : cabinet.value
}

async function logout() {
  try {
    await api('/auth/logout', { method: 'POST' })
    user.value = null
    location.hash = 'home'
  } catch (error) { navError.value = error.message }
}

onMounted(async () => {
  window.addEventListener('hashchange', handleRoute)
  refreshStats()
  try { user.value = await api('/auth/me') } catch (error) {
    if (error.status !== 401) navError.value = error.message
  } finally { ready.value = true }
})

const metrics = [
  ['examples', 'Примеры кода', 'Уникальные примеры с опубликованным ответом.'],
  ['reviews', 'Ответы моделей', 'Опубликованные ответы на задачи ревью.'],
  ['evaluations', 'Оценки экспертов', 'Отправленные оценки опубликованных ответов.'],
]
</script>

<template>
  <a class="skip-link" href="#content" @click.prevent="focusContent">{{ t("Перейти к содержимому") }}</a>
  <header class="site-header">
    <div class="shell header-inner">
      <a class="brand" href="#home"><i aria-hidden="true"></i>CCRQS</a>
      <nav :aria-label="t('Основная навигация')">
        <a href="#home" :aria-current="page === 'home' ? 'page' : undefined">{{ t("О проекте") }}</a>
        <a href="#stats" :aria-current="page === 'stats' ? 'page' : undefined">{{ t("Статистика") }}</a>
      </nav>
      <div class="header-actions">
        <template v-if="ready && user">
          <a class="button button-quiet" :href="`#${cabinet}`">{{ user.role === 'admin' ? t('Админка') : t('Кабинет') }}</a>
          <button class="button button-quiet" @click="logout">{{ t("Выйти") }}</button>
        </template>
        <template v-else-if="ready">
          <a class="button button-quiet" href="#login">{{ t("Войти") }}</a>
          <a class="button button-small" href="#register">{{ t("Участвовать") }}</a>
        </template>
        <nav class="language-switch" :aria-label="t('Язык интерфейса')">
          <a :href="languageUrl('ru', '#' + route)" lang="ru" aria-label="Русский" :aria-current="language === 'ru' ? 'true' : undefined" @click.exact.prevent="setLanguage('ru')">RU</a>
          <a :href="languageUrl('en', '#' + route)" lang="en" aria-label="English" :aria-current="language === 'en' ? 'true' : undefined" @click.exact.prevent="setLanguage('en')">EN</a>
        </nav>
      </div>
    </div>
  </header>

  <main id="content" tabindex="-1" class="shell">
    <p v-if="navError" role="alert" class="message error">{{ t(navError) }}</p>
    <template v-if="page === 'home' || page === 'stats'">
      <section v-if="page === 'home'" class="hero">
        <div class="hero-copy">
          <p class="eyebrow">{{ t("Исследовательский проект МФТИ") }}</p>
          <h1>{{ t("Как оценить") }}<br><span>{{ t("качество код‑ревью?") }}</span></h1>
          <p class="lead">{{ t("CCRQS — исследование качества автоматизированного ревью Python-кода. Независимые оценки разработчиков помогают проверить, насколько формальный критерий согласуется с экспертным суждением.") }}</p>
          <div class="actions">
            <a class="button button-primary" :href="user ? `#${cabinet}` : '#register'">{{ user ? t('Открыть кабинет') : t('Участвовать как эксперт') }} <span aria-hidden="true">↗</span></a>
            <a class="button button-quiet" href="#stats">{{ t("Смотреть статистику") }} <span aria-hidden="true">↓</span></a>
          </div>
        </div>
        <div class="hero-art" aria-hidden="true"><div class="orbit orbit-a"></div><div class="orbit orbit-b"></div><div class="orbit orbit-c"></div><div class="orbit orbit-d"></div><div class="art-core"></div></div>
      </section>
      <section class="statistics" aria-labelledby="stats-heading">
        <div class="section-heading">
          <h1 v-if="page === 'stats'" id="stats-heading" class="page-title">{{ t("Статистика проекта") }}</h1>
          <h2 v-else id="stats-heading">{{ t("Статистика проекта") }}</h2>
          <p>{{ t("Технический запуск · синтетические задания") }}</p>
        </div>
        <div class="stats-grid">
          <article v-for="[key, title, description] in metrics" :key="key" class="stat-card">
            <strong>{{ stats ? new Intl.NumberFormat(language).format(stats[key]) : '—' }}</strong>
            <h3>{{ t(title) }}</h3><p>{{ t(description) }}</p>
          </article>
        </div>
      </section>
    </template>
    <p v-else-if="!ready" role="status">{{ t("Загрузка…") }}</p>
    <Account v-else-if="['register', 'login', 'password'].includes(page)" :key="page" :mode="page" @signed-in="signedIn" />
    <Expert v-else-if="page === 'expert'" />
    <Admin v-else-if="page === 'admin'" />
  </main>

  <footer class="shell site-footer"><span>{{ t("CCRQS · МФТИ") }}</span><span>{{ t("Экспертная оценка код-ревью") }}</span></footer>
</template>
