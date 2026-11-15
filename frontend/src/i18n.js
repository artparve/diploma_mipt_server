import { ref, watchEffect } from 'vue'
import { english } from './messages.js'

const preference = 'ccrqs-language'

function storedLanguage() {
  try { return localStorage.getItem(preference) } catch { return null }
}

const requested = new URLSearchParams(location.search).get('lang')
export const language = ref(requested === 'en' || requested === 'ru' ? requested : storedLanguage() === 'en' ? 'en' : 'ru')

export function t(source, values = {}, locale = language.value) {
  if (typeof source !== 'string') return ''
  const message = locale === 'en' && Object.hasOwn(english, source) ? english[source] : source
  return message.replace(/\{(\w+)\}/g, (match, key) => Object.hasOwn(values, key) ? values[key] : match)
}

export function languageUrl(next, hash = location.hash) {
  const url = new URL(location.href)
  url.searchParams.set('lang', next)
  return url.pathname + url.search + hash
}

export function setLanguage(next) {
  language.value = next
  try { localStorage.setItem(preference, next) } catch { /* The URL retains the selection. */ }
  history.replaceState(history.state, '', languageUrl(next))
}

watchEffect(() => {
  document.documentElement.lang = language.value
  document.title = t('CCRQS · Оценка качества код-ревью')
  document.querySelector('meta[name="description"]')?.setAttribute('content', t('CCRQS — исследовательская платформа МФТИ для экспертной оценки автоматизированного ревью Python-кода.'))
})
