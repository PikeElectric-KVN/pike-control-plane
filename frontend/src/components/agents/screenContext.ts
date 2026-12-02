import { useMatch } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { dataGridsApi } from '@/api/dataGrids'
import { formsApi } from '@/api/forms'
import { reportsApi, dashboardsApi } from '@/api/reports'
import { workflowsApi } from '@/api/workflows'
import { rulesApi } from '@/api/rules'
import { lookupsApi } from '@/api/lookups'
import { agentsApi } from '@/api/agents'
import { toolsApi } from '@/api/tools'
import { sectionsApi } from '@/api/sections'
import { viewsApi } from '@/api/views'
import { knowledgeBasesApi } from '@/api/knowledgeBases'

/** Human names for the first path segment under /orgs/:orgId/apps/:appId/.
 *  Only listed sections produce a chip — an unmapped route returns null rather
 *  than guessing, so the agent is never told something wrong. */
const SECTION_LABELS: Record<string, string> = {
  tables: 'Tables',
  forms: 'Forms',
  tools: 'Tools',
  rules: 'Rules',
  'data-grids': 'Data grids',
  agents: 'Agents',
  reports: 'Reports',
  pages: 'Pages',
  dashboards: 'Pages',
  sections: 'Sections',
  views: 'SQL views',
  workflows: 'Workflows',
  'workflow-runs': 'Workflow runs',
  triggers: 'Workflow triggers',
  publish: 'Publishing',
  members: 'Members',
  roles: 'Roles',
  kanbans: 'Kanbans',
  schedules: 'Schedules',
  charts: 'Charts',
  maps: 'Maps',
  timesheets: 'Timesheets',
  lookups: 'Lookups',
  'knowledge-bases': 'Knowledge bases',
  'mcp-servers': 'MCP servers',
  designer: 'Database designer',
  settings: 'App settings',
  audit: 'Audit log',
}

type NameFetcher = (orgId: string, appId: string, id: string) => Promise<{ name?: string | null } | null | undefined>

/** How to look up the NAME of the thing a section's URL points at. Sections
 *  not listed here (runs, triggers, …) just show their id. */
const NAME_FETCHERS: Record<string, NameFetcher> = {
  'data-grids': (_o, _a, id) => dataGridsApi.get(id),
  forms: (o, a, id) => formsApi.get(o, a, id),
  reports: (o, a, id) => reportsApi.get(o, a, id),
  kanbans: (o, a, id) => reportsApi.get(o, a, id),
  schedules: (o, a, id) => reportsApi.get(o, a, id),
  charts: (o, a, id) => reportsApi.get(o, a, id),
  maps: (o, a, id) => reportsApi.get(o, a, id),
  timesheets: (o, a, id) => reportsApi.get(o, a, id),
  pages: (o, a, id) => dashboardsApi.get(o, a, id),
  dashboards: (o, a, id) => dashboardsApi.get(o, a, id),
  workflows: (o, a, id) => workflowsApi.get(o, a, id),
  rules: (_o, _a, id) => rulesApi.get(id),
  lookups: (_o, _a, id) => lookupsApi.get(id),
  agents: (o, a, id) => agentsApi.get(o, a, id),
  tools: (o, a, id) => toolsApi.get(o, a, id),
  sections: (o, a, id) => sectionsApi.get(o, a, id),
  views: async (_o, a, id) => (await viewsApi.list(a)).find((v) => v.id === id),
  'knowledge-bases': (_o, a, id) => knowledgeBasesApi.get(a, id),
}

const UUIDISH = /^[0-9a-f-]{8,}$/i

/** A one-line description of the app screen the user is looking at, for the
 *  App Builder dock to send along with "change this" — e.g.
 *  "Data grids · Stock Requests (53cd4ef2-…)". The name tells the user (and
 *  the agent) what's meant at a glance; the id in brackets stays so the agent
 *  can act on exactly that resource. The name lookup is cached per resource
 *  and falls back to the id alone while loading or if it fails.
 */
export function useScreenContext(): string | null {
  const match = useMatch('/orgs/:orgId/apps/:appId/*')
  const orgId = match?.params.orgId ?? ''
  const appId = match?.params.appId ?? ''
  const splat = match?.params['*'] ?? ''
  const [section, id] = splat.split('/')
  const fetcher = section && id && UUIDISH.test(id) ? NAME_FETCHERS[section] : undefined
  const { data: name } = useQuery({
    queryKey: ['screen-context-name', section, id],
    queryFn: async () => {
      const res = await fetcher!(orgId, appId, id)
      return (res?.name ?? '').trim() || null
    },
    enabled: !!fetcher && !!orgId && !!appId,
    staleTime: 300_000,
    retry: false,
  })
  if (!section) return 'App home'
  const label = SECTION_LABELS[section]
  if (!label) return null
  if (!id) return label
  return name ? `${label} · ${name} (${id})` : `${label} · id ${id}`
}

/** Stable identity of a screen-context label: "Data grids · Stock Requests (id)"
 *  and "Data grids · id <id>" are the same screen. */
export function screenKey(label: string | null): string | null {
  if (!label) return null
  const m = label.match(/^(.*?) · (?:id (.+)|.*\((.+)\))$/)
  return m ? `${m[1]}|${m[2] ?? m[3]}` : label
}
