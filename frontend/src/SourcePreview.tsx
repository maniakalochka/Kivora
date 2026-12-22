import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { FileText, GitCompare } from 'lucide-react'
import { jobError, request, useCooldown } from './api'
import { Busy, Failure, Warning } from './ui'
import type { Source, Patch } from './types'

function Content({ result }: { result: Source<string | Patch[]> }) {
  if (result.status === 'unavailable') return <Warning>{jobError(result.reason ?? '')}</Warning>
  return (
    <div className="source-preview">
      {result.status === 'partial' && <Warning>GitHub вернул только часть изменений.</Warning>}
      {typeof result.data === 'string' ? (
        <pre tabIndex={0}>{result.data || 'Пустой файл'}</pre>
      ) : (
        result.data?.map((file, index) => (
          <details key={file.filename + index} open={index === 0}>
            <summary>
              {file.filename} <span className="green">+{file.additions}</span>{' '}
              <span className="red">−{file.deletions}</span>
            </summary>
            <pre tabIndex={0}>{file.patch ?? 'Содержимое недоступно'}</pre>
          </details>
        ))
      )}
    </div>
  )
}

export function FilePreview({ path }: { path: string }) {
  const [open, setOpen] = useState(false)
  const file = useMutation({
    mutationFn: (name: string) =>
      request<Source<string>>(path + '?' + new URLSearchParams({ path: name })),
  })
  const wait = useCooldown(file.error)
  return (
    <div className="full source">
      <button
        className="plain small"
        aria-expanded={open}
        onClick={() => {
          setOpen(!open)
          if (!wait) file.reset()
        }}
      >
        <FileText />
        Просмотр файла
      </button>
      {open && (
        <>
          <form
            className="row wrap"
            onSubmit={(e) => {
              e.preventDefault()
              const name = String(new FormData(e.currentTarget).get('name')).trim()
              if (name && !wait && !file.isPending) file.mutate(name)
            }}
          >
            <input
              name="name"
              aria-label="Путь к файлу"
              required
              maxLength={1024}
              placeholder="README.md"
              onChange={() => {
                if (file.data) file.reset()
              }}
              disabled={file.isPending}
            />
            <button className="small" disabled={wait > 0 || file.isPending}>
              {file.isPending && <Busy />}Открыть
            </button>
          </form>
          <Failure error={file.error} />
          {file.data && <Content result={file.data} />}
        </>
      )}
    </div>
  )
}

export function DiffPreview({ path }: { path: string }) {
  const diff = useMutation({ mutationFn: () => request<Source<Patch[]>>(path) })
  const wait = useCooldown(diff.error)
  return (
    <div className="source">
      <button
        className="small plain"
        disabled={wait > 0 || diff.isPending}
        aria-expanded={!!diff.data}
        onClick={() => (diff.data ? diff.reset() : diff.mutate())}
      >
        {diff.isPending ? <Busy /> : <GitCompare />}
        {diff.data ? 'Скрыть изменения' : 'Посмотреть diff'}
      </button>
      <Failure error={diff.error} />
      {diff.data && <Content result={diff.data} />}
    </div>
  )
}
