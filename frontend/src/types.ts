export interface User {
  id: string
  email: string
}
export interface Workspace {
  id: string
  name: string
  created_at: string
}
export interface Project extends Workspace {
  workspace_id: string
}
export interface Member {
  user_id: string
  role: 'owner' | 'member'
}
export interface Repository {
  id: string
  project_id: string
  installation_id: number
  external_id: number
  full_name: string
  url: string
  default_branch: string | null
  active: boolean
  created_at: string
  last_synced_at: string | null
}

export interface Installation {
  installation_id: number
  account: string
  account_type: string
}
export interface Catalog extends Installation {
  expires_at: string
  repositories: { id: number; full_name: string; html_url: string; default_branch: string | null }[]
}

export type JobStatus = 'queued' | 'running' | 'retrying' | 'succeeded' | 'failed'
export interface Job {
  id: string
  repository_id: string
  trigger: string
  status: JobStatus
  attempts: number
  created_at: string
  started_at: string | null
  finished_at: string | null
  available_at: string
  error: string | null
  rerun: boolean
}

export type Kind = 'pull' | 'issue' | 'commit' | 'release'
export interface Change {
  external_id: string
  repository_id: string
  kind: Kind
  url: string
  number: number | null
  title: string
  body: string | null
  author: string | null
  state: string | null
  occurred_at: string
  updated_at: string | null
  details: Record<string, unknown>
}
export interface History {
  items: Change[]
  has_more: boolean
  incomplete_repositories: string[]
}

export interface Source<T> {
  status: 'ok' | 'partial' | 'unavailable'
  url: string
  data: T | null
  reason: string | null
}
export interface Patch {
  filename: string
  previous_filename: string | null
  status: string
  additions: number
  deletions: number
  patch: string | null
}
