import { useEffect, useMemo, useState } from 'react'
import { ModelSelect } from '@/components/agents/ModelSelect'
import { useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft, Save, Sparkles, CheckCircle2, Wrench,
  Settings2, ChevronRight, ChevronLeft,
} from 'lucide-react'
import { agentsApi } from '@/api/agents'
import { toolsApi } from '@/api/tools'
import { mcpServersApi } from '@/api/mcpServers'
import { integrationsApi } from '@/api/integrations'
import { Input, Textarea } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { AgentChat } from '@/components/agents/AgentChat'
import { cn } from '@/utils/cn'

// The model list comes from the app's AI provider — see ModelSelect.

type RightTab = 'tools' | 'settings'

export function AgentBuilderPage() {
  const { orgId, appId, agentId } = useParams<{ orgId: string; appId: string; agentId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [rightTab, setRightTab] = useState<RightTab>('tools')
  const [rightCollapsed, setRightCollapsed] = useState<boolean>(() => {
    if (typeof window === 'undefined') return false
    return window.localStorage.getItem('agentBuilder.rightCollapsed') === '1'
  })

  useEffect(() => {
    if (typeof window === 'undefined') return
    window.localStorage.setItem('agentBuilder.rightCollapsed', rightCollapsed ? '1' : '0')
  }, [rightCollapsed])

  // Settings mirrors
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [systemPrompt, setSystemPrompt] = useState('')
  // '' = the app's default model (provider settings).
  const [model, setModel] = useState('')
  const [maxTokens, setMaxTokens] = useState(2048)
  const [runtimeId, setRuntimeId] = useState<string | null>(null)
  const [savedAt, setSavedAt] = useState<number | null>(null)

  const { data: agent } = useQuery({
    queryKey: ['agent', agentId],
    queryFn: () => agentsApi.get(orgId!, appId!, agentId!),
    enabled: !!agentId,
  })

  const { data: allTools = [] } = useQuery({
    queryKey: ['tools', orgId, appId],
    queryFn: () => toolsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: allMcpServers = [] } = useQuery({
    queryKey: ['mcp-servers', appId],
    queryFn: () => mcpServersApi.list(appId!),
    enabled: !!appId,
  })
  const { data: agentMcpServers = [] } = useQuery({
    queryKey: ['agent-mcp-servers', agentId],
    queryFn: () => mcpServersApi.forAgent(agentId!),
    enabled: !!agentId,
  })

  // On Azure AI Foundry's OpenAI-family route, MCP servers (Anthropic's
  // server-side connector) don't run. Say so rather than letting the settings
  // silently mislead. (The model picker reads the provider itself.)
  const { data: appIntegrations = [] } = useQuery({
    queryKey: ['app-integrations', appId],
    queryFn: () => integrationsApi.list(appId!),
    enabled: !!appId,
  })
  const isAzureProvider = appIntegrations.some(
    (i) => i.integration_type === 'anthropic' && i.configured && i.metadata?.provider === 'azure',
  )

  useEffect(() => {
    if (!agent) return
    setName(agent.name)
    setDescription(agent.description ?? '')
    setSystemPrompt(agent.system_prompt ?? '')
    setModel(agent.model ?? '')
    setMaxTokens(agent.max_tokens)
  }, [agent])

  const attachedToolIds = useMemo(() => new Set((agent?.tools ?? []).map((t) => t.id)), [agent])

  const updateMutation = useMutation({
    mutationFn: (data: Parameters<typeof agentsApi.update>[3]) => agentsApi.update(orgId!, appId!, agentId!, data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['agent', agentId] })
      qc.invalidateQueries({ queryKey: ['agents', orgId, appId] })
      setSavedAt(Date.now())
    },
  })

  const setToolsMutation = useMutation({
    mutationFn: (toolIds: string[]) => agentsApi.setTools(orgId!, appId!, agentId!, toolIds),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['agent', agentId] }),
  })

  const attachedMcpIds = useMemo(() => new Set(agentMcpServers.map((s) => s.id)), [agentMcpServers])
  const setMcpMutation = useMutation({
    mutationFn: (ids: string[]) => mcpServersApi.setForAgent(agentId!, ids),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['agent-mcp-servers', agentId] }),
  })
  const toggleMcp = (id: string) => {
    if (isSystem) return
    const current = new Set(attachedMcpIds)
    if (current.has(id)) current.delete(id)
    else current.add(id)
    setMcpMutation.mutate(Array.from(current))
  }

  const handleSave = () => {
    updateMutation.mutate({
      name: name.trim() || agent?.name,
      description: description || null,
      system_prompt: systemPrompt || null,
      model,
      max_tokens: maxTokens,
    })
  }

  const toggleTool = (toolId: string) => {
    if (isSystem) return
    const current = new Set(attachedToolIds)
    if (current.has(toolId)) current.delete(toolId)
    else current.add(toolId)
    setToolsMutation.mutate(Array.from(current))
  }

  const justSaved = savedAt && Date.now() - savedAt < 2500
  const isSystem = Boolean(agent?.is_system)
  const showSave = !isSystem && rightTab === 'settings' && !rightCollapsed

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center gap-3 mb-4 shrink-0">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/agents`)}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <div className="min-w-0">
          <h1 className="text-xl font-semibold text-foreground flex items-center gap-2">
            <span className="truncate">{agent?.name ?? 'Agent Builder'}</span>
            {isSystem && (
              <span className="text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded bg-accent/15 text-accent font-medium shrink-0">
                System
              </span>
            )}
          </h1>
          {agent?.description && <p className="text-sm text-muted-foreground mt-0.5 truncate">{agent.description}</p>}
        </div>
        <Badge variant="secondary" className="ml-2 gap-1.5 shrink-0">
          <Sparkles className="h-3 w-3" />
          agent
        </Badge>
        <Badge variant="outline" className="shrink-0">
          {agent?.tools.length ?? 0} tool{(agent?.tools.length ?? 0) !== 1 ? 's' : ''}
        </Badge>
        {runtimeId === null && <Badge variant="outline" className="shrink-0">runtime: auto</Badge>}
        <div className="ml-auto flex items-center gap-2 shrink-0">
          {justSaved && (
            <span className="flex items-center gap-1 text-xs text-success">
              <CheckCircle2 className="h-3.5 w-3.5" />
              Saved
            </span>
          )}
          {/* Clear History lives in the chat header now — one control, in the
              surface it acts on, shared with the App Builder dock. */}
          {showSave && (
            <button
              onClick={handleSave}
              disabled={updateMutation.isPending}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-primary text-primary-foreground hover:bg-primary/90 disabled:opacity-50 text-sm font-medium transition-colors"
            >
              <Save className="h-3.5 w-3.5" />
              Save
            </button>
          )}
        </div>
      </div>

      {/* System-agent banner */}
      {isSystem && (
        <div className="mb-3 rounded-md border border-accent/30 bg-accent/5 px-4 py-2.5 text-xs text-accent shrink-0">
          This is a platform system agent. Its configuration and tools are managed by Pike and
          cannot be modified — you can still chat with it and inspect its tools/settings.
        </div>
      )}

      {/* Main grid: chat (flex-1) + right panel (fixed when expanded, narrow rail when collapsed) */}
      <div
        className={cn(
          'grid gap-4 flex-1 min-h-0',
          rightCollapsed ? 'grid-cols-[1fr_44px]' : 'grid-cols-[1fr_360px]',
        )}
      >
        {/* ── Chat surface — shared with the App Builder dock ─────────────── */}
        <AgentChat
          orgId={orgId!}
          appId={appId!}
          agentId={agentId!}
          agent={agent}
          runtimeId={runtimeId}
          onRuntimeId={setRuntimeId}
        />

        {/* ── Right panel (Tools / Settings tabs) ────────────────────────── */}
        {rightCollapsed ? (
          // Collapsed rail: just icon stubs + expand chevron.
          <div className="flex flex-col items-center gap-1 rounded-lg border border-border bg-card py-2">
            <button
              onClick={() => setRightCollapsed(false)}
              title="Expand panel"
              className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <div className="w-full border-t border-border my-1" />
            <button
              onClick={() => { setRightTab('tools'); setRightCollapsed(false) }}
              title={`Tools (${attachedToolIds.size})`}
              className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors relative"
            >
              <Wrench className="h-4 w-4" />
              {attachedToolIds.size > 0 && (
                <span className="absolute -top-0.5 -right-0.5 text-[9px] leading-none rounded-full bg-accent text-accent-foreground px-1 py-0.5 font-medium">
                  {attachedToolIds.size}
                </span>
              )}
            </button>
            <button
              onClick={() => { setRightTab('settings'); setRightCollapsed(false) }}
              title="Settings"
              className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
            >
              <Settings2 className="h-4 w-4" />
            </button>
          </div>
        ) : (
          <div className="flex flex-col rounded-lg border border-border bg-card overflow-hidden">
            {/* Tab strip + collapse chevron */}
            <div className="shrink-0 flex items-center border-b border-border bg-surface">
              <TabButton
                active={rightTab === 'tools'}
                onClick={() => setRightTab('tools')}
                icon={Wrench}
                label="Tools"
                count={attachedToolIds.size}
              />
              <TabButton
                active={rightTab === 'settings'}
                onClick={() => setRightTab('settings')}
                icon={Settings2}
                label="Settings"
              />
              <button
                onClick={() => setRightCollapsed(true)}
                title="Collapse panel"
                className="ml-auto mr-2 p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
              >
                <ChevronRight className="h-4 w-4" />
              </button>
            </div>

            {/* Tab body */}
            <div className="flex-1 overflow-y-auto p-4">
              {rightTab === 'tools' && (
                <>
                  <ToolsPanel
                    allTools={allTools}
                    attachedToolIds={attachedToolIds}
                    isSystem={isSystem}
                    disabled={setToolsMutation.isPending}
                    onToggle={toggleTool}
                  />
                  <div className="mt-4 pt-3 border-t border-border">
                    <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">
                      MCP Servers ({attachedMcpIds.size})
                    </p>
                    {isAzureProvider && (
                      <p className="text-[11px] text-amber-600 dark:text-amber-500 mb-2">
                        MCP servers run on Anthropic only — this app is configured for Azure AI Foundry,
                        so attached servers are skipped at run time.
                      </p>
                    )}
                    {allMcpServers.length === 0 ? (
                      <p className="text-[11px] text-muted-foreground/70 italic">
                        No MCP servers in this app. Add one under the MCP Servers page, then attach it here.
                      </p>
                    ) : (
                      <div className="space-y-1">
                        {allMcpServers.map((s) => (
                          <label
                            key={s.id}
                            className={`flex items-center gap-2 px-2 py-1.5 rounded-md ${isSystem ? 'opacity-60' : 'hover:bg-muted/30 cursor-pointer'}`}
                          >
                            <input
                              type="checkbox"
                              checked={attachedMcpIds.has(s.id)}
                              disabled={isSystem || setMcpMutation.isPending}
                              onChange={() => toggleMcp(s.id)}
                              className="h-3.5 w-3.5 rounded accent-primary"
                            />
                            <span className="text-xs text-foreground truncate">{s.name}</span>
                            <span className="text-[10px] text-muted-foreground/50 truncate ml-auto max-w-[140px]">{s.url}</span>
                          </label>
                        ))}
                      </div>
                    )}
                  </div>
                </>
              )}
              {rightTab === 'settings' && (
                <SettingsPanel
                  name={name}
                  description={description}
                  systemPrompt={systemPrompt}
                  model={model}
                  maxTokens={maxTokens}
                  isSystem={isSystem}
                  appId={appId}
                  onName={setName}
                  onDescription={setDescription}
                  onSystemPrompt={setSystemPrompt}
                  onModel={setModel}
                  onMaxTokens={setMaxTokens}
                />
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}


// ── Sub-components ───────────────────────────────────────────────────────────

function TabButton({
  active, onClick, icon: Icon, label, count,
}: {
  active: boolean
  onClick: () => void
  icon: React.ElementType
  label: string
  count?: number
}) {
  return (
    <button
      onClick={onClick}
      className={cn(
        'flex-1 flex items-center justify-center gap-2 px-3 py-2.5 text-xs font-semibold uppercase tracking-wide transition-colors',
        active
          ? 'bg-card text-foreground border-b-2 border-primary'
          : 'text-muted-foreground hover:text-foreground hover:bg-muted/40 border-b-2 border-transparent',
      )}
    >
      <Icon className="h-3.5 w-3.5" />
      {label}
      {typeof count === 'number' && count > 0 && (
        <span className="text-[10px] font-normal text-muted-foreground">({count})</span>
      )}
    </button>
  )
}


function ToolsPanel({
  allTools, attachedToolIds, isSystem, disabled, onToggle,
}: {
  allTools: { id: string; name: string; description: string | null; is_system: boolean }[]
  attachedToolIds: Set<string>
  isSystem: boolean
  disabled: boolean
  onToggle: (toolId: string) => void
}) {
  if (allTools.length === 0) {
    return (
      <p className="text-sm text-muted-foreground italic">
        No tools defined yet. Create tools first, then attach them here.
      </p>
    )
  }
  return (
    <div className="space-y-1.5">
      {allTools.map((t) => {
        const checked = attachedToolIds.has(t.id)
        return (
          <button
            key={t.id}
            onClick={() => onToggle(t.id)}
            disabled={isSystem || disabled}
            className={cn(
              'w-full flex items-start gap-2.5 rounded-md border px-3 py-2 text-left text-sm transition-colors disabled:cursor-not-allowed',
              checked
                ? 'border-primary/50 bg-primary/5'
                : 'border-border bg-surface hover:border-primary/30 hover:bg-primary/5',
              isSystem && 'opacity-90',
            )}
          >
            <div className={cn(
              'mt-0.5 h-3.5 w-3.5 shrink-0 rounded-sm border flex items-center justify-center',
              checked ? 'border-primary bg-primary text-primary-foreground' : 'border-border',
            )}>
              {checked && <CheckCircle2 className="h-3 w-3" />}
            </div>
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-1.5">
                <Wrench className="h-3 w-3 text-muted-foreground shrink-0" />
                <span className="text-foreground truncate">{t.name}</span>
                {t.is_system && (
                  <span className="text-[9px] uppercase tracking-wide px-1 py-0.5 rounded bg-accent/15 text-accent font-medium shrink-0">
                    sys
                  </span>
                )}
              </div>
              {t.description && (
                <p className="text-[11px] text-muted-foreground mt-0.5 line-clamp-2">{t.description}</p>
              )}
            </div>
          </button>
        )
      })}
    </div>
  )
}


function SettingsPanel({
  appId, name, description, systemPrompt, model, maxTokens, isSystem,
  onName, onDescription, onSystemPrompt, onModel, onMaxTokens,
}: {
  appId: string | undefined
  name: string
  description: string
  systemPrompt: string
  model: string
  maxTokens: number
  isSystem: boolean
  onName: (v: string) => void
  onDescription: (v: string) => void
  onSystemPrompt: (v: string) => void
  onModel: (v: string) => void
  onMaxTokens: (v: number) => void
}) {
  return (
    <div className="flex flex-col gap-3">
      <Input
        label="Name"
        value={name}
        disabled={isSystem}
        onChange={(e) => onName(e.target.value)}
      />
      <Textarea
        label="Description"
        value={description}
        disabled={isSystem}
        onChange={(e) => onDescription(e.target.value)}
        rows={2}
      />
      <div className="flex flex-col gap-1.5">
        <label className="text-sm font-medium text-foreground">System Prompt</label>
        <textarea
          value={systemPrompt}
          onChange={(e) => onSystemPrompt(e.target.value)}
          disabled={isSystem}
          placeholder="You are a helpful assistant for…"
          className="min-h-[140px] rounded-md border border-input bg-transparent px-3 py-2 text-xs font-mono text-foreground placeholder:text-muted-foreground/50 focus:outline-none focus:ring-2 focus:ring-ring disabled:opacity-70 disabled:cursor-not-allowed"
          spellCheck={false}
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <label className="text-sm font-medium text-foreground">Model</label>
        <ModelSelect appId={appId} value={model} onChange={onModel} disabled={isSystem} />
      </div>
      <div className="flex flex-col gap-1.5">
        <Input
          label="Max Tokens"
          type="number"
          min={1}
          max={32000}
          value={maxTokens}
          disabled={isSystem}
          onChange={(e) => onMaxTokens(Number.parseInt(e.target.value || '0', 10) || 0)}
        />
        <p className="text-[11px] text-muted-foreground">
          Ceiling on how long ONE reply can be — not a usage budget. Too low and a long
          answer is cut off mid-sentence, so leave it generous.
        </p>
      </div>
    </div>
  )
}
