import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  Link,
  NavLink,
  Outlet,
  useLocation,
  useNavigate,
  useOutletContext,
  useParams,
} from 'react-router'
import { useMutation } from '@tanstack/react-query'
import {
  Check,
  ChevronDown,
  ChevronRight,
  FolderGit2,
  Layers,
  LogOut,
  Menu,
  Plus,
  Trash2,
  UserPlus,
  Users,
} from 'lucide-react'
import { endSession, refresh, request, useRead } from './api'
import { isUUID } from './domain'
import type { Member, Project, User, Workspace } from './types'
import { Busy, CopyId, Dialog, Empty, Failure, Loading, Logo, ThemeButton, Time, useNotice } from './ui'

interface ShellData {
  user: User
  spaces: Workspace[]
  create: () => void
}
export interface WorkspaceData extends ShellData {
  workspace: Workspace
  members: Member[]
  owner: boolean
  api: string
  base: string
}

function MenuButton({
  label,
  title,
  children,
  align = 'left',
}: {
  label: ReactNode
  title: string
  children: ReactNode
  align?: string
}) {
  const [open, set] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!open) return
    function outside(e: PointerEvent) {
      if (!root.current?.contains(e.target as Node)) set(false)
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])
  return (
    <div
      className="menu"
      ref={root}
      onKeyDown={(e) => {
        if (e.key === 'Escape' && open) {
          set(false)
          button.current?.focus()
        }
      }}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) set(false)
      }}
    >
      <button
        className="plain trigger"
        ref={button}
        aria-label={title}
        aria-expanded={open}
        onClick={() => set(!open)}
      >
        {label}
        <ChevronDown />
      </button>
      {open && (
        <div
          className={`dropdown panel appear ${align}`}
          onClick={(e) => {
            if ((e.target as Element).closest('a,button')) {
              set(false)
              button.current?.focus()
            }
          }}
        >
          {children}
        </div>
      )}
    </div>
  )
}

function CreateDialog({ close, space }: { close: () => void; space?: string }) {
  const [name, setName] = useState('')
  const navigate = useNavigate()
  const notify = useNotice()
  const path = space ? `/workspaces/${space}/projects` : '/workspaces'
  const create = useMutation({
    mutationFn: () => request<Workspace>(path, 'POST', { name: name.trim() }),
    onSuccess: async (item) => {
      await refresh(path)
      close()
      notify(space ? 'Проект создан' : 'Пространство создано')
      navigate(space ? `/w/${space}/p/${item.id}` : '/w/' + item.id)
    },
  })
  const invalid = Array.from(name.trim()).length > 150 || name.includes('\0')
  return (
    <Dialog close={close} title={space ? 'Новый проект' : 'Новое пространство'}>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (!create.isPending && name.trim() && !invalid) create.mutate()
        }}
      >
        <label>
          Название {space ? 'проекта' : 'пространства'}
          <input
            value={name}
            placeholder={space ? 'Например, Мобильное приложение' : 'Например, Команда разработки'}
            onChange={(e) => setName(e.target.value)}
            required
          />
          <small>До 150 символов</small>
        </label>
        <Failure error={invalid ? 'Укажите корректное название до 150 символов.' : create.error} />
        <div className="actions">
          <button type="button" onClick={close}>
            Отмена
          </button>
          <button className="primary" disabled={create.isPending || invalid || !name.trim()}>
            {create.isPending && <Busy />}Создать
          </button>
        </div>
      </form>
    </Dialog>
  )
}

export function Shell({ user }: { user: User }) {
  const { wid } = useParams()
  const { pathname } = useLocation()
  const [mobile, setMobile] = useState(false)
  const [creating, setCreating] = useState(false)
  const spaces = useRead<Workspace[]>('/workspaces')
  const current = spaces.data?.find((item) => item.id === wid)
  const create = () => {
    setMobile(false)
    setCreating(true)
  }
  const notify = useNotice()
  const logout = useMutation({
    mutationFn: () => request('/auth/logout', 'POST'),
    onSuccess: endSession,
    onError: (error) => notify(error.message, true),
  })
  const choices = (
    <>
      <Link to="/">
        <Layers />
        Все пространства
      </Link>
      {spaces.data?.map((item) => (
        <Link key={item.id} to={'/w/' + item.id}>
          <span className="initial">{Array.from(item.name)[0]}</span>
          <span className="truncate">{item.name}</span>
          {item.id === wid && <Check className="blue" />}
        </Link>
      ))}
      <button onClick={create}>
        <Plus />
        Создать пространство
      </button>
    </>
  )
  const nav = current && (
    <nav aria-label="Рабочее пространство">
      <NavLink
        to={'/w/' + wid}
        end
        className={({ isActive }) => (isActive || pathname.includes('/p/') ? 'active' : '')}
      >
        <FolderGit2 />
        Проекты
      </NavLink>
      <NavLink to={`/w/${wid}/members`}>
        <Users />
        Участники
      </NavLink>
    </nav>
  )
  return (
    <>
      <header className="topbar">
        <div className="top-inner row">
          <button
            className="icon-button mobile"
            aria-label="Открыть навигацию"
            aria-expanded={mobile}
            onClick={() => setMobile(true)}
          >
            <Menu />
          </button>
          <Link to="/" className="home">
            <Logo />
          </Link>
          <span className="slash desktop">/</span>
          <div className="desktop switcher">
            <MenuButton
              title="Сменить пространство"
              label={<span className="truncate">{current?.name ?? 'Пространства'}</span>}
            >
              {choices}
            </MenuButton>
          </div>
          <div className="desktop">{nav}</div>
          <div className="row push">
            <ThemeButton />
            <MenuButton
              title="Аккаунт"
              align="right"
              label={<span className="avatar">{Array.from(user.email)[0]}</span>}
            >
              <section className="profile">
                <strong>{user.email}</strong>
                <code>{user.id}</code>
              </section>
              <CopyId id={user.id} label="Скопировать мой UUID" />
              <button disabled={logout.isPending} onClick={() => logout.mutate()}>
                <LogOut />
                Выйти
              </button>
            </MenuButton>
          </div>
        </div>
      </header>
      {mobile && (
        <Dialog title="Навигация" close={() => setMobile(false)}>
          <div className="menu-list" onClick={() => setMobile(false)}>
            {nav}
            {choices}
          </div>
        </Dialog>
      )}
      {creating && <CreateDialog close={() => setCreating(false)} />}
      <main className="content" id="content">
        {spaces.error ? (
          <Failure error={spaces.error} retry={spaces.refetch} />
        ) : spaces.isPending ? (
          <Loading />
        ) : (
          <Outlet context={{ spaces: spaces.data, user, create } satisfies ShellData} />
        )}
      </main>
    </>
  )
}

export function Spaces() {
  const { user, spaces, create } = useOutletContext<ShellData>()
  const add = (
    <button className="primary" onClick={create}>
      <Plus />
      Создать пространство
    </button>
  )
  return (
    <div className="stack page appear">
      <div className="spread wrap heading">
        <div>
          <h1>Рабочие пространства</h1>
          <p>Команды, к которым у вас есть доступ.</p>
        </div>
        {!!spaces.length && add}
      </div>
      {spaces.length ? (
        <div className="cards">
          {spaces.map((space) => (
            <ItemCard key={space.id} item={space} to={'/w/' + space.id} />
          ))}
        </div>
      ) : (
        <Empty
          icon={Layers}
          title="Создайте первое пространство"
          text="Здесь вы сможете объединить проекты и пригласить коллег в команду."
        >
          {add}
        </Empty>
      )}
      <div className="share panel spread wrap">
        <div>
          <h3>Вас приглашают в команду?</h3>
          <p>Передайте свой UUID владельцу пространства.</p>
        </div>
        <div className="row">
          <code>{user.id}</code>
          <CopyId id={user.id} />
        </div>
      </div>
    </div>
  )
}

function ItemCard({ item, to, project = false }: { item: Workspace; to: string; project?: boolean }) {
  return (
    <Link className="item-card panel row" to={to}>
      <span className="spot">{project ? <FolderGit2 /> : <Layers />}</span>
      <div>
        <h3>{item.name}</h3>
        <small>
          {project ? 'Создан' : 'Создано'} <Time value={item.created_at} />
        </small>
      </div>
      <ChevronRight className="push" />
    </Link>
  )
}

export function WorkspaceLayout() {
  const shell = useOutletContext<ShellData>()
  const { wid = '' } = useParams()
  const workspace = shell.spaces.find((item) => item.id === wid)
  const api = '/workspaces/' + wid
  const list = useRead<Member[]>(api + '/members', !!workspace)
  const reload = () => refresh('/workspaces', api + '/members')
  if (!workspace || list.error)
    return <Failure error={list.error ?? 'Пространство не найдено или недоступно.'} retry={reload} />
  if (list.isPending) return <Loading />
  const owner = list.data.some((m) => m.user_id === shell.user.id && m.role === 'owner')
  return (
    <div key={wid} className="appear">
      <div className="crumbs row">
        <Link to="/">Пространства</Link>
        <ChevronRight />
        <Link to={'/w/' + wid}>{workspace.name}</Link>
      </div>
      <Outlet
        context={
          {
            ...shell,
            workspace,
            owner,
            api,
            base: '/w/' + wid,
            members: list.data,
          } satisfies WorkspaceData
        }
      />
    </div>
  )
}

export function Projects() {
  const { owner, workspace, api, base } = useOutletContext<WorkspaceData>()
  const projects = useRead<Project[]>(api + '/projects')
  const [open, set] = useState(false)
  const add = owner && (
    <button className="primary" onClick={() => set(true)}>
      <Plus />
      Создать проект
    </button>
  )
  return (
    <div className="stack page appear">
      <div className="heading spread wrap">
        <h1>Проекты</h1>
        {!!projects.data?.length && add}
      </div>
      {projects.error ? (
        <Failure error={projects.error} retry={projects.refetch} />
      ) : projects.isPending ? (
        <Loading />
      ) : projects.data.length ? (
        <div className="cards">
          {projects.data.map((p) => (
            <ItemCard key={p.id} item={p} to={base + '/p/' + p.id} project />
          ))}
        </div>
      ) : (
        <Empty
          icon={FolderGit2}
          title="Здесь пока нет проектов"
          text={
            owner
              ? 'Создайте проект, чтобы подключить репозитории и собрать историю изменений.'
              : 'Когда владелец создаст первый проект, он появится здесь.'
          }
        >
          {add}
        </Empty>
      )}
      {open && owner && <CreateDialog space={workspace.id} close={() => set(false)} />}
    </div>
  )
}

export function Members() {
  const { user, owner, members, api } = useOutletContext<WorkspaceData>()
  const [target, setTarget] = useState<string | null>(null)
  const [uuid, setId] = useState('')
  const path = api + '/members'
  const notify = useNotice()
  const change = useMutation({
    mutationFn: (id: string) =>
      id ? request(path + '/' + id, 'DELETE') : request(path, 'POST', { user_id: uuid.trim() }),
    onSuccess: async (_, id) => {
      await refresh(path)
      setTarget(null)
      notify(id ? 'Участник удалён' : 'Участник добавлен')
    },
  })
  function open(id = '') {
    change.reset()
    setId('')
    setTarget(id)
  }
  const close = () => setTarget(null)
  const invalid = !target && !isUUID(uuid.trim())
  return (
    <div className="stack page appear">
      <div className="heading spread wrap">
        <h1>
          Участники <span className="count">{members.length}</span>
        </h1>
        {owner && (
          <button className="primary" onClick={() => open()} disabled={change.isPending}>
            <UserPlus />
            Добавить участника
          </button>
        )}
      </div>
      <ul className="panel list">
        {members.map((m) => (
          <li key={m.user_id} className="spread member">
            <div className="row">
              <span className="avatar">
                {m.user_id === user.id ? Array.from(user.email)[0] : m.user_id.slice(0, 2)}
              </span>
              <div>
                <h3>
                  {m.role === 'owner' ? 'Владелец' : 'Участник'}{' '}
                  {m.user_id === user.id && <span className="badge blue">Вы</span>}
                </h3>
                <div className="row">
                  <code>{m.user_id}</code>
                  <CopyId id={m.user_id} />
                </div>
              </div>
            </div>
            {owner && m.role === 'member' && (
              <button
                className="icon-button subtle remove"
                aria-label="Удалить участника"
                title="Удалить участника"
                disabled={change.isPending}
                onClick={() => open(m.user_id)}
              >
                <Trash2 />
              </button>
            )}
          </li>
        ))}
      </ul>
      {owner && target !== null && (
        <Dialog title={target ? 'Удалить участника?' : 'Добавить участника'} close={close}>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              if (!invalid && !change.isPending) change.mutate(target)
            }}
          >
            {target ? (
              <p>
                Пользователь <code>{target}</code> потеряет доступ ко всем проектам этого пространства.
              </p>
            ) : (
              <>
                <p>
                  Участник получит доступ ко всем проектам и истории приватных репозиториев пространства.
                </p>
                <label>
                  UUID пользователя
                  <input
                    placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
                    value={uuid}
                    onChange={(e) => setId(e.target.value)}
                    required
                  />
                  <small>Пользователь может скопировать UUID в меню аккаунта Kivora.</small>
                </label>
              </>
            )}
            <Failure error={invalid && uuid ? 'Укажите UUID в формате 8-4-4-4-12.' : change.error} />
            <div className="actions">
              <button type="button" onClick={close}>
                Отмена
              </button>
              <button className={target ? 'danger' : 'primary'} disabled={invalid || change.isPending}>
                {change.isPending && <Busy />}
                {target ? 'Удалить' : 'Добавить'}
              </button>
            </div>
          </form>
        </Dialog>
      )}
    </div>
  )
}
