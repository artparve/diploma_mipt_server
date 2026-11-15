import { language } from './i18n.js'

export async function api(path, { method = 'GET', data } = {}) {
  const options = { method, headers: { Accept: 'application/json' } }
  if (data !== undefined) {
    options.headers['Content-Type'] = 'application/json'
    options.body = JSON.stringify(data)
  }
  const response = await fetch(`/api/v1${path}`, options).catch(() => {
    throw new Error('Не удалось связаться с сервером. Повторите попытку.')
  })
  if (response.status === 204) return null
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    const error = new Error(typeof body?.detail === 'string' ? body.detail : 'Проверьте заполнение полей и попробуйте снова.')
    error.status = response.status
    throw error
  }
  return body
}

export const publication = {
  pending_review: 'На проверке', published: 'Опубликовано', rejected: 'Отклонено', withdrawn: 'Снято',
}

export const evaluation = {
  completed: 'Оценка завершена', abstained: 'Пропуск', data_problem: 'Проблема с данными',
}

export const formatDate = (value) => value ? new Date(value).toLocaleString(language.value) : '—'
