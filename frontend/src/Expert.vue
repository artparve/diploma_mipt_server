<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { t } from './i18n.js'
import { api, evaluation, formatDate } from './api.js'

const task = ref(null)
const history = ref([])
const form = reactive({ status: 'completed', score: null, rationale: '' })
const busy = ref(false)
const error = ref('')
const notice = ref('')
const view = ref('task')
const readOnly = computed(() => !task.value?.available || Boolean(task.value?.submitted_at))

async function action(callback) {
  busy.value = true
  error.value = ''
  notice.value = ''
  try { await callback() } catch (failure) { error.value = failure.message }
  finally { busy.value = false }
}

function show(result) {
  task.value = result
  if (result) Object.assign(form, { status: 'completed', score: null, rationale: '' }, result.data)
  view.value = 'task'
}

async function loadHistory() { history.value = await api('/expert/history') }
onMounted(() => action(loadHistory))

const next = () => action(async () => {
  show(await api('/expert/next', { method: 'POST' }))
  if (!task.value) notice.value = 'Подходящих заданий пока нет.'
  await loadHistory()
})
const openTask = (id) => action(async () => show(await api(`/expert/tasks/${id}`)))
const openHistory = () => action(async () => { await loadHistory(); view.value = 'history' })
const save = (submit) => action(async () => {
  const url = `/expert/tasks/${task.value.id}${submit ? '/submit' : ''}`
  show(await api(url, { method: submit ? 'POST' : 'PUT', data: form }))
  notice.value = submit ? 'Оценка отправлена.' : 'Черновик сохранён.'
  await loadHistory()
})
</script>

<template>
  <section class="dashboard">
    <div class="section-heading"><div><p class="eyebrow">{{ t("Техническая проверка") }}</p><h1 class="page-title">{{ t("Кабинет эксперта") }}</h1></div><button class="button button-primary" :disabled="busy" @click="next">{{ task?.submitted_at ? t('Следующее задание') : t('Начать оценивать') }} <span aria-hidden="true">↗</span></button></div>
    <div class="tabs" :aria-label="t('Разделы кабинета')">
      <button :aria-current="view === 'task' ? 'true' : undefined" @click="view = 'task'">{{ t("Задание") }}</button>
      <button :aria-current="view === 'history' ? 'true' : undefined" :disabled="busy" @click="openHistory">{{ t("История и черновики") }}</button>
    </div>
    <p v-if="error" class="message error" role="alert">{{ t(error) }}</p>
    <p v-if="notice" class="message" role="status">{{ t(notice) }}</p>
    <div v-if="view === 'history'" class="surface panel">
      <h2>{{ t("История и черновики") }}</h2><p v-if="!history.length">{{ t("Оценок и черновиков пока нет.") }}</p>
      <ul class="item-list">
        <li v-for="row in history" :key="row.id">
          <div><strong>{{ t(row.submitted_at ? evaluation[row.data.status] : row.available ? 'Черновик' : 'Задание снято') }}</strong><p>{{ formatDate(row.updated_at) }} · {{ row.rubric_version }}<template v-if="row.data.score !== null && row.data.score !== undefined"> · {{ row.data.score }}/4</template></p></div>
          <button class="button button-quiet" :disabled="busy" @click="openTask(row.id)">{{ row.available && !row.submitted_at ? t('Продолжить') : t('Посмотреть') }}</button>
        </li>
      </ul>
    </div>
    <div v-else-if="!task" class="surface panel">
      <h2>{{ t("Независимая оценка ревью") }}</h2><p>{{ t("Откройте задание, прочитайте исходный код и весь ответ. Поставьте общий балл и кратко обоснуйте его.") }}</p>
    </div>
    <div v-else class="work-grid">
      <div class="surface panel review-content">
        <template v-if="task.packet">
          <h2>{{ t("Исходный код") }}</h2><p v-if="task.packet.allowed_context" class="text-data">{{ task.packet.allowed_context }}</p>
          <div v-for="file in task.packet.source_files" :key="file.path" class="code-block">
            <p>{{ file.path }}</p><pre tabindex="0"><code>{{ file.content }}</code></pre>
          </div>
          <h2>{{ t("Ответ на ревью") }}</h2><p v-if="!task.packet.issues.length">{{ t("Ответ не содержит замечаний.") }}</p>
          <article v-for="(issue, index) in task.packet.issues" :key="index" class="issue">
            <p class="hint">{{ issue.file }} · {{ t('строки') }} {{ issue.line_start }}–{{ issue.line_end }} · {{ issue.category }}</p>
            <p class="text-data">{{ issue.comment }}</p>
            <div v-if="issue.proposed_patch" class="code-block"><p>{{ t("Предложенный патч") }}</p><pre tabindex="0"><code>{{ issue.proposed_patch }}</code></pre></div>
          </article>
        </template>
        <p v-else>{{ t("Задание снято с публикации. Ваши ответы сохранены в истории.") }}</p>
      </div>
      <form class="surface panel form-stack" @submit.prevent="save(true)">
        <div><p class="eyebrow">{{ task.rubric_version }} · {{ t('учебная шкала') }}</p><h2>{{ t(task.rubric.title) }}</h2></div>
        <fieldset class="form-stack" :disabled="readOnly || busy">
          <label>{{ t("Статус") }}<select v-model="form.status" required><option v-for="(label, value) in evaluation" :key="value" :value="value">{{ t(label) }}</option></select></label>
          <fieldset v-if="form.status === 'completed'" class="rating"><legend>{{ t("Оценка") }}</legend>
            <label v-for="(anchor, score) in task.rubric.anchors" :key="score" class="check rating-choice"><input v-model="form.score" type="radio" name="score" :value="score" required><strong>{{ score }}</strong><span>{{ t(anchor) }}</span></label>
          </fieldset>
          <label>{{ t("Обоснование") }}<textarea v-model="form.rationale" rows="4" maxlength="4000" required></textarea></label>
        </fieldset>
        <p v-if="task.submitted_at" class="hint">{{ t('Отправлено') }} {{ formatDate(task.submitted_at) }}</p>
        <div v-if="!readOnly" class="actions">
          <button type="button" class="button button-quiet" :disabled="busy" @click="save(false)">{{ t("Сохранить черновик") }}</button>
          <button class="button button-primary" :disabled="busy">{{ t("Отправить оценку") }}</button>
        </div>
      </form>
    </div>
  </section>
</template>
