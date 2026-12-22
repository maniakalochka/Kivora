import type { JobStatus } from './types.ts'

export const isActive = (status?: JobStatus) =>
  status === 'queued' || status === 'running' || status === 'retrying'

export const pollInterval = (status: JobStatus | undefined, error: unknown) =>
  !error && isActive(status) ? 4000 : false

export const statusLabels: Record<JobStatus, string> = {
  queued: 'В очереди',
  running: 'Синхронизация',
  retrying: 'Ожидание повтора',
  succeeded: 'Успешно',
  failed: 'Ошибка',
}

export const isUUID = (value: string) => /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(value)

export function githubUrl(value: string) {
  try {
    const url = new URL(value)
    if (
      url.origin === 'https://github.com' &&
      !url.username &&
      !url.password &&
      url.protocol === 'https:'
    )
      return url.href
  } catch {
    /* Render untrusted or invalid URLs as plain text. */
  }
}

export function localDay(value: string, next = false) {
  const date = new Date(value + 'T00:00:00')
  if (next) date.setDate(date.getDate() + 1)
  return date.toISOString()
}

export function changesQuery(repo: string, kind: string, from: string, to: string, page: number) {
  const params = new URLSearchParams({ limit: '25', offset: String(page * 25) })
  if (repo) params.set('repository_id', repo)
  if (kind) params.set('kind', kind)
  if (from) params.set('since', localDay(from))
  if (to) params.set('until', localDay(to, true))
  return params.toString()
}

export function invalidCredentials(email: string, password: string) {
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) return 'Укажите корректный адрес электронной почты.'
  const length = Array.from(password).length
  if (length < 12 || length > 256) return 'Пароль должен содержать от 12 до 256 символов.'
}
