<script setup>
import { computed, reactive, ref } from 'vue'
import { api } from './api.js'

const props = defineProps({ mode: { type: String, required: true } })
const emit = defineEmits(['signed-in'])
const form = reactive({ login: '', password: '', new_password: '', experience: null, specialization: '', workplace: '', demo_consent: false })
const busy = ref(false)
const error = ref('')
const title = computed(() => ({ login: 'Вход', register: 'Стать экспертом', password: 'Смена пароля' })[props.mode])

async function submit() {
  const { login, password, new_password, experience, specialization, workplace, demo_consent } = form
  const data = {
    login: { login, password },
    register: { login, password, experience: experience === '' ? null : experience, specialization, workplace, demo_consent },
    password: { current_password: password, new_password },
  }[props.mode]
  error.value = ''
  busy.value = true
  try { emit('signed-in', await api(`/auth/${props.mode}`, { method: 'POST', data })) }
  catch (failure) { error.value = failure.message }
  finally { busy.value = false }
}
</script>

<template>
  <section class="account surface">
    <p class="eyebrow">Кабинет CCRQS</p><h1>{{ title }}</h1>
    <p v-if="mode === 'register'">Сейчас доступна техническая проверка на синтетических заданиях. Для анкеты можно использовать вымышленные сведения.</p>
    <p v-if="mode === 'password'">Задайте новый пароль, чтобы продолжить работу.</p>
    <form class="form-stack" @submit.prevent="submit">
      <label v-if="mode !== 'password'">Логин<input v-model.trim="form.login" autocomplete="username" minlength="3" maxlength="40" pattern="[a-zA-Z0-9_.\-]+" required></label>
      <label>{{ mode === 'password' ? 'Текущий пароль' : 'Пароль' }}<input v-model="form.password" type="password" :autocomplete="mode === 'register' ? 'new-password' : 'current-password'" minlength="10" maxlength="128" required></label>
      <label v-if="mode === 'password'">Новый пароль<input v-model="form.new_password" type="password" autocomplete="new-password" minlength="10" maxlength="128" required></label>
      <fieldset v-if="mode === 'register'" class="form-stack">
        <legend>Об опыте · необязательно</legend>
        <p class="hint">Анкета помогает проверить, какие сведения нужны для описания состава участников.</p>
        <label>Стаж код-ревью, лет<input v-model.number="form.experience" type="number" min="0" max="80"></label>
        <label>Специализация<input v-model.trim="form.specialization" maxlength="160"></label>
        <label>Место работы<input v-model.trim="form.workplace" maxlength="160"></label>
      </fieldset>
      <label v-if="mode === 'register'" class="check"><input v-model="form.demo_consent" type="checkbox" required> Участвую в технической проверке интерфейса.</label>
      <p v-if="error" class="message error" role="alert">{{ error }}</p>
      <button class="button button-primary" :disabled="busy">{{ {login:'Войти', register:'Создать аккаунт', password:'Сохранить пароль'}[mode] }}</button>
    </form>
    <p v-if="mode === 'login'">Впервые здесь? <a href="#register">Стать экспертом</a></p>
    <p v-if="mode === 'register'">Уже есть аккаунт? <a href="#login">Войти</a></p>
  </section>
</template>
