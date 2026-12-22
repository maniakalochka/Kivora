import { useState } from 'react'
import { Link, useOutletContext } from 'react-router'
import {
  BookMarked,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  CircleDot,
  GitCommitHorizontal,
  GitMerge,
  GitPullRequest,
  History,
  Tag,
  X,
} from 'lucide-react'
import { DiffPreview } from './SourcePreview'
import { changesQuery } from './domain'
import { useRead } from './api'
import { Empty, Failure, GitHubLink, Loading, Time, Warning } from './ui'
import type { ProjectData } from './Project'
import type { Change, History as ChangeList, Kind } from './types'

const types = {
  pull: { name: 'Pull Request', icon: GitPullRequest, color: 'green' },
  issue: { name: 'Issue', icon: CircleDot, color: 'green' },
  commit: { name: 'Commit', icon: GitCommitHorizontal, color: 'blue' },
  release: { name: 'Release', icon: Tag, color: 'yellow' },
} satisfies Record<Kind, unknown>
const states = new Map(
  Object.entries({
    open: 'Открыт',
    closed: 'Закрыт',
    draft: 'Черновик',
    published: 'Опубликован',
    merged: 'Merged',
  }),
)

function ChangeItem({ change, repo }: { change: Change; repo?: string }) {
  const { api } = useOutletContext<ProjectData>()
  const type = types[change.kind]
  const merged = change.kind === 'pull' && Boolean(change.details.merged_at)
  const Icon = merged ? GitMerge : type.icon
  const color = merged ? 'purple' : change.state === 'closed' ? 'red' : type.color
  const state = merged ? 'merged' : change.state
  return (
    <li className="change">
      <Icon className={color} aria-label={type.name} />
      <div className="change-body">
        <h3>
          <GitHubLink url={change.url}>{change.title || type.name}</GitHubLink>
        </h3>
        <div className="metadata">
          <span>
            {type.name} {change.number != null && '#' + change.number}
          </span>
          {change.kind === 'commit' && <code>{change.external_id.slice(0, 7)}</code>}
          {repo && (
            <span>
              <BookMarked />
              {repo}
            </span>
          )}
          {change.author && <bdi>{change.author}</bdi>}
          <Time value={change.occurred_at} />
        </div>
        {change.kind === 'pull' && change.number && (
          <DiffPreview
            path={api + '/repositories/' + change.repository_id + '/pulls/' + change.number + '/diff'}
          />
        )}
      </div>
      {state && <span className={'badge ' + color}>{states.get(state) ?? state}</span>}
    </li>
  )
}

export function Feed({
  query = 'limit=6',
  page = 0,
  onPage,
  filtered,
}: {
  query?: string
  page?: number
  onPage?: (page: number) => void
  filtered?: boolean
}) {
  const { api, repos, base } = useOutletContext<ProjectData>()
  const changes = useRead<ChangeList>(api + '/changes?' + query)
  if (changes.error) return <Failure error={changes.error} retry={changes.refetch} />
  if (changes.isPending) return <Loading rows={4} />
  const byId = new Map(repos.map((repo) => [repo.id, repo.full_name]))
  const { items, incomplete_repositories: incomplete, has_more } = changes.data
  return (
    <>
      {!!incomplete.length && (
        <Warning>
          История может быть неполной. Синхронизация не завершена для{' '}
          {incomplete.map((id) => byId.get(id) ?? id).join(', ')}.{' '}
          <Link to={base + '/repositories'}>Проверить задания</Link>
        </Warning>
      )}
      {items.length ? (
        <ul className="panel list changes">
          {items.map((item) => (
            <ChangeItem
              key={[item.repository_id, item.kind, item.external_id].join('/')}
              change={item}
              repo={byId.get(item.repository_id)}
            />
          ))}
        </ul>
      ) : (
        <Empty
          icon={History}
          title={filtered ? 'Изменений не найдено' : 'История пока пуста'}
          text={
            filtered
              ? 'Измените фильтры или выберите другой период.'
              : 'Здесь появятся изменения из подключённых репозиториев после синхронизации.'
          }
        >
          {!filtered && <Link to={base + '/repositories'}>Перейти к репозиториям</Link>}
        </Empty>
      )}
      {onPage && (!!page || has_more) && (
        <div className="pager row">
          <button disabled={!page} onClick={() => onPage(page - 1)}>
            <ChevronLeft />
            Назад
          </button>
          <span aria-live="polite">Страница {page + 1}</span>
          <button disabled={!has_more} onClick={() => onPage(page + 1)}>
            Далее
            <ChevronRight />
          </button>
        </div>
      )}
    </>
  )
}

const empty = { repo: '', kind: '', from: '', to: '' }
export function HistoryPage() {
  const { repos } = useOutletContext<ProjectData>()
  const [filters, setFilters] = useState(empty)
  const [page, setPage] = useState(0)
  const { repo, kind, from, to } = filters
  function field(key: keyof typeof empty) {
    return {
      value: filters[key],
      onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
        setPage(0)
        setFilters({ ...filters, [key]: e.target.value })
      },
    }
  }
  const filtered = Object.values(filters).some(Boolean)
  return (
    <section className="stack appear">
      <div className="filters panel">
        <label>
          Репозиторий
          <select {...field('repo')}>
            <option value="">Все репозитории</option>
            {repos
              .filter((r) => r.active)
              .map((r) => (
                <option key={r.id} value={r.id}>
                  {r.full_name}
                </option>
              ))}
          </select>
        </label>
        <label>
          Тип изменения
          <select {...field('kind')}>
            <option value="">Все типы</option>
            {Object.entries(types).map(([key, v]) => (
              <option value={key} key={key}>
                {v.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          С<input type="date" {...field('from')} max={to || '9999-12-31'} />
        </label>
        <label>
          По
          <input type="date" {...field('to')} max="9999-12-31" min={from} />
        </label>
        <button
          disabled={!filtered}
          onClick={() => {
            setFilters(empty)
            setPage(0)
          }}
        >
          <X />
          Сбросить
        </button>
        <small className="row">
          <CalendarDays />
          Даты включительно, часовой пояс {Intl.DateTimeFormat().resolvedOptions().timeZone}
        </small>
      </div>
      {from && to && from > to ? (
        <Failure error="Начало периода должно быть не позже его окончания." />
      ) : (
        <Feed
          query={changesQuery(repo, kind, from, to, page)}
          page={page}
          filtered={filtered}
          onPage={(n) => {
            setPage(n)
            window.scrollTo(0, 0)
          }}
        />
      )}
    </section>
  )
}
