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
import { jobError, refresh, request } from './api'
import { isActive } from './domain'
import { Busy, Failure, GitHubLink, Time, useNotice } from './ui'
import { ConnectButton, NoRepos, type ProjectData } from './Project'
import type { Job, JobStatus, Repository } from './types'

const statusLabels: Record<JobStatus, string> = {
  queued: 'В очереди',
  running: 'Синхронизация',
  retrying: 'Ожидание повтора',
  succeeded: 'Успешно',
  failed: 'Ошибка',
}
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
    refetchInterval: (q) =>
      !q.state.error && isActive(q.state.data?.pages[0]?.[0]?.status) ? 4000 : false,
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
  const run = useMutation({
    mutationFn: () => request<Job>(path, 'POST'),
    onSuccess: async (job) => {
      previous.current = job
      await refresh(path, api + '/changes')
      notify('Запуск синхронизации принят')
      setOpen(true)
    },
  })
  return (
    <>
      <div className="row wrap sync">
        <div role="status">
          {jobs.isPending ? <Busy /> : latest ? <Status job={latest} /> : !jobs.error && 'Нет заданий'}
        </div>
        <button className="small" aria-expanded={open} onClick={() => setOpen(!open)}>
          Задания
          <ChevronDown />
        </button>
        {owner && (
          <button
            className="small"
            disabled={active || jobs.isPending || run.isPending}
            onClick={() => run.mutate()}
          >
            {run.isPending ? <Busy /> : <RefreshCw />}Синхронизировать
          </button>
        )}
      </div>
      <div className="full">
        <Failure error={run.error} />
        <Failure error={jobs.error} retry={jobs.refetch} />
        {open && items && (
          <div className="jobs appear">
            <h3>Задания синхронизации</h3>
            {!items.length && <p>Заданий пока нет.</p>}
            <ul className="list">
              {items.map((job) => (
                <JobDetails key={job.id} job={job} />
              ))}
            </ul>
            {jobs.hasNextPage && (
              <button className="small" disabled={jobs.isFetching} onClick={() => jobs.fetchNextPage()}>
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
  const { repos, owner, base } = useOutletContext<ProjectData>()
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
          {repo.active ? <Syncs repo={repo} /> : owner && <ConnectButton base={base} />}
        </article>
      ))}
    </section>
  )
}
