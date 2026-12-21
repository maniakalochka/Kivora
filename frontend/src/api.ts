import { MutationCache, QueryCache, QueryClient, useQuery } from '@tanstack/react-query'
import type { User } from './types'

const details = new Map(
  Object.entries({
    'Invalid credentials': 'Неверная почта или пароль.',
    'Email already registered': 'Этот адрес уже зарегистрирован. Войдите в свой аккаунт.',
    'User not found': 'Пользователь с таким UUID не зарегистрирован.',
    'Already a member': 'Пользователь уже состоит в пространстве.',
    'Member not found': 'Участник уже удалён или недоступен.',
    'Workspace owner required': 'Для этого действия нужны права владельца.',
    'Active repository not found': 'Репозиторий недоступен. Обновите список репозиториев.',
    'Repository not in authorized selection':
      'Репозиторий недоступен или каталог истёк. Авторизуйтесь в GitHub заново.',
    'Selection expired or revoked': 'Срок действия каталога истёк. Повторите авторизацию в GitHub.',
    app_not_configured: 'GitHub App не настроен. Попросите администратора сервера настроить интеграцию.',
    invalid_app_key: 'Сервер не смог прочитать ключ GitHub App. Обратитесь к администратору.',
    authorization_failed: 'Не удалось подтвердить доступ. Повторите авторизацию в GitHub.',
    access_denied: 'GitHub отказал в доступе. Проверьте права установки и повторите авторизацию.',
    access_revoked: 'Доступ к репозиторию отозван.',
    rate_limited: 'Превышен лимит запросов GitHub. Повторите позже.',
    network_error: 'Сервер не смог связаться с GitHub.',
    lease_expired: 'Время выполнения задания истекло.',
    incomplete_response: 'GitHub вернул неполные данные.',
  }),
)

export const jobError = (code: string) => details.get(code) ?? code
const statuses: Record<number, string> = {
  400: 'Проверьте параметры запроса.',
  401: 'Сессия истекла. Войдите снова.',
  403: 'Недостаточно прав для этого действия.',
  404: 'Ресурс не найден или у вас больше нет доступа.',
  409: 'Данные уже изменились. Обновите страницу.',
  422: 'Проверьте введённые данные.',
  429: 'Слишком много запросов. Попробуйте позже.',
  502: 'Не удалось связаться с GitHub. Повторите позже.',
  503: 'Сервис временно недоступен.',
}

export class ApiError extends Error {
  readonly status: number
  constructor(status: number, detail?: unknown) {
    let message = statuses[status] ?? 'Ошибка сервера. Попробуйте ещё раз.'
    if (typeof detail === 'string') message = details.get(detail) ?? message
    if (Array.isArray(detail)) {
      const fields: Record<string, string> = {
        email: 'Укажите корректный адрес электронной почты.',
        password: 'Пароль должен содержать от 12 до 256 символов.',
        name: 'Название должно содержать от 1 до 150 символов.',
        user_id: 'Укажите корректный UUID пользователя.',
      }
      message = fields[detail[0]?.loc?.at(-1)] ?? message
    }
    super(message)
    this.status = status
  }
}

export async function request<T>(
  path: string,
  method: 'GET' | 'POST' | 'DELETE' = 'GET',
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const headers = new Headers({ Accept: 'application/json' })
  if (method !== 'GET') headers.set('X-Kivora', '1')
  if (body !== undefined) headers.set('Content-Type', 'application/json')
  try {
    const response = await fetch(path, {
      method,
      credentials: 'same-origin',
      headers,
      signal,
      body: JSON.stringify(body),
    })
    if (!response.ok) {
      const error = await response.json().catch(() => null)
      throw new ApiError(response.status, error?.detail)
    }
    if (response.status === 204) return undefined as T
    return await response.json()
  } catch (error) {
    if (error instanceof ApiError || signal?.aborted) throw error
    throw new Error('Сервер Kivora недоступен. Проверьте подключение и повторите запрос.')
  }
}

export const me = '/auth/me'

function onError(error: Error) {
  if (error instanceof ApiError && error.status === 401 && client.getQueryData([me])) {
    endSession()
    window.dispatchEvent(new Event('kivora:expired'))
  }
}

export const client = new QueryClient({
  queryCache: new QueryCache({ onError }),
  mutationCache: new MutationCache({ onError }),
  defaultOptions: {
    queries: { retry: false, networkMode: 'always', staleTime: 0 },
    mutations: { retry: false, networkMode: 'always', gcTime: 0 },
  },
})

export function endSession() {
  client.cancelQueries()
  client.setQueryData([me], null)
  clearPrivateData()
}

function clearPrivateData() {
  client.removeQueries({ predicate: (q) => q.queryKey[0] !== me })
  sessionStorage.removeItem('kivora.connect')
}

export function useSession() {
  return useQuery({
    queryKey: [me],
    queryFn: async ({ signal }) => {
      try {
        const user = await request<User>(me, 'GET', undefined, signal)
        // Another tab may have switched accounts while this page was hidden.
        const previous = client.getQueryData<User>([me])
        if (!signal.aborted && previous && previous.id !== user.id) clearPrivateData()
        return user
      } catch (error) {
        if (error instanceof ApiError && error.status === 401 && !client.getQueryData([me])) return null
        throw error
      }
    },
  })
}

export function useRead<T>(path: string, enabled = true) {
  return useQuery({
    queryKey: [path],
    enabled,
    queryFn: ({ signal }) => request<T>(path, 'GET', undefined, signal),
  })
}

export function refresh(...paths: string[]) {
  return client.invalidateQueries({
    predicate: (q) => paths.some((path) => String(q.queryKey[0]).split('?')[0] === path),
  })
}
