<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { t } from './i18n.js'
import LocalizedText from './LocalizedText.vue'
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
    <div class="section-heading"><div><p class="eyebrow"><LocalizedText text="Техническая проверка" /></p><h1 class="page-title"><LocalizedText text="Кабинет эксперта" /></h1></div><button class="button button-primary" :disabled="busy" @click="next"><LocalizedText :text="task?.submitted_at ? 'Следующее задание' : 'Начать оценивать'" /> <span aria-hidden="true">↗</span></button></div>
    <div class="tabs" :aria-label="t('Разделы кабинета')">
      <button :aria-current="view === 'task' ? 'true' : undefined" @click="view = 'task'"><LocalizedText text="Задание" /></button>
      <button :aria-current="view === 'history' ? 'true' : undefined" :disabled="busy" @click="openHistory"><LocalizedText text="История и черновики" /></button>
    </div>
    <p v-if="error" class="message error" role="alert"><LocalizedText :text="error" /></p>
    <p v-if="notice" class="message" role="status"><LocalizedText :text="notice" /></p>
    <div v-if="view === 'history'" class="surface panel">
      <h2><LocalizedText text="История и черновики" /></h2><p v-if="!history.length"><LocalizedText text="Оценок и черновиков пока нет." /></p>
      <ul class="item-list">
        <li v-for="row in history" :key="row.id">
          <div><strong><LocalizedText :text="row.submitted_at ? evaluation[row.data.status] : row.available ? 'Черновик' : 'Задание снято'" /></strong><p>{{ formatDate(row.updated_at) }} · {{ row.rubric_version }}<template v-if="row.data.score !== null && row.data.score !== undefined"> · {{ row.data.score }}/4</template></p></div>
          <button class="button button-quiet" :disabled="busy" @click="openTask(row.id)"><LocalizedText :text="row.available && !row.submitted_at ? 'Продолжить' : 'Посмотреть'" /></button>
        </li>
      </ul>
    </div>
    <div v-else-if="!task" class="surface panel">
      <h2><LocalizedText text="Независимая оценка ревью" /></h2><p><LocalizedText text="Откройте задание, прочитайте исходный код и весь ответ. Поставьте общий балл и кратко обоснуйте его." /></p>
    </div>
    <div v-else class="work-grid">
      <div class="surface panel review-content">
        <template v-if="task.packet">
          <h2><LocalizedText text="Исходный код" /></h2><p v-if="task.packet.allowed_context" class="text-data">{{ task.packet.allowed_context }}</p>
          <div v-for="file in task.packet.source_files" :key="file.path" class="code-block">
            <p>{{ file.path }}</p><pre tabindex="0"><code>{{ file.content }}</code></pre>
          </div>
          <h2><LocalizedText text="Ответ на ревью" /></h2><p v-if="!task.packet.issues.length"><LocalizedText text="Ответ не содержит замечаний." /></p>
          <article v-for="(issue, index) in task.packet.issues" :key="index" class="issue">
            <p class="hint">{{ issue.file }} · <LocalizedText text="строки" /> {{ issue.line_start }}–{{ issue.line_end }} · {{ issue.category }}</p>
            <p class="text-data">{{ issue.comment }}</p>
            <div v-if="issue.proposed_patch" class="code-block"><p><LocalizedText text="Предложенный патч" /></p><pre tabindex="0"><code>{{ issue.proposed_patch }}</code></pre></div>
          </article>
        </template>
        <p v-else><LocalizedText text="Задание снято с публикации. Ваши ответы сохранены в истории." /></p>
      </div>
      <form class="surface panel form-stack" @submit.prevent="save(true)">
        <div><p class="eyebrow">{{ task.rubric_version }} · <LocalizedText text="учебная шкала" /></p><h2><LocalizedText :text="task.rubric.title" /></h2></div>
        <fieldset class="form-stack" :disabled="readOnly || busy">
          <label><LocalizedText text="Статус" /><select v-model="form.status" required><option v-for="(label, value) in evaluation" :key="value" :value="value">{{ t(label) }}</option></select></label>
          <fieldset v-if="form.status === 'completed'" class="rating"><legend><LocalizedText text="Оценка" /></legend>
            <label v-for="(anchor, score) in task.rubric.anchors" :key="score" class="check rating-choice"><input v-model="form.score" type="radio" name="score" :value="score" required><strong>{{ score }}</strong><span><LocalizedText :text="anchor" /></span></label>
          </fieldset>
          <label><LocalizedText text="Обоснование" /><textarea v-model="form.rationale" rows="4" maxlength="4000" required></textarea></label>
        </fieldset>
        <p v-if="task.submitted_at" class="hint"><LocalizedText text="Отправлено" /> {{ formatDate(task.submitted_at) }}</p>
        <div v-if="!readOnly" class="actions">
          <button type="button" class="button button-quiet" :disabled="busy" @click="save(false)"><LocalizedText text="Сохранить черновик" /></button>
          <button class="button button-primary" :disabled="busy"><LocalizedText text="Отправить оценку" /></button>
        </div>
      </form>
    </div>
  </section>
</template>
