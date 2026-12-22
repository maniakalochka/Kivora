import { useState, type FormEvent } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Link, useLocation } from 'react-router'
import { ArrowRight, Eye, EyeOff, LockKeyhole, Mail } from 'lucide-react'
import { client, me, request, useCooldown } from './api'
import { invalidCredentials } from './domain'
import type { User } from './types'
import { Busy, Failure, Logo, ThemeButton } from './ui'
import { Illustration } from './Illustration'

function AuthForm({ register }: { register: boolean }) {
  const { state } = useLocation()
  const [shown, setShown] = useState(false)
  const [error, setError] = useState('')
  const auth = useMutation({
    mutationFn: (data: { email: string; password: string }) =>
      request<User>(register ? '/auth/register' : '/auth/login', 'POST', data),
    onSuccess: (user) => {
      client.cancelQueries({ queryKey: [me] })
      client.setQueryData([me], user)
    },
  })

  const wait = useCooldown(auth.error)
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (auth.isPending || wait) return
    const data = new FormData(event.currentTarget)
    const email = String(data.get('email')).trim()
    const password = String(data.get('password'))
    const invalid = invalidCredentials(email, password)
    setError(invalid ?? '')
    if (!invalid) auth.mutate({ email, password })
  }
  const toggle = shown ? 'Скрыть пароль' : 'Показать пароль'
  return (
    <div className="auth-card panel appear">
      <h1>{register ? 'Создать аккаунт' : 'Вход в Kivora'}</h1>
      <form
        onSubmit={submit}
        noValidate
        onChange={() => {
          setError('')
          if (auth.isError && !wait) auth.reset()
        }}
      >
        <div className="field">
          <label htmlFor="email">Электронная почта</label>
          <div className="input-icon">
            <Mail />
            <input
              id="email"
              name="email"
              type="email"
              placeholder="you@example.com"
              autoComplete="email"
              required
            />
          </div>
        </div>
        <div className="field">
          <label htmlFor="password">Пароль</label>
          <div className="input-icon">
            <LockKeyhole />
            <input
              id="password"
              name="password"
              type={shown ? 'text' : 'password'}
              placeholder={register ? 'Придумайте пароль' : 'Введите пароль'}
              autoComplete={register ? 'new-password' : 'current-password'}
              required
              aria-describedby={register ? 'password-hint' : undefined}
            />
            <button
              type="button"
              className="plain"
              aria-label={toggle}
              title={toggle}
              onClick={() => setShown(!shown)}
            >
              {shown ? <EyeOff /> : <Eye />}
            </button>
          </div>
          {register && <small id="password-hint">От 12 до 256 символов</small>}
        </div>
        <Failure
          error={
            error ||
            auth.error ||
            (state?.github
              ? 'Сессия Kivora недоступна. Войдите и повторите подключение GitHub в проекте.'
              : null)
          }
        />
        <button className="primary" disabled={auth.isPending || wait > 0}>
          {register ? 'Зарегистрироваться' : 'Войти'}
          {auth.isPending ? <Busy /> : <ArrowRight />}
        </button>
      </form>
      <div className="auth-footer">
        {register ? 'Уже есть аккаунт?' : 'Нет аккаунта?'}{' '}
        <Link to={register ? '/login' : '/register'}>{register ? 'Войти' : 'Зарегистрироваться'}</Link>
      </div>
    </div>
  )
}

export function Auth({ register = false }: { register?: boolean }) {
  return (
    <div className="auth">
      <header className="auth-header spread">
        <Logo />
        <ThemeButton />
      </header>
      <main className="auth-layout">
        <section className="intro appear">
          <Illustration />
          <h2>
            История разработки
            <br />
            <span>в одном месте</span>
          </h2>
          <p>Pull Requests, Issues, коммиты и релизы из GitHub в&nbsp;единой ленте проекта.</p>
        </section>
        <AuthForm key={String(register)} register={register} />
      </main>
    </div>
  )
}
