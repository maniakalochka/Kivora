import { Link, NavLink, Outlet, useOutletContext, useParams } from 'react-router'
import { ArrowRight, BookMarked, History, LayoutDashboard, Plus } from 'lucide-react'
import { useRead } from './api'
import type { Project, Repository } from './types'
import type { WorkspaceData } from './Workspaces'
import { Empty, Failure, Loading, Time } from './ui'
import { Feed } from './History'

export interface ProjectData {
  owner: boolean
  api: string
  base: string
  repos: Repository[]
  spaceApi: string
}

export function ProjectLayout() {
  const space = useOutletContext<WorkspaceData>()
  const { pid } = useParams()
  const api = space.api + '/projects/' + pid
  const base = space.base + '/p/' + pid
  const project = useRead<Project>(api)
  const repos = useRead<Repository[]>(api + '/repositories')
  if (project.error) return <Failure error={project.error} retry={project.refetch} />
  if (project.isPending) return <Loading />
  return (
    <div key={pid} className="project stack appear">
      <h1>{project.data.name}</h1>
      <nav className="tabs" aria-label="Проект">
        <NavLink end to={base}>
          <LayoutDashboard />
          Обзор
        </NavLink>
        <NavLink to={base + '/repositories'}>
          <BookMarked />
          Репозитории {repos.data && <span className="count">{repos.data.length}</span>}
        </NavLink>
        <NavLink to={base + '/history'}>
          <History />
          История
        </NavLink>
      </nav>
      {repos.error ? (
        <Failure error={repos.error} retry={repos.refetch} />
      ) : repos.isPending ? (
        <Loading />
      ) : (
        <Outlet
          context={
            {
              owner: space.owner,
              api,
              base,
              repos: repos.data,
              spaceApi: space.api,
            } satisfies ProjectData
          }
        />
      )}
    </div>
  )
}

export function ConnectButton({ base }: { base: string }) {
  return (
    <Link className="button primary" to={base + '/repositories/connect'}>
      <Plus />
      Подключить репозиторий
    </Link>
  )
}

export function NoRepos() {
  const { base, owner } = useOutletContext<ProjectData>()
  return (
    <Empty
      icon={BookMarked}
      title={owner ? 'Подключите первый репозиторий' : 'В проекте пока нет репозиториев'}
      text={
        owner
          ? 'Разрешите GitHub App доступ к выбранным репозиториям. После подключения история загрузится автоматически.'
          : 'Репозитории сможет подключить владелец пространства.'
      }
    >
      {owner && <ConnectButton base={base} />}
    </Empty>
  )
}

export function Overview() {
  const { base, repos } = useOutletContext<ProjectData>()
  if (!repos.length) return <NoRepos />
  return (
    <div className="overview appear">
      <section className="stack">
        <div className="spread wrap">
          <h2>Последние изменения</h2>
          <Link to={base + '/history'}>Вся история →</Link>
        </div>
        <Feed />
      </section>
      <aside className="stack">
        <div className="spread">
          <h2>Репозитории</h2>
          <Link aria-label="Все репозитории" to={base + '/repositories'}>
            <ArrowRight />
          </Link>
        </div>
        <ul className="list panel">
          {repos.slice(0, 5).map((repo) => (
            <li key={repo.id}>
              <Link to={base + '/repositories'} className="repo-link">
                <BookMarked />
                {repo.full_name}
              </Link>
              <small>
                {!repo.active ? (
                  'Отключён'
                ) : repo.last_synced_at ? (
                  <>
                    Синхронизация <Time value={repo.last_synced_at} />
                  </>
                ) : (
                  'Нет полной синхронизации'
                )}
              </small>
            </li>
          ))}
        </ul>
        {repos.length > 5 && <Link to={base + '/repositories'}>Все репозитории ({repos.length})</Link>}
      </aside>
    </div>
  )
}
