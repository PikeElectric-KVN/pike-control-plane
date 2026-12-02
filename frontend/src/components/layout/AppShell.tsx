import { Outlet, Navigate, useLocation } from 'react-router-dom'
import { Topbar } from './Topbar'
import { Sidebar } from './Sidebar'
import { AppBuilderDock } from '@/components/agents/AppBuilderDock'
import { useAuth } from '@/hooks/useAuth'
import { FullPageSpinner } from '@/components/ui/spinner'

export function AppShell() {
  const { isAuthenticated, isLoading } = useAuth()
  const location = useLocation()

  if (isLoading) return <FullPageSpinner />
  if (!isAuthenticated) return <Navigate to="/login" state={{ from: location.pathname + location.search }} replace />

  return (
    <div className="flex flex-col h-screen overflow-hidden bg-background">
      <Topbar />
      <div className="flex flex-1 overflow-hidden">
        <Sidebar />
        <main className="flex-1 min-w-0 overflow-y-auto p-6">
          <Outlet />
        </main>
        {/* Outside the outlet on purpose: a streaming reply survives navigation
            and the panel doesn't scroll away with the page. Renders nothing
            outside an app or for non-admins. */}
        <AppBuilderDock />
      </div>
    </div>
  )
}
