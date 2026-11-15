<script setup>
import { onMounted, reactive, ref } from 'vue'
import { t } from './i18n.js'
import LocalizedText from './LocalizedText.vue'
import { api, formatDate, publication } from './api.js'

const section = ref('queue')
const reviews = ref([])
const users = ref([])
const detail = ref(null)
const status = ref('pending_review')
const offset = ref(0)
const reason = ref('')
const busy = ref(false)
const error = ref('')
const notice = ref('')
const importResult = ref([])
const file = ref(null)
const manual = reactive({ example: '', run: '', result: '', path: '', source: '', context: '', prompt: '', response: '' })

async function action(callback) {
  busy.value = true
  error.value = ''
  notice.value = ''
  try { await callback() } catch (failure) { error.value = failure.message }
  finally { busy.value = false }
}

async function loadReviews() {
  const filter = status.value ? `status=${status.value}&` : ''
  reviews.value = await api(`/admin/reviews?${filter}offset=${offset.value}`)
}

const openSection = (name) => action(async () => {
  detail.value = null
  offset.value = 0
  section.value = name
  if (name === 'queue') await loadReviews()
  if (name === 'users') users.value = await api('/admin/users')
})
onMounted(() => openSection('queue'))

const page = (delta) => action(async () => {
  offset.value += delta
  if (section.value === 'queue') await loadReviews()
  if (section.value === 'users') users.value = await api(`/admin/users?offset=${offset.value}`)
})

async function loadDetail(id) { detail.value = await api(`/admin/reviews/${id}`); reason.value = '' }
const openReview = (id) => action(() => loadDetail(id))
const decide = (nextStatus) => action(async () => {
  if (nextStatus !== 'published' && !reason.value.trim()) throw new Error('Укажите причину решения.')
  const id = detail.value.review_id
  await api(`/admin/reviews/${id}/decision`, { method: 'POST', data: { status: nextStatus, reason: reason.value } })
  await Promise.all([loadDetail(id), loadReviews()])
  notice.value = { text: publication[nextStatus] }
})

const reset = (user) => {
  if (!window.confirm(t('Сбросить пароль для {login}?', { login: user.login }))) return
  action(async () => {
    const result = await api(`/admin/users/${user.id}/reset`, { method: 'POST' })
    notice.value = { text: 'Временный пароль {login} — {password}', values: { login: user.login, password: result.temporary_password } }
    users.value = await api(`/admin/users?offset=${offset.value}`)
  })
}

async function importData(data) {
  importResult.value = await api('/admin/import', { method: 'POST', data })
}

const upload = () => action(async () => {
  if (!file.value) throw new Error('Выберите JSON-файл.')
  if (file.value.size > 8 * 1024 * 1024) throw new Error('Файл превышает 8 МиБ.')
  importResult.value = []
  const content = await file.value.text()
  let data
  try { data = JSON.parse(content) } catch { throw new Error('Некорректный JSON-файл.') }
  await importData(data)
})

const importManual = () => action(async () => {
  importResult.value = []
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(manual.source))
  const sha256 = Array.from(new Uint8Array(bytes), byte => byte.toString(16).padStart(2, '0')).join('')
  let structured = null
  try { structured = JSON.parse(manual.response) } catch { /* Preserve the raw response for manual extraction. */ }
  const hasIssues = Array.isArray(structured?.issues)
  await importData({ schema_version: 'ccrqs-import-v1', items: [{
    example: { external_id: manual.example, source_id: 'manual-ui', language: 'python', allowed_context: manual.context,
      source_files: [{ path: manual.path, content: manual.source, sha256 }] },
    run: { external_id: manual.run, backend: 'manual-ui', synthetic: true },
    review: { external_id: manual.result, raw_response: manual.response, prompt: manual.prompt,
      structured_response: hasIssues ? structured : null,
      status: hasIssues ? (structured.issues.length ? 'awaiting_experts' : 'measured_empty_review') : 'manual_extraction_required' },
  }] })
})

const labels = [['queue', 'Очередь ответов'], ['import', 'Импорт'], ['users', 'Эксперты'], ['export', 'Экспорт']]
const importStatuses = { accepted: 'Принят', already_accepted: 'Уже принят', error: 'Ошибка' }
</script>

<template>
  <section class="dashboard">
    <div class="section-heading"><div><p class="eyebrow"><LocalizedText text="Платформа CCRQS" /></p><h1 class="page-title"><LocalizedText text="Панель администратора" /></h1></div></div>
    <div class="tabs" :aria-label="t('Разделы администрирования')">
      <button v-for="[key, label] in labels" :key="key" :disabled="busy" :aria-current="section === key ? 'true' : undefined" @click="openSection(key)"><LocalizedText :text="label" /></button>
    </div>
    <p v-if="error" class="message error" role="alert"><LocalizedText :text="error" /></p>
    <p v-if="notice" class="message" role="status"><LocalizedText :text="notice.text" :values="notice.values" /></p>
    <template v-if="section === 'queue'">
      <article v-if="detail" class="surface panel form-stack">
        <div class="section-heading"><h2><LocalizedText text="Проверка ответа" /></h2><button class="button button-quiet" @click="detail = null"><LocalizedText text="К очереди" /></button></div>
        <p class="hint text-data">{{ detail.review.external_id }} · <LocalizedText :text="publication[detail.status]" /> · {{ detail.run.model_id || detail.run.backend }}</p>
        <p class="text-data">{{ detail.example.allowed_context }}</p>
        <div v-for="source in detail.example.source_files" :key="source.path" class="code-block"><p>{{ source.path }}</p><pre tabindex="0"><code>{{ source.content }}</code></pre></div>
        <div class="code-block"><p><LocalizedText text="Сырой ответ" /></p><pre tabindex="0"><code>{{ detail.review.raw_response ?? t('Ответ отсутствует') }}</code></pre></div>
        <details><summary><LocalizedText text="Структурированный ответ и проверки" /></summary><pre tabindex="0"><code>{{ JSON.stringify({response: detail.review.structured_response, checks: detail.review.automatic_checks}, null, 2) }}</code></pre></details>
        <label v-if="['pending_review', 'published'].includes(detail.status)"><LocalizedText text="Причина отклонения или снятия" /><textarea v-model="reason" rows="2" maxlength="1000"></textarea></label>
        <div class="actions">
          <template v-if="detail.status === 'pending_review'"><button class="button button-primary" :disabled="busy" @click="decide('published')"><LocalizedText text="Опубликовать" /></button><button class="button" :disabled="busy" @click="decide('rejected')"><LocalizedText text="Отклонить" /></button></template>
          <button v-if="detail.status === 'published'" class="button" :disabled="busy" @click="decide('withdrawn')"><LocalizedText text="Снять с публикации" /></button>
        </div>
        <details><summary><LocalizedText text="История публикации" /> · {{ detail.events.length }}</summary><ul class="plain-list"><li v-for="event in detail.events" :key="event.created_at">{{ formatDate(event.created_at) }} · <LocalizedText :text="publication[event.status]" /> · {{ event.reason }}</li></ul></details>
        <details><summary><LocalizedText text="Оценки и черновики" /> · {{ detail.evaluations.length }}</summary><ul class="plain-list"><li v-for="entry in detail.evaluations" :key="entry.id"><strong>{{ entry.login }}</strong> · <LocalizedText :text="entry.submitted_at ? 'Отправлено' : 'Черновик'" /> · {{ entry.rubric_version }}<pre>{{ JSON.stringify(entry.payload, null, 2) }}</pre></li></ul></details>
      </article>
      <div v-else class="surface panel">
        <label class="filter"><LocalizedText text="Статус" /><select v-model="status" @change="offset = 0; action(loadReviews)"><option value="">{{ t("Все статусы") }}</option><option v-for="(name, key) in publication" :key="key" :value="key">{{ t(name) }}</option></select></label>
        <p v-if="!reviews.length"><LocalizedText text="В этой очереди пока нет ответов." /></p>
        <ul class="item-list"><li v-for="row in reviews" :key="row.review_id"><div><strong>{{ row.external_id }}</strong><p><LocalizedText :text="publication[row.status]" /> · <LocalizedText text="Оценок: {count}" :values="{ count: row.submissions }" /><template v-if="row.model"> · {{ row.model }}</template></p></div><button class="button button-quiet" :disabled="busy" @click="openReview(row.review_id)"><LocalizedText text="Открыть ответ" /></button></li></ul>
        <div class="actions" v-if="offset || reviews.length === 50"><button class="button" :disabled="busy || !offset" @click="page(-50)"><LocalizedText text="Назад" /></button><button class="button" :disabled="busy || reviews.length < 50" @click="page(50)"><LocalizedText text="Далее" /></button></div>
      </div>
    </template>
    <div v-else-if="section === 'import'" class="surface panel form-stack">
      <h2><LocalizedText text="Импорт данных" /></h2>
      <form class="form-stack" @submit.prevent="upload"><label><LocalizedText text="Пакет JSON" /><input type="file" accept=".json,application/json" required @change="file = $event.target.files[0]"></label><button class="button" :disabled="busy"><LocalizedText text="Загрузить пакет" /></button></form>
      <details><summary><LocalizedText text="Ввести учебный ответ вручную" /></summary>
        <form class="form-stack" @submit.prevent="importManual">
          <div class="field-grid"><label><LocalizedText text="ID примера" /><input v-model.trim="manual.example" required></label><label><LocalizedText text="ID прогона" /><input v-model.trim="manual.run" required></label><label><LocalizedText text="ID ответа" /><input v-model.trim="manual.result" required></label><label><LocalizedText text="Путь к файлу" /><input v-model.trim="manual.path" placeholder="src/example.py" required></label></div>
          <label><LocalizedText text="Исходный код" /><textarea v-model="manual.source" rows="4" required></textarea></label>
          <label><LocalizedText text="Допустимый контекст" /><textarea v-model="manual.context" rows="2"></textarea></label>
          <label><LocalizedText text="Запрос к модели" /><textarea v-model="manual.prompt" rows="2"></textarea></label>
          <label><LocalizedText text="Ответ модели" /><textarea v-model="manual.response" rows="5" required></textarea></label>
          <button class="button button-primary" :disabled="busy"><LocalizedText text="Импортировать учебный ответ" /></button>
        </form>
      </details>
      <ul v-if="importResult.length" class="item-list" :aria-label="t('Результаты импорта')"><li v-for="row in importResult" :key="row.index"><div><strong>{{ row.index + 1 }} · <LocalizedText :text="importStatuses[row.status]" /></strong><p>{{ row.external_result_id }} {{ row.detail }}</p></div></li></ul>
    </div>
    <div v-else-if="section === 'users'" class="surface panel">
      <h2><LocalizedText text="Эксперты" /></h2><p v-if="!users.length"><LocalizedText text="Эксперты ещё не зарегистрировались." /></p>
      <ul class="item-list"><li v-for="user in users" :key="user.id"><div><strong>{{ user.login }}</strong><p>{{ t('Стаж: {years}', { years: user.profile.experience ?? '—' }) }} · {{ user.profile.specialization || t('специализация не указана') }} · {{ user.profile.workplace || t('место работы не указано') }}</p></div><button class="button button-quiet" :disabled="busy" @click="reset(user)"><LocalizedText text="Сбросить пароль" /></button></li></ul>
      <div class="actions" v-if="offset || users.length === 50"><button class="button" :disabled="busy || !offset" @click="page(-50)"><LocalizedText text="Назад" /></button><button class="button" :disabled="busy || users.length < 50" @click="page(50)"><LocalizedText text="Далее" /></button></div>
    </div>
    <div v-else class="surface panel"><h2><LocalizedText text="Выгрузка данных" /></h2><p><LocalizedText text="Примеры, прогоны, ответы, анкеты, оценки и история публикации." /></p><div class="actions"><a class="button button-primary" href="/api/v1/admin/export/json" download><LocalizedText text="Скачать JSON" /></a><a class="button" href="/api/v1/admin/export/csv" download><LocalizedText text="Скачать CSV (ZIP)" /></a></div></div>
  </section>
</template>
