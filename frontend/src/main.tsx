import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router'
import { MotionConfig } from 'motion/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { client, useSession } from './api'
import { Auth } from './Auth'
import { Failure, Loading, Logo, Notices } from './ui'
import { Shell, Spaces, WorkspaceLayout, Projects, Members } from './Workspaces'
import { ProjectLayout, Overview } from './Project'
import { Repositories } from './Repositories'
import { Connect, GitHubReturn } from './Connect'
import { HistoryPage } from './History'
import '@fontsource-variable/inter'
import './base.css'
import './auth.css'
import './app.css'

function App() {
  const session = useSession()
  const { pathname } = useLocation()
  if (session.isPending || session.error)
    return (
      <main className="startup stack">
        <Logo />
        {session.error ? <Failure error={session.error} retry={session.refetch} /> : <Loading />}
      </main>
    )
  if (!session.data)
    return (
      <Routes>
        <Route path="/login" element={<Auth />} />
        <Route path="/register" element={<Auth register />} />
        <Route
          path="*"
          element={<Navigate to="/login" replace state={{ github: pathname === '/github/return' }} />}
        />
      </Routes>
    )
  return (
    <Routes>
      <Route path="/github/return" element={<GitHubReturn />} />
      <Route element={<Shell key={session.data.id} user={session.data} />}>
        <Route index element={<Spaces />} />
        <Route path="w/:wid" element={<WorkspaceLayout />}>
          <Route index element={<Projects />} />
          <Route path="members" element={<Members />} />
          <Route path="p/:pid" element={<ProjectLayout />}>
            <Route index element={<Overview />} />
            <Route path="repositories" element={<Repositories />} />
            <Route path="repositories/connect" element={<Connect />} />
            <Route path="history" element={<HistoryPage />} />
          </Route>
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  )
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <MotionConfig reducedMotion="user">
      <QueryClientProvider client={client}>
        <BrowserRouter>
          <Notices>
            <App />
          </Notices>
        </BrowserRouter>
      </QueryClientProvider>
    </MotionConfig>
  </StrictMode>,
)
