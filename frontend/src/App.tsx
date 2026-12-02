import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ThemeProvider } from 'next-themes'
import { AppShell } from '@/components/layout/AppShell'
import { AppContextWrapper } from '@/components/layout/AppContextWrapper'
import { Login } from '@/pages/auth/Login'
import { Register } from '@/pages/auth/Register'
import { AcceptInvitePage } from '@/pages/auth/AcceptInvitePage'
import { AcceptOrgInvitePage } from '@/pages/auth/AcceptOrgInvitePage'
import { OAuthCallbackPage } from '@/pages/auth/OAuthCallbackPage'
import { Home } from '@/pages/home/Home'
import { OrgOverviewPage } from '@/pages/home/OrgOverviewPage'
import { AppHome } from '@/pages/apps/AppHome'
import { AppSettings } from '@/pages/apps/AppSettings'
import { TablesList } from '@/pages/tables/TablesList'
import { TablePage } from '@/pages/tables/TablePage'
import { RecordPage } from '@/pages/records/RecordPage'
import { FormsPage } from '@/pages/forms/FormsPage'
import { FormBuilderPage } from '@/pages/forms/FormBuilderPage'
import { ToolsPage } from '@/pages/tools/ToolsPage'
import { ToolBuilderPage } from '@/pages/tools/ToolBuilderPage'
import { RulesPage } from '@/pages/rules/RulesPage'
import { RuleEditorPage } from '@/pages/rules/RuleEditorPage'
import { DataGridsPage } from '@/pages/data-grids/DataGridsPage'
import { DataGridBuilderPage } from '@/pages/data-grids/DataGridBuilderPage'
import { DataGridViewPage } from '@/pages/data-grids/DataGridViewPage'
import { AgentsPage } from '@/pages/agents/AgentsPage'
import { AgentBuilderPage } from '@/pages/agents/AgentBuilderPage'
import { FormEntryPage } from '@/pages/forms/FormEntryPage'
import { ReportsPage } from '@/pages/reports/ReportsPage'
import { ReportViewPage } from '@/pages/reports/ReportViewPage'
import { ReportBuilderPage } from '@/pages/reports/ReportBuilderPage'
import { ViewsPage } from '@/pages/views/ViewsPage'
import { WorkflowsPage } from '@/pages/workflows/WorkflowsPage'
import WorkflowBuilderPage from '@/pages/workflows/WorkflowBuilderPage'
import { WorkflowRunsPage } from '@/pages/workflows/WorkflowRunsPage'
import { WorkflowTriggersPage } from '@/pages/workflows/WorkflowTriggersPage'
import { MembersPage } from '@/pages/sharing/MembersPage'
import { RolesPage } from '@/pages/sharing/RolesPage'
import { PublishPage } from '@/pages/publishing/PublishPage'
import { AuditLogPage } from '@/pages/audit/AuditLogPage'
import { AppAuditLogPage } from '@/pages/audit/AppAuditLogPage'
import { DatabaseDesigner } from '@/pages/designer/DatabaseDesigner'
import { OrgTablesWrapper, RedirectAppToOrg } from '@/components/layout/OrgTablesWrapper'
import { OrgSettings } from '@/pages/settings/OrgSettings'
import { DashboardsPage } from '@/pages/dashboards/DashboardsPage'
import { DashboardBuilderPage } from '@/pages/dashboards/DashboardBuilderPage'
import { CustomPageBuilderPage } from '@/pages/dashboards/CustomPageBuilderPage'
import { SectionsPage } from '@/pages/sections/SectionsPage'
import { SectionBuilderPage } from '@/pages/sections/SectionBuilderPage'
import { DashboardViewPage } from '@/pages/dashboards/DashboardViewPage'
import { AIChatPage } from '@/pages/apps/AIChatPage'
import { KanbansPage } from '@/pages/kanbans/KanbansPage'
import { KanbanBuilderPage } from '@/pages/kanbans/KanbanBuilderPage'
import { SchedulesPage } from '@/pages/schedules/SchedulesPage'
import { ScheduleBuilderPage } from '@/pages/schedules/ScheduleBuilderPage'
import { ChartsPage } from '@/pages/charts/ChartsPage'
import { ChartBuilderPage } from '@/pages/charts/ChartBuilderPage'
import { MapsPage } from '@/pages/maps/MapsPage'
import { MapBuilderPage } from '@/pages/maps/MapBuilderPage'
import { TimesheetsPage } from '@/pages/timesheets/TimesheetsPage'
import { TimesheetBuilderPage } from '@/pages/timesheets/TimesheetBuilderPage'
import { NotificationsPage } from '@/pages/notifications/NotificationsPage'
import { NoOrgPage } from '@/pages/home/NoOrgPage'
import { AdminPage } from '@/pages/admin/AdminPage'
import { LookupListPage } from '@/pages/lookups/LookupListPage'
import { KnowledgeBasesListPage } from '@/pages/knowledge-bases/KnowledgeBasesListPage'
import { KnowledgeBaseDetailPage } from '@/pages/knowledge-bases/KnowledgeBaseDetailPage'
import { McpServersPage } from '@/pages/mcp-servers/McpServersPage'
import { PublishedPortal } from '@/pages/published/PublishedPortal'
import { PublishedLauncher } from '@/pages/published/PublishedLauncher'
import { PublishedQueryClientProvider } from '@/pages/published/PublishedQueryClientProvider'
import { HelpPage } from '@/pages/help/HelpPage'
import { RuntimesPage } from '@/pages/runtimes/RuntimesPage'
import { SharedDataPage } from '@/pages/sharing/SharedDataPage'
import { Toaster } from '@/components/ui/toaster'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      retry: 1,
    },
  },
})

function App() {
  return (
    <ThemeProvider attribute="class" defaultTheme="dark" enableSystem disableTransitionOnChange themes={['light', 'dark', 'system', 'lavender', 'sky', 'sage', 'blush', 'sand', 'midnight', 'ocean', 'forest', 'rose', 'amber']}>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          {/* Public */}
          <Route path="/login" element={<Login />} />
          <Route path="/register" element={<Register />} />
          <Route path="/accept-invite/:token" element={<AcceptInvitePage />} />
          <Route path="/accept-org-invite/:token" element={<AcceptOrgInvitePage />} />
          <Route path="/auth/callback" element={<OAuthCallbackPage />} />

          {/* Protected */}
          <Route element={<AppShell />}>
            <Route path="/home" element={<NoOrgPage />} />
            <Route path="/admin" element={<AdminPage />} />
            <Route path="/orgs/:orgId/admin" element={<Navigate to="/admin" replace />} />
            <Route path="/orgs/:orgId" element={<Home />} />
            <Route path="/orgs/:orgId/overview" element={<OrgOverviewPage />} />
            <Route path="/orgs/:orgId/audit" element={<AuditLogPage />} />
            <Route path="/orgs/:orgId/notifications" element={<NotificationsPage />} />
            <Route path="/orgs/:orgId/settings" element={<OrgSettings />} />
            <Route path="/orgs/:orgId/help" element={<HelpPage />} />
            <Route path="/orgs/:orgId/runtimes" element={<RuntimesPage />} />
            <Route path="/orgs/:orgId/shared-data" element={<SharedDataPage />} />

            {/* Org data — tables are org assets, so their screens live here, not
                under an app. The wrapper resolves which app's role grants access. */}
            <Route element={<OrgTablesWrapper />}>
              <Route path="/orgs/:orgId/tables" element={<TablesList />} />
              <Route path="/orgs/:orgId/tables/:tableId" element={<TablePage />} />
              <Route path="/orgs/:orgId/tables/:tableId/records/:recordId" element={<RecordPage />} />
              <Route path="/orgs/:orgId/designer" element={<DatabaseDesigner />} />
            </Route>

            {/* App routes — AppContextWrapper syncs currentApp into store for all children */}
            <Route path="/orgs/:orgId/apps/:appId" element={<AppContextWrapper />}>
              <Route index element={<AppHome />} />
              <Route path="settings" element={<AppSettings />} />
              {/* Moved to the org — see the org data routes above. */}
              <Route path="tables" element={<RedirectAppToOrg />} />
              <Route path="tables/:tableId" element={<RedirectAppToOrg />} />
              {/* The standard record page — where drill-downs land, inside the app. */}
              <Route path="tables/:tableId/records/:recordId" element={<RecordPage />} />
              <Route path="forms" element={<FormsPage />} />
              <Route path="forms/:formId" element={<FormBuilderPage />} />
              <Route path="forms/:formId/entry" element={<FormEntryPage />} />
              <Route path="tools" element={<ToolsPage />} />
              <Route path="tools/:toolId" element={<ToolBuilderPage />} />
              <Route path="rules" element={<RulesPage />} />
              <Route path="rules/:ruleId" element={<RuleEditorPage />} />
              <Route path="data-grids" element={<DataGridsPage />} />
              <Route path="data-grids/:gridId" element={<DataGridViewPage />} />
              <Route path="data-grids/:gridId/edit" element={<DataGridBuilderPage />} />
              <Route path="agents" element={<AgentsPage />} />
              <Route path="agents/:agentId" element={<AgentBuilderPage />} />
              <Route path="reports" element={<ReportsPage />} />
              <Route path="reports/:reportId" element={<ReportViewPage />} />
              <Route path="reports/:reportId/edit" element={<ReportBuilderPage />} />
              <Route path="pages" element={<DashboardsPage />} />
              <Route path="dashboards" element={<DashboardsPage />} />
              <Route path="pages/:dashboardId" element={<DashboardBuilderPage />} />
              <Route path="pages/:dashboardId/custom" element={<CustomPageBuilderPage />} />
              <Route path="dashboards/:dashboardId" element={<DashboardBuilderPage />} />
              <Route path="pages/:dashboardId/view" element={<DashboardViewPage />} />
              <Route path="dashboards/:dashboardId/view" element={<DashboardViewPage />} />
              <Route path="sections" element={<SectionsPage />} />
              <Route path="sections/:sectionId" element={<SectionBuilderPage />} />
              <Route path="views" element={<ViewsPage />} />
              <Route path="workflows" element={<WorkflowsPage />} />
              <Route path="workflows/:workflowId" element={<WorkflowBuilderPage />} />
              <Route path="workflow-runs" element={<WorkflowRunsPage />} />
              <Route path="triggers" element={<WorkflowTriggersPage />} />
              <Route path="publish" element={<PublishPage />} />
              <Route path="members" element={<MembersPage />} />
              <Route path="roles" element={<RolesPage />} />
              <Route path="ai-chat" element={<AIChatPage />} />
              <Route path="kanbans" element={<KanbansPage />} />
              <Route path="kanbans/:kanbanId" element={<KanbanBuilderPage />} />
              <Route path="schedules" element={<SchedulesPage />} />
              <Route path="schedules/:scheduleId" element={<ScheduleBuilderPage />} />
              <Route path="charts" element={<ChartsPage />} />
              <Route path="charts/:chartId" element={<ChartBuilderPage />} />
              <Route path="maps" element={<MapsPage />} />
              <Route path="maps/:mapId" element={<MapBuilderPage />} />
              <Route path="timesheets" element={<TimesheetsPage />} />
              <Route path="timesheets/:timesheetId" element={<TimesheetBuilderPage />} />
              <Route path="lookups" element={<LookupListPage />} />
              <Route path="knowledge-bases" element={<KnowledgeBasesListPage />} />
              <Route path="knowledge-bases/:kbId" element={<KnowledgeBaseDetailPage />} />
              <Route path="mcp-servers" element={<McpServersPage />} />
              <Route path="designer" element={<RedirectAppToOrg />} />
              <Route path="audit" element={<AppAuditLogPage />} />
            </Route>

          </Route>

          {/* Published portal — standalone, no AppShell. Wrapped in its own
              offline-first, persisted QueryClient (separate from the global one).
              /published is the PWA launch target: a picker of the user's apps. */}
          <Route path="/published" element={<PublishedQueryClientProvider><PublishedLauncher /></PublishedQueryClientProvider>} />
          <Route path="/published/:orgId/:appId" element={<PublishedQueryClientProvider><PublishedPortal /></PublishedQueryClientProvider>} />
          <Route path="/published/:orgId/:appId/:pageId" element={<PublishedQueryClientProvider><PublishedPortal /></PublishedQueryClientProvider>} />

          <Route path="/" element={<Navigate to="/home" replace />} />
          <Route path="*" element={<Navigate to="/home" replace />} />
        </Routes>
        {/* One Toaster for the whole app. `toast()` is a module-level
            publisher, so without a mounted Toaster every call is a silent
            no-op — which is what the grid, the dashboard and form saves were
            until now (only the published portal mounted one). */}
        <Toaster />
      </BrowserRouter>
    </QueryClientProvider>
    </ThemeProvider>
  )
}

export default App
