import {
  createContext,
  useContext,
  useEffect,
  useLayoutEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { AnimatePresence, motion } from 'motion/react'
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Copy,
  ExternalLink,
  LoaderCircle,
  Moon,
  RefreshCw,
  Sun,
  X,
  type LucideIcon,
} from 'lucide-react'
import { useCooldown } from './api'
import { githubUrl } from './domain'

export function Logo() {
  return (
    <span className="logo">
      <img src="/kivora.svg" alt="" />
      Kivora
    </span>
  )
}

export function ThemeButton() {
  const [dark, setDark] = useState(document.documentElement.dataset.theme === 'dark')
  const title = dark ? 'Включить светлую тему' : 'Включить тёмную тему'
  return (
    <button
      className="icon-button theme"
      title={title}
      aria-label={title}
      onClick={() => {
        const theme = dark ? 'light' : 'dark'
        document.documentElement.dataset.theme = theme
        localStorage.setItem('kivora.theme', theme)
        setDark(!dark)
      }}
    >
      {dark ? <Sun /> : <Moon />}
    </button>
  )
}

const Notifications = createContext((_text: string, _error = false) => {})
export const useNotice = () => useContext(Notifications)

export function Notices({ children }: { children: ReactNode }) {
  const [notice, set] = useState<{ text: string; error: boolean } | null>(null)
  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => set(null), 4500)
    return () => clearTimeout(timer)
  }, [notice])
  useEffect(() => {
    const expired = () => set({ text: 'Сессия истекла. Войдите снова.', error: true })
    window.addEventListener('kivora:expired', expired)
    return () => window.removeEventListener('kivora:expired', expired)
  }, [])
  return (
    <Notifications.Provider value={(text, error = false) => set({ text, error })}>
      {children}
      <div className="notices" aria-live="polite" aria-atomic="true">
        <AnimatePresence>
          {notice && (
            <motion.div
              className="notice"
              role={notice.error ? 'alert' : 'status'}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
            >
              {notice.error ? <AlertCircle className="red" /> : <CheckCircle2 className="green" />}
              {notice.text}
              <button className="plain" aria-label="Закрыть уведомление" onClick={() => set(null)}>
                <X />
              </button>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </Notifications.Provider>
  )
}

export function CopyId({ id, label }: { id: string; label?: string }) {
  const notify = useNotice()
  return (
    <button
      className={label ? 'plain' : 'icon-button subtle'}
      aria-label={label ?? 'Скопировать UUID'}
      title="Скопировать UUID"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(id)
          notify('UUID скопирован')
        } catch {
          notify('Нет доступа к буферу обмена. Скопируйте UUID вручную.', true)
        }
      }}
    >
      <Copy />
      {label}
    </button>
  )
}

export function Dialog({
  title,
  close,
  children,
}: {
  title: string
  close: () => void
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useLayoutEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    dialog.querySelector('input')?.focus()
    return () => dialog.close()
  }, [])
  return (
    <dialog
      ref={ref}
      aria-labelledby={id}
      onCancel={(e) => {
        e.preventDefault()
        close()
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) close()
      }}
    >
      <div className="dialog-body">
        <div className="spread">
          <h2 id={id}>{title}</h2>
          <button className="icon-button subtle" onClick={close} aria-label="Закрыть">
            <X />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  )
}

export function Loading({ rows = 3 }: { rows?: number }) {
  return (
    <div className="skeleton" role="status" aria-label="Загрузка">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} />
      ))}
    </div>
  )
}

export function Failure({ error, retry }: { error: Error | string | null; retry?: () => unknown }) {
  const wait = useCooldown(error)
  return (
    error && (
      <div className="alert error" role="alert">
        <AlertCircle />
        <span>
          {typeof error === 'string' ? error : error.message}{' '}
          {wait > 0 && <small>До повтора {wait} с</small>}
        </span>
        {retry && (
          <button className="small" disabled={wait > 0} onClick={() => retry()}>
            <RefreshCw />
            Повторить
          </button>
        )}
      </div>
    )
  )
}

export function Warning({ children }: { children: ReactNode }) {
  return (
    <div className="alert warning" role="status">
      <AlertTriangle />
      <div>{children}</div>
    </div>
  )
}

export function Busy() {
  return <LoaderCircle className="spin" aria-label="Выполняется" />
}

export function Empty({
  icon: Icon,
  title,
  text,
  children,
}: {
  icon: LucideIcon
  title: string
  text: string
  children?: ReactNode
}) {
  return (
    <section className="empty panel">
      <span className="spot">
        <Icon />
      </span>
      <h2>{title}</h2>
      <p>{text}</p>
      {children}
    </section>
  )
}

export function GitHubLink({ url, children }: { url: string; children: ReactNode }) {
  const href = githubUrl(url)
  return href ? (
    <a className="github-link" href={href} target="_blank" rel="noopener noreferrer">
      {children}
      <ExternalLink />
    </a>
  ) : (
    <span>{children}</span>
  )
}

const format = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium', timeStyle: 'short' })
export function Time({ value }: { value: string }) {
  return (
    <time dateTime={value} title={new Date(value).toLocaleString('ru-RU')}>
      {format.format(new Date(value))}
    </time>
  )
}
