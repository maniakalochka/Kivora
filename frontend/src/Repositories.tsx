import { useEffect, useRef, useState } from 'react'
import { useOutletContext } from 'react-router'
import { useMutation, useInfiniteQuery } from '@tanstack/react-query'
import {
  BookMarked,
  CheckCircle2,
  ChevronDown,
  Clock,
  GitBranch,
  RefreshCw,
  XCircle,
} from 'lucide-react'
import { ApiError, jobError, refresh, request, useCooldown } from './api'
import { FilePreview } from './SourcePreview'
import { isActive, pollInterval, statusLabels } from './domain'
import { Busy, Failure, GitHubLink, Time, useNotice } from './ui'
import { ConnectButton, NoRepos, type ProjectData } from './Project'
import type { Job, Repository } from './types'

const triggers = new Map(
  Object.entries({
    initial: 'Первичная',
    manual: 'Вручную',
    follow_up: 'Повторная',
    webhook: 'Webhook',
  }),
)
function Status({ job }: { job: Job }) {
  const [Icon, tone] = (
    {
      succeeded: [CheckCircle2, 'green'],
      queued: [Clock, 'blue'],
      running: [RefreshCw, 'blue'],
      retrying: [RefreshCw, 'yellow'],
      failed: [XCircle, 'red'],
    } as const
  )[job.status]
  return (
    <span className={'badge ' + tone}>
      <Icon className={isActive(job.status) && job.status !== 'queued' ? 'spin' : ''} />
      {statusLabels[job.status]}
    </span>
  )
}

function JobDetails({ job }: { job: Job }) {
  return (
    <li>
      <div className="row wrap">
        <Status job={job} />
        <strong>{triggers.get(job.trigger) ?? job.trigger}</strong>
        <span>Попыток — {job.attempts}</span>
        {job.rerun && <span>Запланирован повтор</span>}
      </div>
      <div className="metadata">
        <span>
          Создано <Time value={job.created_at} />
        </span>
        {job.started_at && (
          <span>
            Начало <Time value={job.started_at} />
          </span>
        )}
        {job.finished_at && (
          <span>
            Конец <Time value={job.finished_at} />
          </span>
        )}
        {job.status === 'retrying' && (
          <span>
            Повтор <Time value={job.available_at} />
          </span>
        )}
      </div>
      {job.error && <div className="red">{jobError(job.error)}</div>}
    </li>
  )
}

function Syncs({ repo }: { repo: Repository }) {
  const { api, owner } = useOutletContext<ProjectData>()
  const [open, setOpen] = useState(false)
  const size = 10
  const path = api + '/repositories/' + repo.id + '/syncs'
  const notify = useNotice()
  const jobs = useInfiniteQuery({
    queryKey: [path],
    initialPageParam: 0,
    queryFn: ({ signal, pageParam }) =>
      request<Job[]>(path + '?limit=' + (size + 1) + '&offset=' + pageParam, 'GET', undefined, signal),
    getNextPageParam: (last, _, offset) => (last.length > size ? offset + size : undefined),
    refetchInterval: (q) => pollInterval(q.state.data?.pages[0]?.[0]?.status, q.state.error),
  })
  const items = jobs.data?.pages.flatMap((page) => page.slice(0, size))
  const latest = items?.[0]
  const active = isActive(latest?.status)
  const previous = useRef<Job | undefined>(undefined)
  useEffect(() => {
    if (!latest) return
    const finished = isActive(previous.current?.status) && !isActive(latest.status)
    const moreRecent =
      latest.status === 'succeeded' &&
      latest.finished_at &&
      (!repo.last_synced_at || Date.parse(latest.finished_at) > Date.parse(repo.last_synced_at))
    if (finished || moreRecent) {
      refresh(api + '/repositories', api + '/changes')
    }
    previous.current = latest
  }, [api, latest, repo.last_synced_at])
  const key = useRef<string | undefined>(undefined)
  const run = useMutation({
    mutationFn: () =>
      request<Job>(path, 'POST', undefined, undefined, (key.current ??= crypto.randomUUID())),
    onError: (error) => {
      if (error instanceof ApiError && error.status < 500) key.current = undefined
    },
    onSuccess: async (job) => {
      key.current = undefined
      previous.current = job
      await refresh(path, api + '/changes')
      notify('Запуск синхронизации принят')
      setOpen(true)
    },
  })
  const runWait = useCooldown(run.error)
  const jobsWait = useCooldown(jobs.error)
  const revoked = jobs.error instanceof ApiError && jobs.error.status === 404
  useEffect(() => {
    if (revoked) refresh(api + '/repositories', api + '/changes')
  }, [revoked, api])
  return (
    <>
      <div className="row wrap sync">
        <div role="status">
          {jobs.isPending || run.isPending ? (
            <Busy />
          ) : jobs.error ? (
            'Нет актуального статуса'
          ) : latest ? (
            <Status job={latest} />
          ) : (
            !jobs.error && 'Нет заданий'
          )}
        </div>
        <button className="small" aria-expanded={open} onClick={() => setOpen(!open)}>
          Задания
          <ChevronDown />
        </button>
        {owner && (
          <button
            className="small"
            disabled={active || jobs.isPending || run.isPending || runWait > 0 || !!jobs.error}
            onClick={() => run.mutate()}
          >
            {run.isPending ? <Busy /> : <RefreshCw />}
            {latest?.status === 'failed' ? 'Повторить синхронизацию' : 'Синхронизировать'}
          </button>
        )}
      </div>
      <div className="full">
        {!jobs.error && latest?.status === 'queued' && <small>Задание ожидает запуска.</small>}
        {!jobs.error && latest?.status === 'retrying' && (
          <small className="yellow">
            Задание ожидает повторной попытки. Следующий запуск <Time value={latest.available_at} />
          </small>
        )}
        {!jobs.error && !open && latest?.status === 'failed' && (
          <p className="red">{jobError(latest.error ?? '')}</p>
        )}
        <Failure error={run.error} />
        <Failure error={jobs.error} retry={jobs.refetch} />
        {open && !jobs.error && items && (
          <div className="jobs appear">
            <h3>Задания синхронизации</h3>
            {!items.length && <p>Заданий пока нет.</p>}
            <ul className="list">
              {items.map((job) => (
                <JobDetails key={job.id} job={job} />
              ))}
            </ul>
            {jobs.hasNextPage && (
              <button
                className="small"
                disabled={jobsWait > 0 || jobs.isFetching}
                onClick={() => jobs.fetchNextPage()}
              >
                Показать ещё
              </button>
            )}
          </div>
        )}
      </div>
    </>
  )
}

export function Repositories() {
  const { repos, owner, base, api } = useOutletContext<ProjectData>()
  if (!repos.length) return <NoRepos />
  return (
    <section className="stack appear">
      <div className="spread wrap">
        <h2>Репозитории проекта</h2>
        {owner && <ConnectButton base={base} />}
      </div>
      {repos.map((repo) => (
        <article className="panel repo" key={repo.id}>
          <div className="repo-info">
            <h3 className="repo-link">
              <BookMarked />
              <GitHubLink url={repo.url}>{repo.full_name}</GitHubLink>
            </h3>
            <div className="metadata">
              {repo.default_branch && (
                <span>
                  <GitBranch />
                  {repo.default_branch}
                </span>
              )}
              <span className={repo.active ? 'green' : 'muted'}>
                {repo.active ? 'Активен' : 'Отключён'}
              </span>
            </div>
            <small>
              {repo.last_synced_at ? (
                <>
                  Полная синхронизация <Time value={repo.last_synced_at} />
                </>
              ) : (
                'Полной синхронизации ещё не было'
              )}
            </small>
          </div>
          {repo.active ? (
            <>
              <Syncs repo={repo} />
              <FilePreview path={api + '/repositories/' + repo.id + '/file'} />
            </>
          ) : (
            <>
              <p>Доступ отозван. Подключите репозиторий заново.</p>
              {owner && <ConnectButton base={base} />}
            </>
          )}
        </article>
      ))}
    </section>
  )
}
