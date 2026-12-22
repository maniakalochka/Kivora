import { useEffect, useState } from 'react'
import {
  Link,
  Navigate,
  useLocation,
  useNavigate,
  useOutletContext,
  useSearchParams,
} from 'react-router'
import { useMutation } from '@tanstack/react-query'
import {
  ArrowLeft,
  ArrowUpRight,
  BookMarked,
  Check,
  Clock,
  GitBranch,
  Plus,
  RefreshCw,
  Search,
} from 'lucide-react'
import { ApiError, refresh, request, useRead, useCooldown } from './api'
import { githubUrl, isUUID } from './domain'
import { Busy, Failure, Loading, Time, Warning, useNotice } from './ui'
import type { Catalog, Installation, Repository } from './types'
import type { ProjectData } from './Project'

const destination = 'kivora.connect'
export function GitHubReturn() {
  const [params] = useSearchParams()
  const [saved] = useState(() => sessionStorage.getItem(destination))
  useEffect(() => {
    sessionStorage.removeItem(destination)
  }, [])
  const [, w, wid, p, pid] = saved?.split('/') ?? []
  if (w !== 'w' || p !== 'p' || !wid || !pid || !isUUID(wid) || !isUUID(pid))
    return (
      <main className="startup stack">
        <h1>Возврат из GitHub</h1>
        <p>
          Откройте проект, перейдите в «Репозитории» и нажмите «Подключить репозиторий», чтобы проверить
          каталог.
        </p>
        <Link to="/">К пространствам</Link>
      </main>
    )
  return (
    <Navigate
      replace
      to={`/w/${wid}/p/${pid}/repositories/connect`}
      state={{ status: params.get('status') }}
    />
  )
}

function callbackError(status: string) {
  if (status === '403')
    return 'GitHub не подтвердил доступ к установке. Проверьте аккаунт и права приложения.'
  if (status === '400' || status === '422')
    return 'Авторизация отменена или ссылка истекла. Начните подключение заново.'
  return new ApiError(Number(status)).message
}

function Picker({ catalog, expire }: { catalog: Catalog; expire: () => void }) {
  const { api, base, repos, spaceApi } = useOutletContext<ProjectData>()
  const [ids, setIds] = useState<number[]>([])
  const [search, setSearch] = useState('')
  const [confirmed, confirm] = useState(false)
  const navigate = useNavigate()
  const notify = useNotice()
  const available = catalog.repositories.filter((r) =>
    r.full_name.toLowerCase().includes(search.trim().toLowerCase()),
  )
  const bound = new Set(repos.filter((repo) => repo.active).map((repo) => repo.external_id))
  const bind = useMutation({
    mutationFn: () =>
      request<Repository[]>(api + '/repositories', 'POST', {
        installation_id: catalog.installation_id,
        repository_ids: ids,
      }),
    onSuccess: async () => {
      await refresh(api + '/repositories', api + '/changes', spaceApi + '/github/installations')
      notify('Репозитории подключены. Синхронизация в очереди.')
      navigate(base + '/repositories', { replace: true })
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 403) expire()
    },
  })
  const bindWait = useCooldown(bind.error)
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault()
        if (
          !bindWait &&
          confirmed &&
          ids.length &&
          !bind.isPending &&
          Date.parse(catalog.expires_at) > Date.now()
        )
          bind.mutate()
      }}
    >
      <div className="spread wrap">
        <small className="row">
          <Clock />
          Каталог доступен до <Time value={catalog.expires_at} />
        </small>
        <small>Выбрано {ids.length} · До 100 за раз</small>
      </div>
      {catalog.repositories.length ? (
        <>
          <div className="input-icon">
            <Search />
            <input
              type="search"
              placeholder="Поиск по имени репозитория"
              aria-label="Найти репозиторий"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          {available.length ? (
            <ul className="panel list catalog">
              {available.map((repo) => {
                const linked = bound.has(repo.id)
                const selected = ids.includes(repo.id)
                return (
                  <li key={repo.id}>
                    <label className="row">
                      <input
                        type="checkbox"
                        disabled={linked || bind.isPending || (!selected && ids.length >= 100)}
                        checked={linked || selected}
                        onChange={() => {
                          setIds(selected ? ids.filter((id) => id !== repo.id) : [...ids, repo.id])
                          confirm(false)
                        }}
                      />
                      <BookMarked />
                      {repo.full_name}
                      {linked && <small className="push">Уже подключён</small>}
                    </label>
                  </li>
                )
              })}
            </ul>
          ) : (
            <p>По этому запросу ничего не найдено.</p>
          )}
          <Warning>
            Данные выбранных репозиториев, в том числе приватных, будут доступны всем участникам
            пространства независимо от их прав в GitHub.
          </Warning>
          <div className="spread wrap">
            <label className="row">
              <input
                type="checkbox"
                checked={confirmed}
                disabled={!ids.length || bind.isPending}
                onChange={(e) => confirm(e.target.checked)}
              />
              Разрешаю доступ всей команде
            </label>
            <button
              className="primary"
              disabled={bindWait > 0 || !confirmed || !ids.length || bind.isPending}
            >
              {bind.isPending ? <Busy /> : <Check />}Подключить ({ids.length})
            </button>
          </div>
          <Failure error={bind.error} />
        </>
      ) : (
        <p>
          Для этой установки нет доступных репозиториев. Проверьте выбор репозиториев в GitHub и
          повторите авторизацию.
        </p>
      )}
    </form>
  )
}

export function Connect() {
  const { owner, base, spaceApi } = useOutletContext<ProjectData>()
  const prefix = spaceApi + '/github'
  const catalogs = useRead<Catalog[]>(prefix + '/available', owner)
  const installations = useRead<Installation[]>(prefix + '/installations', owner)
  const [chosen, setChosen] = useState('')
  const [expired, setExpired] = useState(false)
  const { state } = useLocation()
  const status = state?.status
  const active =
    catalogs.data?.find((item) => String(item.installation_id) === chosen) ?? catalogs.data?.[0]
  const expires = active?.expires_at
  useEffect(() => {
    if (!expires) return
    const timer = setTimeout(
      () => {
        setExpired(true)
        refresh(prefix + '/available')
      },
      Math.max(0, Date.parse(expires) - Date.now()),
    )
    return () => clearTimeout(timer)
  }, [expires, prefix])
  const connect = useMutation({
    mutationFn: async (query: string) => {
      const result = await request<{ url: string }>(prefix + '/connect' + query, 'POST')
      const url = githubUrl(result.url)
      if (!url) throw new Error('Сервер вернул некорректный адрес GitHub.')
      sessionStorage.setItem(destination, base)
      window.location.assign(url)
    },
  })
  const connectWait = useCooldown(connect.error)
  const catalogWait = useCooldown(catalogs.error)
  if (!owner) return <Navigate to={base + '/repositories'} replace />
  return (
    <div className="stack appear">
      <div className="spread wrap">
        <h2>Подключение GitHub</h2>
        <Link to={base + '/repositories'} className="row">
          <ArrowLeft />К репозиториям
        </Link>
      </div>
      {status && status !== '200' && <Failure error={callbackError(status)} />}
      <section className="panel stack block">
        <div className="spread wrap">
          <h3>Каталог репозиториев</h3>
          <button
            className="small"
            disabled={catalogWait > 0 || catalogs.isFetching}
            onClick={() => catalogs.refetch()}
          >
            <RefreshCw className={catalogs.isFetching ? 'spin' : ''} />
            Обновить каталог
          </button>
        </div>
        {catalogs.error ? (
          <Failure error={catalogs.error} retry={catalogs.refetch} />
        ) : catalogs.isPending ? (
          <Loading rows={1} />
        ) : active && Date.parse(active.expires_at) > Date.now() ? (
          <>
            <label>
              Установка GitHub App
              <select value={active.installation_id} onChange={(e) => setChosen(e.target.value)}>
                {catalogs.data.map((c) => (
                  <option value={c.installation_id} key={c.installation_id}>
                    {c.account} · #{c.installation_id}
                  </option>
                ))}
              </select>
            </label>
            <Picker
              key={active.installation_id + active.expires_at}
              catalog={active}
              expire={() => {
                setExpired(true)
                catalogs.refetch()
              }}
            />
          </>
        ) : expired || status === '200' ? (
          <Warning>Каталог истёк или доступ отозван. Авторизуйтесь в GitHub повторно.</Warning>
        ) : (
          <p>
            Выберите установку или подключите GitHub App ниже. После авторизации у вас будет 10 минут,
            чтобы выбрать репозитории. Если GitHub вернул страницу с JSON, вернитесь сюда и обновите
            каталог.
          </p>
        )}
      </section>
      <section className="panel stack block">
        <h3 className="row">
          <GitBranch />
          GitHub App
        </h3>
        {installations.isPending ? (
          <Loading rows={1} />
        ) : installations.error ? (
          <Failure error={installations.error} retry={installations.refetch} />
        ) : (
          !!installations.data.length && (
            <ul className="list panel">
              {installations.data.map((i) => (
                <li key={i.installation_id} className="spread wrap">
                  <div>
                    {i.account}{' '}
                    <small>
                      · {i.account_type === 'Organization' ? 'Организация' : 'Личный аккаунт'} · #
                      {i.installation_id}
                    </small>
                  </div>
                  <button
                    className="small"
                    disabled={connectWait > 0 || connect.isPending}
                    onClick={() => connect.mutate('?installation_id=' + i.installation_id)}
                  >
                    Авторизовать
                    <ArrowUpRight />
                  </button>
                </li>
              ))}
            </ul>
          )
        )}
        <div className="row wrap">
          <button
            className="primary"
            disabled={connectWait > 0 || connect.isPending}
            onClick={() => connect.mutate('')}
          >
            <Plus />
            Новая установка
          </button>
          <button
            disabled={connectWait > 0 || connect.isPending}
            onClick={() => connect.mutate('?existing=true')}
          >
            Уже установлено
            <ArrowUpRight />
          </button>
          {connect.isPending && <Busy />}
        </div>
        <Failure error={connect.error} />
      </section>
    </div>
  )
}
