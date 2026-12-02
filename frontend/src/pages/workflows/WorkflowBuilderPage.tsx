import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ModelSelect } from '@/components/agents/ModelSelect'
import { useNavigate, useParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import {
  ReactFlow,
  ReactFlowProvider,
  Background,
  Controls,
  MiniMap,
  useNodesState,
  useEdgesState,
  useReactFlow,
  Handle,
  Position,
  addEdge,
  BackgroundVariant,
  MarkerType,
  Panel,
  type Node,
  type Edge,
  type Connection,
  type NodeProps,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {
  ArrowLeft, Save, Play, Zap, GitBranch, RotateCcw, Square,
  Mail, Bell, Code2, Database, Webhook, CheckSquare, Settings,
  ChevronDown, Plus, Trash2, Loader2, AlertCircle, AlertTriangle,
  History, CheckCircle2, XCircle, Clock, ChevronRight, ChevronDown as ChevronDownIcon,
  Globe, Wand2, Bot, GitFork, Bug, Download, Wrench,
  Maximize2, X, Sparkles, FileText, Upload,
} from 'lucide-react'
import * as Dialog from '@radix-ui/react-dialog'
import CodeMirror from '@uiw/react-codemirror'
import { dracula } from '@uiw/codemirror-theme-dracula'
import { python } from '@codemirror/lang-python'
import { json } from '@codemirror/lang-json'
import { EditorView } from '@codemirror/view'
import type { EditorView as EditorViewType } from '@codemirror/view'
import { useTheme } from 'next-themes'
import { isLightTheme } from '@/lib/themes'
import { workflowsApi } from '@/api/workflows'
import { toolsApi } from '@/api/tools'
import { agentsApi } from '@/api/agents'
import { workflowSecretsApi, type WorkflowSecret } from '@/api/workflowSecrets'
import { rulesApi } from '@/api/rules'
import { aiApi } from '@/api/ai'
import { tablesApi } from '@/api/tables'
import { documentTemplatesApi } from '@/api/documentTemplates'
import { RuntimePicker } from '@/components/RuntimePicker'
import { CompactJsonView } from '@/components/CompactJsonView'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { Modal } from '@/components/ui/modal'
import { cn } from '@/utils/cn'
import type { Branch, FlowGraph, FlowNodeData, LoopConfig, NodeType, TriggerType } from '@/types'
// Import the workflow-flavoured ActionType directly — `@/types` no longer
// re-exports it (its barrel resolves the collision with role.ActionType in
// favour of role's permission-action union).
import type { ActionType } from '@/types/workflow'

// ── Node colour palette ────────────────────────────────────────────────────────
const NODE_COLORS: Record<NodeType, { bg: string; border: string; icon: string }> = {
  trigger:  { bg: 'bg-emerald-500/10', border: 'border-emerald-500/50', icon: 'text-emerald-400' },
  action:   { bg: 'bg-indigo-500/10',  border: 'border-indigo-500/50',  icon: 'text-indigo-400'  },
  if_else:  { bg: 'bg-amber-500/10',   border: 'border-amber-500/50',   icon: 'text-amber-400'   },
  switch:   { bg: 'bg-purple-500/10',  border: 'border-purple-500/50',  icon: 'text-purple-400'  },
  loop:     { bg: 'bg-cyan-500/10',    border: 'border-cyan-500/50',    icon: 'text-cyan-400'    },
  parallel: { bg: 'bg-orange-500/10',  border: 'border-orange-500/50',  icon: 'text-orange-400'  },
  end:      { bg: 'bg-rose-500/10',    border: 'border-rose-500/50',    icon: 'text-rose-400'    },
}

const ACTION_ICONS: Record<string, React.ReactNode> = {
  send_email:                    <Mail className="h-3.5 w-3.5" />,
  send_notification:             <Bell className="h-3.5 w-3.5" />,
  python:                        <Code2 className="h-3.5 w-3.5" />,
  create_record:                 <Database className="h-3.5 w-3.5" />,
  update_record:                 <Database className="h-3.5 w-3.5" />,
  webhook:                       <Webhook className="h-3.5 w-3.5" />,
  rest_api:                      <Globe className="h-3.5 w-3.5" />,
  agent:                         <Bot className="h-3.5 w-3.5" />,
  approval:                      <CheckSquare className="h-3.5 w-3.5" />,
  tool:                          <Wrench className="h-3.5 w-3.5" />,
  generate_document:             <FileText className="h-3.5 w-3.5" />,
}

const TRIGGER_LABELS: Record<string, string> = {
  record_created: 'Record Created',
  record_updated: 'Record Updated',
  record_deleted: 'Record Deleted',
  scheduled:      'Scheduled (Cron)',
  manual:         'Manual Trigger',
}

// ── Fullscreen code/JSON editor ────────────────────────────────────────────────
//
// Used by the Python action step and by the Debug panel's record/context fields.
// Lives here (not in /components) because it's tightly coupled to the workflow
// builder's editing surfaces — keeps imports local and avoids over-abstracting.

const CM_LIGHT_THEMES = new Set(['light', 'lavender', 'sky', 'sage', 'blush', 'sand'])

function FullscreenCodeEditor({
  open, title, value, onChange, language, onClose,
}: {
  open: boolean
  title: string
  value: string
  onChange: (v: string) => void
  language: 'python' | 'json'
  onClose: () => void
}) {
  const { resolvedTheme } = useTheme()
  const isLight = CM_LIGHT_THEMES.has(resolvedTheme ?? '')
  const [formatError, setFormatError] = useState<string | null>(null)

  const extensions = language === 'python' ? [python()] : [json()]

  // JSON-only "Format" button: pretty-print with 2-space indent. Surfaces a
  // parse error inline rather than silently failing so users see why nothing
  // happened on invalid JSON.
  const handleFormat = () => {
    setFormatError(null)
    try {
      const parsed = JSON.parse(value || '{}')
      onChange(JSON.stringify(parsed, null, 2))
    } catch (e) {
      setFormatError((e as Error).message)
    }
  }

  return (
    <Dialog.Root open={open} onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm data-[state=open]:animate-fade-in" />
        <Dialog.Content
          aria-describedby={undefined}
          className="fixed left-1/2 top-1/2 z-50 w-[94vw] h-[92vh] -translate-x-1/2 -translate-y-1/2 rounded-lg border border-border bg-card shadow-xl flex flex-col"
        >
          <div className="flex items-center gap-2 p-3 border-b border-border shrink-0">
            <Dialog.Title className="text-sm font-medium text-foreground truncate flex-1" title={title}>
              {title}
            </Dialog.Title>
            {language === 'json' && (
              <Button variant="ghost" size="sm" onClick={handleFormat} title="Pretty-print JSON (2-space indent)">
                <Sparkles className="h-3.5 w-3.5 mr-1" /> Format
              </Button>
            )}
            <Button variant="ghost" size="icon-sm" onClick={onClose}>
              <X className="h-4 w-4" />
            </Button>
          </div>
          {formatError && (
            <div className="px-3 py-1.5 border-b border-border bg-destructive/10 text-[11px] text-destructive flex items-center gap-1.5 shrink-0">
              <AlertCircle className="h-3 w-3" /> Invalid JSON: {formatError}
            </div>
          )}
          <div className="flex-1 overflow-hidden">
            <CodeMirror
              value={value}
              height="100%"
              theme={isLight ? 'light' : dracula}
              extensions={extensions}
              onChange={onChange}
              basicSetup={{
                lineNumbers: true,
                highlightActiveLine: true,
                foldGutter: true,
                indentOnInput: true,
                bracketMatching: true,
                closeBrackets: true,
                autocompletion: true,
              }}
              style={{ height: '100%', fontSize: '13px' }}
            />
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

// ── Shared node shell ──────────────────────────────────────────────────────────
function NodeShell({
  nodeType, label, selected, children, sourceHandles,
}: {
  nodeType: NodeType
  label: string
  selected?: boolean
  children?: React.ReactNode
  sourceHandles?: Array<{ id: string; label: string }>
}) {
  const { bg, border } = NODE_COLORS[nodeType] ?? NODE_COLORS.action
  return (
    <div
      className={cn(
        'min-w-[200px] max-w-[260px] rounded-xl border-2 text-xs transition-all duration-100 shadow-xl',
        bg, border,
        selected && 'ring-2 ring-white/30',
      )}
      style={{ background: 'hsl(var(--surface-raised))' }}
    >
      <Handle type="target" position={Position.Top} className="!w-2.5 !h-2.5 !bg-white/30 !border-2 !border-white/20" />
      <div className={cn('px-3 py-2 rounded-t-xl border-b border-white/5', bg)}>
        <span className="font-semibold text-foreground truncate block">{label}</span>
      </div>
      {children && <div className="px-3 py-2">{children}</div>}

      {sourceHandles && <div className="pb-5" />}

      {sourceHandles ? (
        sourceHandles.map((h, i) => {
          const pct = ((i + 1) / (sourceHandles.length + 1)) * 100
          return (
            <div key={h.id}>
              <div
                style={{ position: 'absolute', bottom: 14, left: `${pct}%`, transform: 'translateX(-50%)' }}
                className="text-[10px] text-muted-foreground pointer-events-none whitespace-nowrap"
              >
                {h.label}
              </div>
              <Handle
                type="source"
                position={Position.Bottom}
                id={h.id}
                style={{ left: `${pct}%`, transform: 'translate(-50%, 50%)' }}
                className="!w-2.5 !h-2.5 !bg-white/30 !border-2 !border-white/20"
              />
            </div>
          )
        })
      ) : (
        <Handle type="source" position={Position.Bottom} className="!w-2.5 !h-2.5 !bg-white/30 !border-2 !border-white/20" />
      )}
    </div>
  )
}

// ── Custom node components ─────────────────────────────────────────────────────

/** Fixed entry-point node — always present, not draggable, not deletable. */

function ActionNode({ data, selected }: NodeProps) {
  const d = data as FlowNodeData
  return (
    <NodeShell nodeType="action" label={d.label || d.actionType || 'Action'} selected={selected}>
      <div className="flex items-center gap-1.5 text-muted-foreground">
        {ACTION_ICONS[d.actionType ?? ''] ?? <Settings className="h-3.5 w-3.5" />}
        <span>{d.actionType ?? 'Select action…'}</span>
      </div>
    </NodeShell>
  )
}

function IfElseNode({ data, selected }: NodeProps) {
  const d = data as FlowNodeData
  return (
    <NodeShell
      nodeType="if_else"
      label={d.label || 'If / Else'}
      selected={selected}
      sourceHandles={[
        { id: 'branch-0', label: 'Yes ✓' },
        { id: 'branch-1', label: 'No ✗'  },
      ]}
    >
      <span className="text-muted-foreground">
        {d.branches?.[0]?.condition
          ? `If ${d.branches[0].condition.field} ${d.branches[0].condition.op} ${d.branches[0].condition.value ?? ''}`
          : 'Configure condition…'}
      </span>
    </NodeShell>
  )
}

function SwitchNode({ data, selected }: NodeProps) {
  const d = data as FlowNodeData
  const branches = d.branches ?? []
  const handles = [
    ...branches.map((b, i) => ({ id: `branch-${i}`, label: b.label || `Case ${i + 1}` })),
    { id: 'default', label: 'Default' },
  ]
  return (
    <NodeShell nodeType="switch" label={d.label || 'Switch'} selected={selected} sourceHandles={handles}>
      <span className="text-muted-foreground">
        {(d.actionConfig?.switch_field as string) ?? 'Configure switch field…'}
      </span>
    </NodeShell>
  )
}

function LoopNode({ data, selected }: NodeProps) {
  const d = data as FlowNodeData
  return (
    <NodeShell
      nodeType="loop"
      label={d.label || 'Loop'}
      selected={selected}
      sourceHandles={[
        { id: 'body', label: 'Body →' },
        { id: 'exit', label: 'Done →' },
      ]}
    >
      <span className="text-muted-foreground">
        {d.loopConfig?.items_field ? `For each in ${d.loopConfig.items_field}` : 'Configure loop…'}
      </span>
    </NodeShell>
  )
}

function ParallelNode({ data, selected }: NodeProps) {
  const d = data as FlowNodeData
  const branches = d.branches ?? [{ label: 'Branch 1' }, { label: 'Branch 2' }]
  const handles = [
    ...branches.map((b, i) => ({ id: `branch-${i}`, label: b.label || `Branch ${i + 1}` })),
    { id: 'after', label: 'After all' },
  ]
  return (
    <NodeShell nodeType="parallel" label={d.label || 'Parallel'} selected={selected} sourceHandles={handles}>
      <div className="flex items-center gap-1.5 text-muted-foreground">
        <GitFork className="h-3.5 w-3.5" />
        <span>{branches.length} parallel branch{branches.length !== 1 ? 'es' : ''}</span>
      </div>
    </NodeShell>
  )
}

function EndNode({ selected }: NodeProps) {
  return (
    <div
      className={cn(
        'w-14 h-14 rounded-full border-2 flex items-center justify-center shadow-xl transition-all',
        NODE_COLORS.end.bg, NODE_COLORS.end.border,
        selected && 'ring-2 ring-white/30',
      )}
      style={{ background: 'hsl(var(--surface-raised))' }}
    >
      <Handle type="target" position={Position.Top} className="!w-2 !h-2 !bg-white/30 !border-2 !border-white/20" />
      <Square className="h-4 w-4 text-rose-400" />
    </div>
  )
}

const nodeTypes = {
  actionNode:   ActionNode,
  ifElseNode:   IfElseNode,
  switchNode:   SwitchNode,
  loopNode:     LoopNode,
  parallelNode: ParallelNode,
  endNode:      EndNode,
}

const RFTYPE: Record<Exclude<NodeType, 'trigger'>, string> = {
  action:   'actionNode',
  if_else:  'ifElseNode',
  switch:   'switchNode',
  loop:     'loopNode',
  parallel: 'parallelNode',
  end:      'endNode',
}

// ── Palette ────────────────────────────────────────────────────────────────────
interface PaletteItem {
  nodeType: Exclude<NodeType, 'trigger'>
  actionType?: ActionType
  label: string
  icon: React.ReactNode
  description: string
}

const PALETTE: Array<{ section: string; items: PaletteItem[] }> = [
  {
    section: 'Flow Control',
    items: [
      { nodeType: 'if_else',  label: 'If / Else',  icon: <GitBranch className="h-4 w-4" />,   description: 'Branch on condition'      },
      { nodeType: 'switch',   label: 'Switch',     icon: <ChevronDown className="h-4 w-4" />, description: 'Multi-way branch'          },
      { nodeType: 'loop',     label: 'Loop',       icon: <RotateCcw className="h-4 w-4" />,   description: 'Iterate over list'         },
      { nodeType: 'parallel', label: 'Parallel',   icon: <GitFork className="h-4 w-4" />,     description: 'Run branches concurrently' },
      { nodeType: 'end',      label: 'End',        icon: <Square className="h-4 w-4" />,      description: 'Stop execution'           },
    ],
  },
  {
    section: 'Actions',
    items: [
      { nodeType: 'action', actionType: 'send_email',        label: 'Send Email',    icon: <Mail className="h-4 w-4" />,        description: 'Send an email'        },
      { nodeType: 'action', actionType: 'send_notification', label: 'Notification',  icon: <Bell className="h-4 w-4" />,        description: 'Push notification'    },
      { nodeType: 'action', actionType: 'python',            label: 'Run Python',    icon: <Code2 className="h-4 w-4" />,       description: 'Execute Python code'  },
      { nodeType: 'action', actionType: 'create_record',     label: 'Create Record', icon: <Database className="h-4 w-4" />,   description: 'Insert a record'      },
      { nodeType: 'action', actionType: 'update_record',     label: 'Update Record', icon: <Database className="h-4 w-4" />,   description: 'Update a record'      },
      { nodeType: 'action', actionType: 'delete_record',     label: 'Delete Record', icon: <Database className="h-4 w-4" />,   description: 'Delete a record'      },
      { nodeType: 'action', actionType: 'webhook',           label: 'Call Webhook',  icon: <Webhook className="h-4 w-4" />,    description: 'HTTP request'         },
      { nodeType: 'action', actionType: 'rest_api',          label: 'REST API',      icon: <Globe className="h-4 w-4" />,      description: 'REST call with auth'  },
      { nodeType: 'action', actionType: 'approval',          label: 'Approval',      icon: <CheckSquare className="h-4 w-4" />, description: 'Wait for approval'   },
      { nodeType: 'action', actionType: 'agent',             label: 'AI Agent',      icon: <Bot className="h-4 w-4" />,         description: 'Call Claude with a prompt' },
      { nodeType: 'action', actionType: 'tool',              label: 'Run Tool',      icon: <Wrench className="h-4 w-4" />,      description: 'Invoke a Pike tool with input' },
      { nodeType: 'action', actionType: 'generate_document', label: 'Generate Document', icon: <FileText className="h-4 w-4" />, description: 'Fill a Word (.docx) template' },
    ],
  },
]

// ── Config panel helpers ──────────────────────────────────────────────────────

function FieldMappingEditor({
  value,
  onChange,
}: {
  value: Record<string, string>
  onChange: (v: Record<string, string>) => void
}) {
  const entries = Object.entries(value)
  const updateKey = (oldKey: string, newKey: string) => {
    const next: Record<string, string> = {}
    for (const [k, v] of Object.entries(value)) next[k === oldKey ? newKey : k] = v
    onChange(next)
  }
  const updateVal = (key: string, val: string) => onChange({ ...value, [key]: val })
  const addRow = () => onChange({ ...value, '': '' })
  const removeRow = (key: string) => { const n = { ...value }; delete n[key]; onChange(n) }

  return (
    <div className="space-y-1.5">
      {entries.map(([k, v], i) => (
        <div key={i} className="flex gap-1.5 items-center">
          <Input value={k} onChange={(e) => updateKey(k, e.target.value)} className="h-6 text-xs flex-1" placeholder="field" />
          <Input value={v} onChange={(e) => updateVal(k, e.target.value)} className="h-6 text-xs flex-1" placeholder="value or {{token}}" />
          <button onClick={() => removeRow(k)} className="text-muted-foreground hover:text-destructive shrink-0 text-base leading-none px-0.5">×</button>
        </div>
      ))}
      <button onClick={addRow} className="text-[11px] text-muted-foreground hover:text-foreground">+ Add field</button>
    </div>
  )
}
function FieldRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="mb-3">
      <label className="block text-xs text-muted-foreground mb-1">{label}</label>
      {children}
    </div>
  )
}

// ── Secret picker ─────────────────────────────────────────────────────────────

const SECRET_REF_RE = /^\{\{secret:(.+?)\}\}$/

function SecretPicker({
  value,
  onChange,
  secrets,
  placeholder,
}: {
  value: string
  onChange: (v: string) => void
  secrets: WorkflowSecret[]
  placeholder?: string
}) {
  const isRef = SECRET_REF_RE.test(value)
  const [useSecret, setUseSecret] = useState(isRef)

  const toggle = () => {
    const next = !useSecret
    setUseSecret(next)
    if (next) {
      // switch to ref mode — pre-select first secret if available
      onChange(secrets[0] ? `{{secret:${secrets[0].name}}}` : '')
    } else {
      onChange('')
    }
  }

  return (
    <div className="space-y-1">
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          onClick={toggle}
          title={useSecret ? 'Switch to plain text' : 'Use a stored secret'}
          className={cn(
            'shrink-0 px-1.5 py-0.5 rounded text-[10px] font-medium border transition-colors',
            useSecret
              ? 'bg-accent/15 border-accent/40 text-accent'
              : 'bg-transparent border-border text-muted-foreground hover:text-foreground',
          )}
        >
          🔑 {useSecret ? 'Secret' : 'Plain'}
        </button>
        {useSecret ? (
          <select
            value={value}
            onChange={(e) => onChange(e.target.value)}
            className="flex-1 h-7 text-xs bg-background border border-border rounded px-2 text-foreground"
          >
            <option value="">Select secret…</option>
            {secrets.map((s) => (
              <option key={s.id} value={`{{secret:${s.name}}}`}>{s.name}</option>
            ))}
          </select>
        ) : (
          <Input
            value={value}
            onChange={(e) => onChange(e.target.value)}
            className="h-7 text-xs flex-1"
            placeholder={placeholder}
            type="password"
          />
        )}
      </div>
      {useSecret && secrets.length === 0 && (
        <p className="text-[10px] text-amber-400">No secrets yet — create one in the Secrets panel (🔑 toolbar button).</p>
      )}
    </div>
  )
}

// ── Secrets manager panel ──────────────────────────────────────────────────────

function SecretsManagerPanel({ appId, onClose }: { appId: string; onClose: () => void }) {
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [secretValue, setSecretValue] = useState('')
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editValue, setEditValue] = useState('')
  const [createError, setCreateError] = useState<string | null>(null)

  const { data: secrets = [] } = useQuery({
    queryKey: ['workflow-secrets', appId],
    queryFn: () => workflowSecretsApi.list(appId),
  })

  const createMutation = useMutation({
    mutationFn: () => workflowSecretsApi.create(appId, { name: name.trim(), description: description.trim() || undefined, value: secretValue }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['workflow-secrets', appId] })
      setName(''); setDescription(''); setSecretValue(''); setShowCreate(false); setCreateError(null)
    },
    onError: (e: any) => setCreateError(e?.response?.data?.detail ?? 'Failed to create secret'),
  })

  const updateMutation = useMutation({
    mutationFn: ({ id, value }: { id: string; value: string }) =>
      workflowSecretsApi.update(appId, id, { value }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['workflow-secrets', appId] })
      setEditingId(null); setEditValue('')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => workflowSecretsApi.delete(appId, id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['workflow-secrets', appId] }),
  })

  return (
    <div className="w-72 shrink-0 border-l border-border flex flex-col" style={{ background: 'hsl(var(--card))' }}>
      <div className="flex items-center justify-between px-3 py-2.5 border-b border-border shrink-0">
        <span className="text-xs font-semibold text-foreground flex items-center gap-1.5">🔑 Workflow Secrets</span>
        <div className="flex items-center gap-1">
          <button
            onClick={() => setShowCreate((v) => !v)}
            className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-white/5 transition-colors"
            title="Add secret"
          >
            <Plus className="h-3.5 w-3.5" />
          </button>
          <button onClick={onClose} className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-white/5 transition-colors">
            <XCircle className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {showCreate && (
        <div className="p-3 border-b border-border space-y-2">
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="h-7 text-xs"
            placeholder="Secret name (e.g. sharepoint-token)"
          />
          <Input
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            className="h-7 text-xs"
            placeholder="Description (optional)"
          />
          <Input
            value={secretValue}
            onChange={(e) => setSecretValue(e.target.value)}
            className="h-7 text-xs"
            type="password"
            placeholder="Secret value"
          />
          {createError && <p className="text-[10px] text-destructive">{createError}</p>}
          <div className="flex gap-2">
            <Button size="sm" className="h-6 text-xs flex-1" onClick={() => createMutation.mutate()} disabled={!name.trim() || !secretValue || createMutation.isPending}>
              {createMutation.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : 'Save'}
            </Button>
            <Button size="sm" variant="outline" className="h-6 text-xs" onClick={() => { setShowCreate(false); setCreateError(null) }}>Cancel</Button>
          </div>
        </div>
      )}

      <div className="overflow-y-auto flex-1">
        {secrets.length === 0 ? (
          <p className="text-xs text-muted-foreground text-center py-8 px-3">No secrets yet.<br/>Click + to add one.</p>
        ) : (
          <div className="divide-y divide-border">
            {secrets.map((s) => (
              <div key={s.id} className="px-3 py-2.5">
                <div className="flex items-start justify-between gap-1">
                  <div className="min-w-0 flex-1">
                    <p className="text-xs font-medium text-foreground truncate">{s.name}</p>
                    {s.description && <p className="text-[10px] text-muted-foreground truncate">{s.description}</p>}
                    <p className="text-[10px] text-muted-foreground font-mono mt-0.5">{`{{secret:${s.name}}}`}</p>
                  </div>
                  <div className="flex items-center gap-0.5 shrink-0">
                    <button
                      onClick={() => { setEditingId(editingId === s.id ? null : s.id); setEditValue('') }}
                      className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-white/5 transition-colors"
                      title="Rotate value"
                    >
                      <RotateCcw className="h-3 w-3" />
                    </button>
                    <button
                      onClick={() => deleteMutation.mutate(s.id)}
                      className="p-1 rounded text-muted-foreground hover:text-destructive hover:bg-destructive/10 transition-colors"
                      title="Delete secret"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                </div>
                {editingId === s.id && (
                  <div className="mt-2 flex gap-1">
                    <Input
                      value={editValue}
                      onChange={(e) => setEditValue(e.target.value)}
                      className="h-6 text-xs flex-1"
                      type="password"
                      placeholder="New value"
                    />
                    <Button
                      size="sm" className="h-6 text-xs px-2"
                      onClick={() => updateMutation.mutate({ id: s.id, value: editValue })}
                      disabled={!editValue || updateMutation.isPending}
                    >
                      {updateMutation.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : 'OK'}
                    </Button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

const ACTION_TYPE_OPTIONS: Array<{ value: ActionType; label: string }> = [
  { value: 'send_email',                    label: 'Send Email' },
  { value: 'send_notification',             label: 'Send Notification' },
  { value: 'python',                        label: 'Run Python' },
  { value: 'create_record',                 label: 'Create Record' },
  { value: 'update_record',                 label: 'Update Record' },
  { value: 'delete_record',                 label: 'Delete Record' },
  { value: 'webhook',                       label: 'Call Webhook' },
  { value: 'rest_api',                      label: 'REST API' },
  { value: 'approval',                      label: 'Approval' },
  { value: 'agent',                         label: 'AI Agent' },
  { value: 'tool',                          label: 'Run Tool' },
  { value: 'generate_document',             label: 'Generate Document' },
]

const RECORD_ACTION_TYPES = new Set(['create_record', 'update_record', 'delete_record'])

function TableSelect({
  value, onChange, tables, required,
}: {
  value: string
  onChange: (v: string) => void
  tables: Array<{ id: string; name: string; display_name?: string | null }>
  required?: boolean
}) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className={cn(
        'w-full h-7 text-xs bg-background border rounded px-2 text-foreground',
        required && !value ? 'border-destructive/60' : 'border-border',
      )}
    >
      <option value="">Select table…</option>
      {tables.map((t) => (
        <option key={t.id} value={t.id}>{t.display_name || t.name}</option>
      ))}
    </select>
  )
}

function ActionConfigPanel({
  data, onChange, tables, secrets, appId, orgId, triggerType, tableFields, triggerFileFields,
}: {
  data: FlowNodeData
  onChange: (d: Partial<FlowNodeData>) => void
  tables: Array<{ id: string; name: string; display_name?: string | null }>
  secrets: WorkflowSecret[]
  appId: string
  orgId: string
  triggerType?: string
  tableFields?: string[]
  /** File-typed field names on the triggering table — used by the send_email step's attachment picker. */
  triggerFileFields?: string[]
}) {
  const cfg = (data.actionConfig ?? {}) as Record<string, string>
  const setTable = (table_id: string) => onChange({ actionConfig: { ...cfg, table_id } })
  // Saved agents for the AI Agent step's "Run a saved agent" option.
  const { data: agents = [] } = useQuery({
    queryKey: ['agents', appId],
    queryFn: () => agentsApi.list('', appId),
    enabled: !!appId && data.actionType === 'agent',
  })
  const [aiPrompt, setAiPrompt] = useState('')
  const [aiGenerating, setAiGenerating] = useState(false)
  const [aiError, setAiError] = useState<string | null>(null)
  // Drives the fullscreen Python editor modal. Lifted into the parent so the
  // expand button and the modal share a single source of truth.
  const [pythonExpanded, setPythonExpanded] = useState(false)

  return (
    <div>
      <FieldRow label="Label">
        <Input value={data.label ?? ''} onChange={(e) => onChange({ label: e.target.value })} className="h-7 text-xs" />
      </FieldRow>
      <FieldRow label="Action type">
        <select
          value={data.actionType ?? ''}
          onChange={(e) => onChange({ actionType: e.target.value as ActionType, actionConfig: {} })}
          className="w-full h-7 text-xs bg-background border border-border rounded px-2 text-foreground"
        >
          <option value="">Select…</option>
          {ACTION_TYPE_OPTIONS.map((a) => <option key={a.value} value={a.value}>{a.label}</option>)}
        </select>
      </FieldRow>

      {/* Table selector — mandatory for all record actions */}
      {data.actionType && RECORD_ACTION_TYPES.has(data.actionType) && (
        <FieldRow label="Table *">
          <TableSelect value={cfg.table_id ?? ''} onChange={setTable} tables={tables} required />
          {!cfg.table_id && <p className="text-[10px] text-destructive mt-0.5">Required</p>}
        </FieldRow>
      )}

      {data.actionType === 'create_record' && (
        <FieldRow label="Fields to set">
          <FieldMappingEditor
            value={(data.actionConfig as Record<string, unknown>)?.fields as Record<string, string> ?? {}}
            onChange={(fields) => onChange({ actionConfig: { ...cfg, fields } })}
          />
        </FieldRow>
      )}

      {(data.actionType === 'update_record' || data.actionType === 'delete_record') && (
        <FieldRow label="Record ID">
          <Input value={cfg.record_id_field ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, record_id_field: e.target.value } })} className="h-7 text-xs" placeholder="{{id}} or literal UUID" />
          <p className="text-[10px] text-muted-foreground mt-0.5">Use {'{{id}}'} to use the triggering record's ID</p>
        </FieldRow>
      )}

      {data.actionType === 'update_record' && (
        <FieldRow label="Fields to update">
          <FieldMappingEditor
            value={(data.actionConfig as Record<string, unknown>)?.fields as Record<string, string> ?? {}}
            onChange={(fields) => onChange({ actionConfig: { ...cfg, fields } })}
          />
        </FieldRow>
      )}

      {data.actionType === 'send_email' && <>
        <FieldRow label="To">
          <Input value={cfg.recipient ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, recipient: e.target.value } })} className="h-7 text-xs" placeholder="recipient@example.com or {{email}}" />
        </FieldRow>
        <FieldRow label="Subject"><Input value={cfg.subject ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, subject: e.target.value } })} className="h-7 text-xs" /></FieldRow>
        <FieldRow label="Body">
          <textarea value={cfg.body ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, body: e.target.value } })} rows={4} className="w-full text-xs bg-background border border-border rounded px-2 py-1.5 text-foreground resize-none" placeholder="Use {{field}} for dynamic values" />
        </FieldRow>
        <FieldRow label="Attachments">
          {(triggerFileFields ?? []).length === 0 ? (
            <p className="text-[11px] text-muted-foreground italic">
              No file-type fields on the triggering table.
            </p>
          ) : (
            <div className="space-y-1">
              {(() => {
                const selected: string[] = Array.isArray((cfg as unknown as { attachment_field_names?: unknown }).attachment_field_names)
                  ? ((cfg as unknown as { attachment_field_names: string[] }).attachment_field_names)
                  : []
                const toggle = (name: string) => {
                  const next = selected.includes(name)
                    ? selected.filter((n) => n !== name)
                    : [...selected, name]
                  onChange({ actionConfig: { ...cfg, attachment_field_names: next as unknown as string } })
                }
                return triggerFileFields!.map((name) => (
                  <label key={name} className="flex items-center gap-2 text-xs cursor-pointer">
                    <input
                      type="checkbox"
                      checked={selected.includes(name)}
                      onChange={() => toggle(name)}
                      className="h-3 w-3 rounded"
                    />
                    <span className="font-mono text-foreground">{name}</span>
                  </label>
                ))
              })()}
              <p className="text-[10px] text-muted-foreground mt-0.5">
                Files in the selected columns of the triggering record are attached to the email.
              </p>
            </div>
          )}
        </FieldRow>
      </>}

      {data.actionType === 'send_notification' && <>
        <FieldRow label="Title"><Input value={cfg.title ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, title: e.target.value } })} className="h-7 text-xs" placeholder="Notification title ({{field}} supported)" /></FieldRow>
        <FieldRow label="Message">
          <textarea value={cfg.message ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, message: e.target.value } })} rows={3} className="w-full text-xs bg-background border border-border rounded px-2 py-1.5 text-foreground resize-none" placeholder="Use {{field}} for dynamic values" />
        </FieldRow>
        <FieldRow label="Recipients">
          <select value={cfg.recipient_type ?? 'all_members'} onChange={(e) => onChange({ actionConfig: { ...cfg, recipient_type: e.target.value, recipient_user_id: '', recipient_field: '' } })} className="w-full h-7 text-xs bg-background border border-border rounded px-2 text-foreground">
            <option value="all_members">All app members</option>
            <option value="specific_user">Specific user</option>
            <option value="record_field">Record field (assignee)</option>
          </select>
        </FieldRow>
        {(cfg.recipient_type ?? 'all_members') === 'specific_user' && (
          <FieldRow label="User ID">
            <Input value={cfg.recipient_user_id ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, recipient_user_id: e.target.value } })} className="h-7 text-xs" placeholder="User ID" />
          </FieldRow>
        )}
        {cfg.recipient_type === 'record_field' && (
          <FieldRow label="User field">
            <Input value={cfg.recipient_field ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, recipient_field: e.target.value } })} className="h-7 text-xs" placeholder="e.g. assigned_to" />
          </FieldRow>
        )}
      </>}

      {data.actionType === 'python' && (
        <div className="space-y-2">
          {/* AI prompt bar */}
          <div className="rounded-lg border border-primary/30 bg-primary/5 p-2.5 space-y-2">
            <div className="flex items-center gap-1.5 text-[11px] font-semibold text-primary">
              <Wand2 className="h-3.5 w-3.5" />
              {(cfg.code as string | undefined)?.trim() ? 'Refine with AI' : 'Generate with AI'}
            </div>
            <div className="flex gap-1.5 min-w-0">
              <input
                type="text"
                value={aiPrompt}
                onChange={(e) => { setAiPrompt(e.target.value); setAiError(null) }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && aiPrompt.trim() && !aiGenerating) {
                    setAiGenerating(true)
                    setAiError(null)
                    aiApi.generatePythonCode(appId, aiPrompt.trim(), triggerType, tableFields, cfg.code as string | undefined)
                      .then((r) => { onChange({ actionConfig: { ...cfg, code: r.code } }); setAiPrompt('') })
                      .catch((err) => setAiError(err?.response?.data?.detail ?? err?.message ?? 'Generation failed'))
                      .finally(() => setAiGenerating(false))
                  }
                }}
                placeholder={(cfg.code as string | undefined)?.trim()
                  ? 'Describe what to change in the code below…'
                  : 'Describe what this step should do…'}
                className="flex-1 min-w-0 h-7 text-xs bg-background border border-border rounded px-2 text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary/50"
                disabled={aiGenerating}
              />
              <button
                disabled={!aiPrompt.trim() || aiGenerating}
                onClick={() => {
                  setAiGenerating(true)
                  setAiError(null)
                  aiApi.generatePythonCode(appId, aiPrompt.trim(), triggerType, tableFields, cfg.code as string | undefined)
                    .then((r) => { onChange({ actionConfig: { ...cfg, code: r.code } }); setAiPrompt('') })
                    .catch((err) => setAiError(err?.response?.data?.detail ?? err?.message ?? 'Generation failed'))
                    .finally(() => setAiGenerating(false))
                }}
                className="shrink-0 h-7 w-7 rounded bg-primary text-primary-foreground hover:bg-primary/90 disabled:opacity-40 disabled:cursor-not-allowed transition-colors flex items-center justify-center"
                title={aiGenerating ? 'Generating…' : 'Generate'}
              >
                {aiGenerating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Wand2 className="h-3.5 w-3.5" />}
              </button>
            </div>
            {aiError && <p className="text-[10px] text-destructive">{aiError}</p>}
            <p className="text-[10px] text-muted-foreground">AI uses your trigger type and table fields as context. You can edit the generated code below.</p>
          </div>

          {/* Code editor — inline textarea for quick edits, expand button for
              a full-window CodeMirror with Python syntax highlighting. */}
          <div className="mb-3">
            <div className="flex items-center justify-between mb-1">
              <label className="block text-xs text-muted-foreground">Python code</label>
              <button
                type="button"
                onClick={() => setPythonExpanded(true)}
                className="flex items-center gap-1 text-[10px] text-muted-foreground hover:text-foreground rounded px-1.5 py-0.5 hover:bg-muted/40"
                title="Open in fullscreen editor"
              >
                <Maximize2 className="h-3 w-3" /> Expand
              </button>
            </div>
            <textarea
              value={cfg.code ?? ''}
              onChange={(e) => onChange({ actionConfig: { ...cfg, code: e.target.value } })}
              rows={8}
              className="w-full text-xs bg-background border border-border rounded px-2 py-1.5 text-foreground resize-none font-mono"
              placeholder={'# record and context are available\nprint(record)'}
              spellCheck={false}
            />
          </div>
          <FullscreenCodeEditor
            open={pythonExpanded}
            title="Python code"
            value={(cfg.code as string | undefined) ?? ''}
            onChange={(v) => onChange({ actionConfig: { ...cfg, code: v } })}
            language="python"
            onClose={() => setPythonExpanded(false)}
          />
          <FieldRow label="Runtime">
            <RuntimePicker
              orgId={orgId}
              value={(cfg.runtime_id as string) || null}
              onChange={(v) => onChange({ actionConfig: { ...cfg, runtime_id: v ?? '' } })}
              label=""
              description="Auto = run inline on the backend. Pick a runtime to run this step on that worker (same libraries; query_table/get_record work via the backend API)."
            />
          </FieldRow>
        </div>
      )}

      {data.actionType === 'agent' && (
        <div className="space-y-2">
          <FieldRow label="Run">
            <select
              value={cfg.agent_id ?? ''}
              onChange={(e) => onChange({ actionConfig: { ...cfg, agent_id: e.target.value } })}
              className="w-full h-7 text-xs bg-background border border-border rounded px-2 text-foreground"
            >
              <option value="">Just an LLM (pick a model below)</option>
              {agents.length > 0 && <option disabled>──────── Saved agents ────────</option>}
              {agents.map((ag) => (
                <option key={ag.id} value={ag.id}>
                  {ag.name}{ag.is_system ? ' (system)' : ''}
                </option>
              ))}
            </select>
            <p className="text-[10px] text-muted-foreground mt-0.5">
              Pick a saved agent (from the Agents page) to run with its own system prompt + tools, or leave as “Just an LLM”.
            </p>
          </FieldRow>
          {cfg.agent_id && (
            <FieldRow label="Runtime">
              <RuntimePicker
                orgId={orgId}
                value={(cfg.runtime_id as string) || null}
                onChange={(v) => onChange({ actionConfig: { ...cfg, runtime_id: v ?? '' } })}
                label=""
                description="Auto = run the agent's tool calls in-process. Pick a runtime to run them on that worker."
              />
            </FieldRow>
          )}
          {cfg.agent_id && (
            <FieldRow label="If it runs out of room">
              <select
                value={String(cfg.continue_on_pause ?? 2)}
                onChange={(e) => onChange({ actionConfig: { ...cfg, continue_on_pause: Number(e.target.value) } })}
                className="w-full h-7 text-xs bg-background border border-border rounded px-2 text-foreground"
              >
                <option value="0">Fail the step</option>
                {[1, 2, 3, 4, 5].map((n) => (
                  <option key={n} value={n}>Continue automatically, up to {n} time{n > 1 ? 's' : ''}</option>
                ))}
              </select>
              <p className="text-[10px] text-muted-foreground mt-0.5">
                An agent stops early when its reply reaches its Max Tokens or it uses all its tool rounds. Continuing
                re-runs it with what it finished and what is left, like Continue in chat. If it still can&apos;t
                finish, the step fails and says why.
              </p>
            </FieldRow>
          )}
          <FieldRow label="Prompt *">
            <textarea
              value={cfg.prompt ?? ''}
              onChange={(e) => onChange({ actionConfig: { ...cfg, prompt: e.target.value } })}
              rows={4}
              className="w-full text-xs bg-background border border-border rounded px-2 py-1.5 text-foreground resize-none"
              placeholder={"Summarize this record: {{name}} — {{description}}\n({{field}} tokens are replaced at runtime)"}
            />
          </FieldRow>
          {/* System prompt + model only apply when NOT running a saved agent
              (the agent supplies its own). */}
          {!cfg.agent_id && (
            <>
              <FieldRow label="System prompt">
                <textarea
                  value={cfg.system_prompt ?? ''}
                  onChange={(e) => onChange({ actionConfig: { ...cfg, system_prompt: e.target.value } })}
                  rows={2}
                  className="w-full text-xs bg-background border border-border rounded px-2 py-1.5 text-foreground resize-none"
                  placeholder="You are a helpful assistant. (optional)"
                />
              </FieldRow>
              <FieldRow label="Model">
                <ModelSelect
                  appId={appId}
                  tier="fast"
                  value={cfg.model ?? ''}
                  onChange={(v) => onChange({ actionConfig: { ...cfg, model: v } })}
                  className="w-full h-7 text-xs bg-background border border-border rounded px-2 text-foreground"
                />
              </FieldRow>
            </>
          )}
          <FieldRow label="Result key">
            <Input
              value={cfg.result_key ?? ''}
              // Keep it a valid token: letters/digits/underscore only, so it
              // can be referenced as {{key}} in later steps (the {{ }} parser
              // doesn't allow spaces/punctuation).
              onChange={(e) => onChange({ actionConfig: { ...cfg, result_key: e.target.value.replace(/[^\w]/g, '_') } })}
              className="h-7 text-xs"
              placeholder="agent_response"
            />
            <p className="text-[10px] text-muted-foreground mt-0.5">
              The response is saved to the run context under this key. Reference it in any later
              step's fields as <code>{`{{${cfg.result_key || 'agent_response'}}}`}</code> (or
              <code>{` {{context.${cfg.result_key || 'agent_response'}}}`}</code>).
            </p>
          </FieldRow>
          <FieldRow label="Parse JSON">
            <label className="flex items-center gap-1.5 cursor-pointer">
              <input
                type="checkbox"
                checked={!!cfg.parse_json}
                onChange={(e) => onChange({ actionConfig: { ...cfg, parse_json: e.target.checked } })}
                className="rounded"
              />
              <span className="text-xs text-foreground">Try to parse response as JSON</span>
            </label>
          </FieldRow>
        </div>
      )}

      {data.actionType === 'webhook' && <>
        <FieldRow label="URL"><Input value={cfg.url ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, url: e.target.value } })} className="h-7 text-xs" placeholder="https://… (supports {{tokens}})" /></FieldRow>
        <FieldRow label="Method">
          <select value={cfg.method ?? 'POST'} onChange={(e) => onChange({ actionConfig: { ...cfg, method: e.target.value } })} className="w-full h-7 text-xs bg-background border border-border rounded px-2 text-foreground">
            {['GET', 'POST', 'PUT', 'PATCH', 'DELETE'].map((m) => <option key={m}>{m}</option>)}
          </select>
        </FieldRow>
        <FieldRow label="Body (JSON)">
          <textarea value={cfg.body ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, body: e.target.value } })} rows={3} className="w-full text-xs bg-background border border-border rounded px-2 py-1.5 text-foreground resize-none font-mono" placeholder={'{"key": "{{field}}"}\n(leave blank to send full record)'} />
        </FieldRow>
        <FieldRow label="Headers (JSON)">
          <textarea value={cfg.headers ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, headers: e.target.value } })} rows={2} className="w-full text-xs bg-background border border-border rounded px-2 py-1.5 text-foreground resize-none font-mono" placeholder={'{"Authorization": "Bearer token"}'} />
        </FieldRow>
      </>}

      {data.actionType === 'rest_api' && <>
        <FieldRow label="URL *">
          <Input value={cfg.url ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, url: e.target.value } })} className="h-7 text-xs" placeholder="https://api.example.com/v1/resource" />
        </FieldRow>
        <FieldRow label="Method">
          <select value={cfg.method ?? 'GET'} onChange={(e) => onChange({ actionConfig: { ...cfg, method: e.target.value } })} className="w-full h-7 text-xs bg-background border border-border rounded px-2 text-foreground">
            {['GET', 'POST', 'PUT', 'PATCH', 'DELETE'].map((m) => <option key={m}>{m}</option>)}
          </select>
        </FieldRow>
        <FieldRow label="Auth type">
          <select value={cfg.auth_type ?? 'none'} onChange={(e) => onChange({ actionConfig: { ...cfg, auth_type: e.target.value } })} className="w-full h-7 text-xs bg-background border border-border rounded px-2 text-foreground">
            <option value="none">None</option>
            <option value="bearer">Bearer token</option>
            <option value="api_key">API key header</option>
            <option value="basic">Basic auth</option>
          </select>
        </FieldRow>
        {(cfg.auth_type === 'bearer' || cfg.auth_type === 'api_key') && <>
          {cfg.auth_type === 'api_key' && (
            <FieldRow label="Header name">
              <Input value={cfg.auth_header ?? 'X-Api-Key'} onChange={(e) => onChange({ actionConfig: { ...cfg, auth_header: e.target.value } })} className="h-7 text-xs" placeholder="X-Api-Key" />
            </FieldRow>
          )}
          <FieldRow label="Token / key">
            <SecretPicker
              value={cfg.auth_value ?? ''}
              secrets={secrets}
              onChange={(v) => onChange({ actionConfig: { ...cfg, auth_value: v } })}
              placeholder="Bearer token or API key ({{secret:name}} supported)"
            />
          </FieldRow>
        </>}
        {cfg.auth_type === 'basic' && <>
          <FieldRow label="Username">
            <Input value={cfg.auth_username ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, auth_username: e.target.value } })} className="h-7 text-xs" placeholder="username" />
          </FieldRow>
          <FieldRow label="Password">
            <SecretPicker
              value={cfg.auth_value ?? ''}
              secrets={secrets}
              onChange={(v) => onChange({ actionConfig: { ...cfg, auth_value: v } })}
              placeholder="Password ({{secret:name}} supported)"
            />
          </FieldRow>
        </>}
        <FieldRow label="Query params (JSON)">
          <textarea value={cfg.query_params ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, query_params: e.target.value } })} rows={2} className="w-full text-xs bg-background border border-border rounded px-2 py-1.5 text-foreground resize-none font-mono" placeholder={'{"page": "1", "limit": "50"}'} />
        </FieldRow>
        <FieldRow label="Headers (JSON)">
          <textarea value={cfg.headers ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, headers: e.target.value } })} rows={2} className="w-full text-xs bg-background border border-border rounded px-2 py-1.5 text-foreground resize-none font-mono" placeholder={'{"Accept": "application/json"}'} />
        </FieldRow>
        {!['GET', 'DELETE'].includes((cfg.method ?? 'GET').toUpperCase()) && (
          <FieldRow label="Body (JSON)">
            <textarea value={cfg.body ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, body: e.target.value } })} rows={3} className="w-full text-xs bg-background border border-border rounded px-2 py-1.5 text-foreground resize-none font-mono" placeholder={'{"name": "{{name}}", "status": "active"}\n(leave blank to send full record)'} />
          </FieldRow>
        )}
        <FieldRow label="Response key">
          <Input value={cfg.response_key ?? 'rest_response'} onChange={(e) => onChange({ actionConfig: { ...cfg, response_key: e.target.value } })} className="h-7 text-xs" placeholder="rest_response" />
        </FieldRow>
        <FieldRow label="Extract fields (JSON)">
          <textarea value={cfg.extract ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, extract: e.target.value } })} rows={2} className="w-full text-xs bg-background border border-border rounded px-2 py-1.5 text-foreground resize-none font-mono" placeholder={'{"order_id": "data.id", "total": "data.total"}'} />
        </FieldRow>
      </>}

      {data.actionType === 'approval' && <>
        <FieldRow label="Title">
          <Input value={cfg.title ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, title: e.target.value } })} className="h-7 text-xs" placeholder="Approval Required" />
        </FieldRow>
        <FieldRow label="Message">
          <textarea value={cfg.message ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, message: e.target.value } })} rows={2} className="w-full text-xs bg-background border border-border rounded px-2 py-1.5 text-foreground resize-none" placeholder="Describe what needs approval ({{field}} supported)" />
        </FieldRow>
        <FieldRow label="Approver email">
          <Input value={cfg.approver_email ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, approver_email: e.target.value } })} className="h-7 text-xs" placeholder="approver@example.com or {{field}} — leave blank for all members" />
        </FieldRow>
      </>}

      {/* ── Tool step ── pick a tool from the app, pass input mapping ── */}
      {data.actionType === 'tool' && <ToolStepConfig data={data} onChange={onChange} appId={appId} orgId={orgId} />}

      {/* ── Generate Document ── fill an uploaded .docx template ── */}
      {data.actionType === 'generate_document' && (
        <GenerateDocumentConfig data={data} onChange={onChange} appId={appId} />
      )}
    </div>
  )
}

const RUNTIME_TEMPLATE_TOKEN = '{{record.template_ref}}'

function GenerateDocumentConfig({
  data, onChange, appId,
}: { data: FlowNodeData; onChange: (d: Partial<FlowNodeData>) => void; appId: string }) {
  const cfg = (data.actionConfig ?? {}) as Record<string, unknown>
  const templateRef = (cfg.template_ref as string) ?? ''
  const templateName = (cfg.template_name as string) ?? ''
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const qc = useQueryClient()

  // Template bank = the app's 'templates' knowledge base.
  const { data: templates = [] } = useQuery({
    queryKey: ['document-templates', appId],
    queryFn: () => documentTemplatesApi.list(appId),
  })

  const selectValue = templates.some((t) => t.ref === templateRef)
    ? templateRef
    : templateRef === RUNTIME_TEMPLATE_TOKEN
      ? '__runtime__'
      : templateRef
        ? '__custom__'
        : ''

  const handleFile = (file: File) => {
    setUploading(true)
    setUploadError(null)
    documentTemplatesApi
      .upload(appId, file)
      .then((t) => {
        qc.invalidateQueries({ queryKey: ['document-templates', appId] })
        onChange({ actionConfig: { ...cfg, template_ref: t.ref, template_name: t.title } })
      })
      .catch((err) =>
        setUploadError(err?.response?.data?.error?.message ?? err?.message ?? 'Upload failed'),
      )
      .finally(() => setUploading(false))
  }

  return (
    <div className="space-y-2">
      <FieldRow label="Template (.docx) *">
        <input
          ref={fileInputRef}
          type="file"
          accept=".docx"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0]
            if (f) handleFile(f)
            e.target.value = ''
          }}
        />
        <div className="flex gap-1.5 items-center">
          <select
            value={selectValue}
            onChange={(e) => {
              const v = e.target.value
              if (v === '__runtime__') {
                onChange({ actionConfig: { ...cfg, template_ref: RUNTIME_TEMPLATE_TOKEN, template_name: 'Run-time selection' } })
              } else if (v === '') {
                onChange({ actionConfig: { ...cfg, template_ref: '', template_name: '' } })
              } else if (v !== '__custom__') {
                const t = templates.find((x) => x.ref === v)
                onChange({ actionConfig: { ...cfg, template_ref: v, template_name: t?.title ?? '' } })
              }
            }}
            className="flex-1 h-7 text-xs bg-background border border-border rounded px-2 text-foreground min-w-0"
          >
            <option value="">— select a template —</option>
            {templates.map((t) => (
              <option key={t.id} value={t.ref}>{t.title}</option>
            ))}
            <option value="__runtime__">Set at run time (from run input)</option>
            {selectValue === '__custom__' && <option value="__custom__">Custom ref</option>}
          </select>
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
            className="shrink-0 h-7 px-2 rounded border border-border text-xs text-muted-foreground hover:text-foreground hover:bg-muted/40 flex items-center gap-1 disabled:opacity-50"
            title="Upload a new .docx template into the app's template bank"
          >
            {uploading ? <Loader2 className="h-3 w-3 animate-spin" /> : <Upload className="h-3 w-3" />}
            Upload
          </button>
        </div>
        {selectValue === '__runtime__' && (
          <p className="text-[10px] text-muted-foreground mt-0.5">
            Pages pass <code>template_ref</code> in the <code>Pike.runWorkflow</code> input.
          </p>
        )}
        {templateName && selectValue !== '__runtime__' && (
          <p className="text-[10px] text-muted-foreground mt-0.5 flex items-center gap-1">
            <FileText className="h-3 w-3" /> {templateName}
          </p>
        )}
        {uploadError && <p className="text-[10px] text-destructive mt-0.5">{uploadError}</p>}
      </FieldRow>
      <FieldRow label="Advanced: template ref">
        <Input
          value={templateRef}
          onChange={(e) => onChange({ actionConfig: { ...cfg, template_ref: e.target.value, template_name: '' } })}
          className="h-7 text-xs font-mono"
          placeholder="pikeblob:… or {{record.template}}"
        />
        <p className="text-[10px] text-muted-foreground mt-0.5">
          Uploaded templates are managed in the <em>Templates</em> knowledge base.
        </p>
      </FieldRow>
      <FieldRow label="Output filename">
        <Input
          value={(cfg.output_filename as string) ?? ''}
          onChange={(e) => onChange({ actionConfig: { ...cfg, output_filename: e.target.value } })}
          className="h-7 text-xs"
          placeholder="Quote-{{record.name}}.docx (default: workflow name + date)"
        />
      </FieldRow>
      <FieldRow label="Extra data">
        <FieldMappingEditor
          value={(cfg.data as Record<string, string>) ?? {}}
          onChange={(d) => onChange({ actionConfig: { ...cfg, data: d } })}
        />
        <p className="text-[10px] text-muted-foreground mt-0.5">
          Extra template variables; values support <code>{'{{tokens}}'}</code>. The record and all
          prior step outputs are available in the template automatically.
        </p>
      </FieldRow>
      <FieldRow label="Output key">
        <Input
          value={(cfg.output_key as string) ?? ''}
          onChange={(e) => onChange({ actionConfig: { ...cfg, output_key: e.target.value.replace(/[^\w]/g, '_') } })}
          className="h-7 text-xs"
          placeholder="document"
        />
        <p className="text-[10px] text-muted-foreground mt-0.5">
          Later steps get <code>{`{{${(cfg.output_key as string) || 'document'}.ref}}`}</code> (write it to a
          file field with Update Record) and <code>{`{{${(cfg.output_key as string) || 'document'}.filename}}`}</code>.
        </p>
      </FieldRow>
      <FieldRow label="Email attachment">
        <label className="flex items-center gap-1.5 cursor-pointer">
          <input
            type="checkbox"
            checked={!!cfg.attach_to_email}
            onChange={(e) => onChange({ actionConfig: { ...cfg, attach_to_email: e.target.checked } })}
            className="rounded"
          />
          <span className="text-xs text-foreground">Attach to a later Send Email step</span>
        </label>
      </FieldRow>
      <div className="rounded border border-border bg-muted/20 p-2 text-[10px] text-muted-foreground space-y-1">
        <p className="font-medium text-foreground">Template syntax (Jinja2 in Word)</p>
        <p><code>{'{{ record.field }}'}</code> — insert a value</p>
        <p><code>{'{%tr for item in items %}'}</code> … <code>{'{%tr endfor %}'}</code> — repeat a table row</p>
        <p><code>{'{%p for s in sections %}'}</code> … <code>{'{%p endfor %}'}</code> — repeat paragraph blocks</p>
        <p><code>{'{{p s.body | markdown }}'}</code> — AI/markdown prose as styled paragraphs (tag alone in its own paragraph, with the <code>p</code> prefix)</p>
        <p><code>{'{{ record.logo | image(width_mm=60) }}'}</code> — inline image from a file field</p>
        <p>Missing values render blank. For button-triggered runs from a custom page, portal users
        need a role with workflow <em>Run</em> permission (record-triggered workflows run without it).</p>
      </div>
    </div>
  )
}

function ToolStepConfig({
  data, onChange, appId, orgId,
}: { data: FlowNodeData; onChange: (d: Partial<FlowNodeData>) => void; appId: string; orgId: string }) {
  const cfg = (data.actionConfig ?? {}) as Record<string, unknown>
  const toolId = (cfg.tool_id as string) ?? ''
  const resultKey = (cfg.result_key as string) ?? 'tool_result'
  const runtimeId = (cfg.runtime_id as string) || null
  const inputMap = (cfg.input as Record<string, string>) ?? {}

  const { data: tools = [] } = useQuery({
    queryKey: ['tools-for-workflow', appId],
    queryFn: () => toolsApi.list('', appId),
    enabled: !!appId,
    staleTime: 60_000,
  })

  const selected = tools.find((t) => t.id === toolId)
  const inputSchema = (selected?.input_schema as { properties?: Record<string, { type?: string; description?: string }> } | null | undefined) ?? null
  const inputFields = inputSchema?.properties ? Object.entries(inputSchema.properties) : []

  return (
    <>
      <FieldRow label="Tool *">
        <select
          value={toolId}
          onChange={(e) => onChange({ actionConfig: { ...cfg, tool_id: e.target.value, input: {} } })}
          className="h-7 w-full text-xs bg-background border border-border rounded px-2 text-foreground"
        >
          <option value="">— select a tool —</option>
          {tools.map((t) => (
            <option key={t.id} value={t.id}>{t.name}</option>
          ))}
        </select>
        {selected?.description && (
          <p className="text-[10px] text-muted-foreground mt-0.5">{selected.description}</p>
        )}
      </FieldRow>
      {inputFields.length > 0 && (
        <FieldRow label="Input">
          <div className="space-y-1.5">
            {inputFields.map(([name, schema]) => (
              <div key={name}>
                <p className="text-[10px] text-muted-foreground mb-0.5">
                  <span className="font-mono">{name}</span>
                  {schema.type && <span className="ml-1">({schema.type})</span>}
                  {schema.description && <span className="ml-1">— {schema.description}</span>}
                </p>
                <Input
                  value={inputMap[name] ?? ''}
                  onChange={(e) => onChange({ actionConfig: { ...cfg, input: { ...inputMap, [name]: e.target.value } } })}
                  className="h-7 text-xs"
                  placeholder="literal value, or template like {{record.column_name}}"
                />
              </div>
            ))}
          </div>
        </FieldRow>
      )}
      <FieldRow label="Result key">
        <Input
          value={resultKey}
          onChange={(e) => onChange({ actionConfig: { ...cfg, result_key: e.target.value } })}
          className="h-7 text-xs"
          placeholder="tool_result"
        />
        <p className="text-[10px] text-muted-foreground mt-0.5">
          Tool return value will be available as <code className="font-mono">{`{{${resultKey || 'tool_result'}}}`}</code> downstream.
        </p>
      </FieldRow>
      <FieldRow label="Runtime">
        <RuntimePicker
          orgId={orgId}
          value={runtimeId}
          onChange={(v) => onChange({ actionConfig: { ...cfg, runtime_id: v ?? '' } })}
          label=""
          description="Auto = run inline on the backend. Pick a runtime to execute this tool on that worker."
        />
      </FieldRow>
    </>
  )
}

const OPS = ['eq', 'ne', 'gt', 'lt', 'gte', 'lte', 'contains', 'not_contains', 'is_empty', 'not_empty'] as const

function IfElseConfigPanel({ data, onChange, appId }: { data: FlowNodeData; onChange: (d: Partial<FlowNodeData>) => void; appId: string }) {
  const branches: Branch[] = data.branches ?? [
    { label: 'Yes', condition: { field: '', op: 'eq', value: '' } },
    { label: 'No' },
  ]
  const condition = branches[0]?.condition ?? { field: '', op: 'eq', value: '' }
  // When a rule is selected on the Yes branch, the inline field/op/value
  // inputs are hidden and the engine evaluates the rule instead.
  const ruleId = (condition as { rule_id?: string }).rule_id ?? ''

  const updateCond = (patch: Partial<NonNullable<Branch['condition']>>) => {
    const cond = { ...condition, ...patch } as Branch['condition']
    onChange({ branches: [{ ...branches[0], condition: cond }, branches[1] ?? { label: 'No' }] })
  }
  const setRuleId = (rid: string) => {
    const cond = { ...condition, rule_id: rid || undefined } as Branch['condition']
    onChange({ branches: [{ ...branches[0], condition: cond }, branches[1] ?? { label: 'No' }] })
  }

  const { data: appRules = [] } = useQuery({
    queryKey: ['rules', appId],
    queryFn: () => rulesApi.list(appId),
    enabled: !!appId,
  })

  return (
    <div>
      <FieldRow label="Label">
        <Input value={data.label ?? ''} onChange={(e) => onChange({ label: e.target.value })} className="h-7 text-xs" />
      </FieldRow>
      <p className="text-xs text-muted-foreground mb-2 font-medium">If condition (Yes branch):</p>
      <FieldRow label="Rule">
        <select
          value={ruleId}
          onChange={(e) => setRuleId(e.target.value)}
          className="w-full h-7 text-xs bg-background border border-border rounded px-2 text-foreground"
        >
          <option value="">— Use inline condition below —</option>
          {appRules.map((r) => (
            <option key={r.id} value={r.id}>{r.name}</option>
          ))}
        </select>
      </FieldRow>
      {ruleId ? (
        <p className="text-[11px] text-muted-foreground italic">
          Branch follows the Yes path when the rule PASSES (predicate returns no rows).
        </p>
      ) : (
        <>
          <FieldRow label="Field">
            <Input value={condition.field ?? ''} onChange={(e) => updateCond({ field: e.target.value })} className="h-7 text-xs" placeholder="field name or context key" />
          </FieldRow>
          <FieldRow label="Operator">
            <select value={condition.op ?? 'eq'} onChange={(e) => updateCond({ op: e.target.value as typeof OPS[number] })} className="w-full h-7 text-xs bg-background border border-border rounded px-2 text-foreground">
              {OPS.map((o) => <option key={o} value={o}>{o}</option>)}
            </select>
          </FieldRow>
          {!['is_empty', 'not_empty'].includes(condition.op ?? '') && (
            <FieldRow label="Value">
              <Input value={condition.value ?? ''} onChange={(e) => updateCond({ value: e.target.value })} className="h-7 text-xs" />
            </FieldRow>
          )}
        </>
      )}
    </div>
  )
}

function SwitchConfigPanel({ data, onChange }: { data: FlowNodeData; onChange: (d: Partial<FlowNodeData>) => void }) {
  const cfg = (data.actionConfig ?? {}) as Record<string, string>
  const branches: Branch[] = data.branches ?? []

  const addBranch = () => onChange({ branches: [...branches, { label: `Case ${branches.length + 1}` }] })
  const removeBranch = (i: number) => onChange({ branches: branches.filter((_, idx) => idx !== i) })
  const updateBranch = (i: number, patch: Partial<Branch>) =>
    onChange({ branches: branches.map((b, idx) => idx === i ? { ...b, ...patch } : b) })

  return (
    <div>
      <FieldRow label="Label">
        <Input value={data.label ?? ''} onChange={(e) => onChange({ label: e.target.value })} className="h-7 text-xs" />
      </FieldRow>
      <FieldRow label="Switch field">
        <Input value={cfg.switch_field ?? ''} onChange={(e) => onChange({ actionConfig: { ...cfg, switch_field: e.target.value } })} className="h-7 text-xs" placeholder="field name" />
      </FieldRow>
      <p className="text-xs text-muted-foreground mb-1 font-medium">Cases:</p>
      {branches.map((b, i) => (
        <div key={i} className="flex gap-1 mb-1 items-center">
          <Input value={b.label} onChange={(e) => updateBranch(i, { label: e.target.value })} className="h-6 text-xs flex-1" placeholder="Label" />
          <Input
            value={(b.condition as { value?: string } | undefined)?.value ?? ''}
            onChange={(e) => updateBranch(i, { condition: { field: cfg.switch_field ?? '', op: 'eq', value: e.target.value } })}
            className="h-6 text-xs flex-1"
            placeholder="value"
          />
          <button onClick={() => removeBranch(i)} className="text-muted-foreground hover:text-destructive shrink-0"><Trash2 className="h-3.5 w-3.5" /></button>
        </div>
      ))}
      <button onClick={addBranch} className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground mt-1">
        <Plus className="h-3 w-3" /> Add case
      </button>
    </div>
  )
}

function LoopConfigPanel({ data, onChange }: { data: FlowNodeData; onChange: (d: Partial<FlowNodeData>) => void }) {
  const lc: LoopConfig = data.loopConfig ?? { items_field: '', item_var: 'item' }
  const set = (patch: Partial<LoopConfig>) => onChange({ loopConfig: { ...lc, ...patch } })
  return (
    <div>
      <FieldRow label="Label">
        <Input value={data.label ?? ''} onChange={(e) => onChange({ label: e.target.value })} className="h-7 text-xs" />
      </FieldRow>
      <FieldRow label="Items field (list in record/context)">
        <Input value={lc.items_field} onChange={(e) => set({ items_field: e.target.value })} className="h-7 text-xs" placeholder="e.g. attachments" />
      </FieldRow>
      <FieldRow label="Loop variable name">
        <Input value={lc.item_var} onChange={(e) => set({ item_var: e.target.value })} className="h-7 text-xs" placeholder="item" />
      </FieldRow>
    </div>
  )
}

function ParallelConfigPanel({ data, onChange }: { data: FlowNodeData; onChange: (d: Partial<FlowNodeData>) => void }) {
  const branches: Branch[] = data.branches ?? [{ label: 'Branch 1' }, { label: 'Branch 2' }]
  const addBranch = () => onChange({ branches: [...branches, { label: `Branch ${branches.length + 1}` }] })
  const removeBranch = (i: number) => onChange({ branches: branches.filter((_, idx) => idx !== i) })
  const updateLabel = (i: number, label: string) =>
    onChange({ branches: branches.map((b, idx) => idx === i ? { ...b, label } : b) })

  return (
    <div>
      <FieldRow label="Label">
        <Input value={data.label ?? ''} onChange={(e) => onChange({ label: e.target.value })} className="h-7 text-xs" />
      </FieldRow>
      <p className="text-xs text-muted-foreground mb-2 font-medium">Branches (run concurrently):</p>
      {branches.map((b, i) => (
        <div key={i} className="flex items-center gap-1.5 mb-1.5">
          <Input
            value={b.label}
            onChange={(e) => updateLabel(i, e.target.value)}
            className="h-7 text-xs flex-1"
            placeholder={`Branch ${i + 1}`}
          />
          {branches.length > 2 && (
            <button onClick={() => removeBranch(i)} className="text-muted-foreground hover:text-destructive shrink-0 text-base leading-none px-0.5">×</button>
          )}
        </div>
      ))}
      <button onClick={addBranch} className="text-[11px] text-muted-foreground hover:text-foreground mt-1">+ Add branch</button>
      <p className="text-[10px] text-muted-foreground mt-2">Connect each branch handle to its first step. Use the "After all" handle for steps that run once all branches finish.</p>
    </div>
  )
}

// ── Main canvas (inside ReactFlowProvider) ────────────────────────────────────
function WorkflowCanvas({ workflowId, appId, orgId }: { workflowId: string; appId: string; orgId: string }) {
  // React Flow's own parts (controls, minimap) follow the app theme.
  const { resolvedTheme: flowTheme } = useTheme()
  const flowColorMode = isLightTheme(flowTheme) ? 'light' : 'dark'
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { screenToFlowPosition } = useReactFlow()

  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([])
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([])
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null)
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null)
  const [workflowName, setWorkflowName] = useState('')
  const [dirty, setDirty] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [showRuns, setShowRuns] = useState(false)
  const [showSecrets, setShowSecrets] = useState(false)
  const [expandedRunId, setExpandedRunId] = useState<string | null>(null)

  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId, appId),
  })

  const { data: secrets = [] } = useQuery({
    queryKey: ['workflow-secrets', appId],
    queryFn: () => workflowSecretsApi.list(appId),
  })

  const { data: triggers = [] } = useQuery({
    queryKey: ['workflow-triggers', workflowId],
    queryFn: () => workflowsApi.listTriggers(workflowId),
    enabled: !!workflowId,
  })

  const { data: runs = [], isLoading: runsLoading } = useQuery({
    queryKey: ['workflow-runs', workflowId],
    queryFn: () => workflowsApi.listRuns(orgId, appId, workflowId),
    enabled: showRuns,
    refetchInterval: showRuns ? 5000 : false,
  })

  const { data: expandedSteps = [], isLoading: stepsLoading } = useQuery({
    queryKey: ['workflow-run-steps', expandedRunId],
    queryFn: () => workflowsApi.getRunStepResults(expandedRunId!),
    enabled: !!expandedRunId,
  })

  // Test-run input. The /run endpoint accepts a `record` dict that the
  // workflow's templates resolve against — without it, every {{trigger.*}}
  // stays literal because there's nothing to look up. We open a modal on
  // Test click so the user can hand-edit a sample record before firing.
  const [showTestModal, setShowTestModal] = useState(false)
  const [testRecordJSON, setTestRecordJSON] = useState('{}')
  const [testRecordError, setTestRecordError] = useState<string | null>(null)

  // Single-step debug state. Opens from the node config panel; lets the user
  // iterate on a node's config and re-run it without firing the whole pipeline.
  const [debugStepOpen, setDebugStepOpen] = useState(false)

  // Per-node debug cache — kept in a ref so updates from any node's panel
  // don't cascade re-renders across the whole canvas. Survives panel close +
  // node switches within the same page session; clears on page navigation.
  //
  // Two roles:
  //  1. Persist each node's record/context/output, so re-opening the panel
  //     for the same node restores what you typed and what came back.
  //  2. On a successful run, write the action's output into every immediate
  //     downstream node's cached context, so the next node in the chain
  //     opens already populated with the value it would see in production.
  type DebugState = {
    recordJSON: string
    contextJSON: string
    result: Awaited<ReturnType<typeof workflowsApi.testStep>> | null
  }
  const debugCacheRef = useRef<Map<string, DebugState>>(new Map())

  // Getter callable wraps the ref read so consumers don't trip the
  // `react-hooks/refs` rule by touching `.current` during render directly.
  const getCachedDebugState = useCallback(
    (stepId: string): DebugState | undefined => debugCacheRef.current.get(stepId),
    [],
  )

  const persistDebugState = useCallback((stepId: string, state: DebugState) => {
    debugCacheRef.current.set(stepId, state)
  }, [])

  // After a successful debug run on `stepId`, write its output as context into
  // every immediate downstream node so the next node the user opens already
  // has the previous step's output sitting in its context editor.
  const propagateRunOutput = useCallback((stepId: string, output: Record<string, unknown>) => {
    if (!output || Object.keys(output).length === 0) return
    const downstreamIds = edges.filter((e) => e.source === stepId).map((e) => e.target)
    for (const targetId of downstreamIds) {
      const existing = debugCacheRef.current.get(targetId)
      let existingCtx: Record<string, unknown> = {}
      try {
        existingCtx = existing?.contextJSON ? JSON.parse(existing.contextJSON) : {}
        if (!existingCtx || typeof existingCtx !== 'object' || Array.isArray(existingCtx)) existingCtx = {}
      } catch {
        existingCtx = {}
      }
      const mergedCtx = { ...existingCtx, ...output }
      debugCacheRef.current.set(targetId, {
        recordJSON: existing?.recordJSON ?? '{}',
        contextJSON: JSON.stringify(mergedCtx, null, 2),
        result: existing?.result ?? null,
      })
    }
  }, [edges])

  const testMutation = useMutation({
    mutationFn: (record: Record<string, unknown>) =>
      workflowsApi.run(orgId, appId, workflowId, record),
    onSuccess: () => {
      setShowTestModal(false)
      setShowRuns(true)
      qc.invalidateQueries({ queryKey: ['workflow-runs', workflowId] })
      qc.invalidateQueries({ queryKey: ['app-workflow-runs', orgId, appId] })
    },
  })

  const { data: workflow, isLoading } = useQuery({
    queryKey: ['workflow', workflowId],
    queryFn: () => workflowsApi.get(orgId, appId, workflowId),
  })

  // A background refetch (window focus, an invalidation elsewhere) must not
  // reset a canvas holding unsaved edits — that silently discarded them. After
  // a Save `dirty` is false again, so the fresh drawing still loads.
  const dirtyRef = useRef(dirty)
  useEffect(() => { dirtyRef.current = dirty }, [dirty])

  useEffect(() => {
    if (!workflow) return
    if (dirtyRef.current) return
    setWorkflowName(workflow.name)

    const fg = workflow.flow_graph
    if (fg?.nodes?.length) {
      const canvasNodes = (fg.nodes as Node[]).filter((n) => n.id !== '__start__')
      const canvasEdges = ((fg.edges ?? []) as Edge[]).filter((e) => e.source !== '__start__')
      setNodes(canvasNodes)
      setEdges(canvasEdges)
    } else {
      setNodes([])
      setEdges([])
    }
  }, [workflow])

  const saveMutation = useMutation({
    mutationFn: async () => {
      const flowGraph: FlowGraph = {
        nodes: nodes.map((n) => ({
          id: n.id,
          type: n.type ?? 'actionNode',
          position: n.position,
          data: n.data as FlowNodeData,
        })),
        edges: edges.map((e) => ({
          id: e.id,
          source: e.source,
          target: e.target,
          sourceHandle: e.sourceHandle ?? null,
          targetHandle: e.targetHandle ?? null,
        })),
      }

      const edgesBySource: Record<string, Edge[]> = {}
      for (const e of edges) {
        if (!edgesBySource[e.source]) edgesBySource[e.source] = []
        edgesBySource[e.source].push(e)
      }

      // Exclude the fixed Start node from workflow step payloads
      const canvasNodes = nodes.filter((n) => n.id !== '__start__')

      const nodePayloads = canvasNodes.map((n) => {
        const d = n.data as FlowNodeData
        const srcEdges = edgesBySource[n.id] ?? []

        if (d.nodeType === 'if_else' || d.nodeType === 'switch') {
          const defaultEdge = srcEdges.find((e) => e.sourceHandle === 'default' || !e.sourceHandle?.startsWith('branch-'))
          const updatedBranches = (d.branches ?? []).map((b, i) => {
            const bEdge = srcEdges.find((e) => e.sourceHandle === `branch-${i}`)
            return { ...b, next_step_id: bEdge?.target ?? b.next_step_id ?? null }
          })
          return {
            id: n.id, node_type: d.nodeType, label: d.label ?? null,
            action_type: null, action_config: d.actionConfig ?? {},
            next_step_id: defaultEdge?.target ?? null,
            branches: updatedBranches, loop_config: null,
            position_x: n.position.x, position_y: n.position.y,
          }
        }

        if (d.nodeType === 'loop') {
          const bodyEdge = srcEdges.find((e) => e.sourceHandle === 'body')
          const exitEdge = srcEdges.find((e) => e.sourceHandle === 'exit')
          const loopCfg = d.loopConfig ? { ...d.loopConfig, body_step_id: bodyEdge?.target ?? null } : null
          return {
            id: n.id, node_type: 'loop', label: d.label ?? null,
            action_type: null, action_config: {},
            next_step_id: exitEdge?.target ?? null,
            branches: null, loop_config: loopCfg,
            position_x: n.position.x, position_y: n.position.y,
          }
        }

        if (d.nodeType === 'parallel') {
          const afterEdge = srcEdges.find((e) => e.sourceHandle === 'after')
          const updatedBranches = (d.branches ?? [{ label: 'Branch 1' }, { label: 'Branch 2' }]).map((b, i) => {
            const bEdge = srcEdges.find((e) => e.sourceHandle === `branch-${i}`)
            return { ...b, next_step_id: bEdge?.target ?? b.next_step_id ?? null }
          })
          return {
            id: n.id, node_type: 'parallel', label: d.label ?? null,
            action_type: null, action_config: {},
            next_step_id: afterEdge?.target ?? null,
            branches: updatedBranches, loop_config: null,
            position_x: n.position.x, position_y: n.position.y,
          }
        }

        return {
          id: n.id, node_type: d.nodeType, label: d.label ?? null,
          action_type: d.actionType ?? null, action_config: d.actionConfig ?? {},
          next_step_id: srcEdges[0]?.target ?? null,
          branches: null, loop_config: null,
          position_x: n.position.x, position_y: n.position.y,
        }
      })

      return workflowsApi.saveGraph(workflowId, nodePayloads, flowGraph)
    },
    onSuccess: (updated) => {
      qc.setQueryData(['workflow', workflowId], updated)
      setDirty(false)
    },
  })

  const toggleMutation = useMutation({
    mutationFn: () => workflowsApi.toggle(orgId, appId, workflowId),
    onSuccess: (updated) => qc.setQueryData(['workflow', workflowId], updated),
  })

  const deleteMutation = useMutation({
    mutationFn: () => workflowsApi.delete(orgId, appId, workflowId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['workflows', orgId, appId] })
      navigate(`/orgs/${orgId}/apps/${appId}/workflows`)
    },
  })

  const onConnect = useCallback(
    (connection: Connection) => {
      // Enforce one edge per source handle — prevents silent edge loss on save
      const duplicate = edges.some(
        (e) => e.source === connection.source && (e.sourceHandle ?? null) === (connection.sourceHandle ?? null),
      )
      if (duplicate) return
      setEdges((eds) => addEdge({ ...connection, markerEnd: { type: MarkerType.ArrowClosed } }, eds))
      setDirty(true)
    },
    [edges, setEdges],
  )

  const onDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault()
    e.dataTransfer.dropEffect = 'move'
  }, [])

  const onDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault()
      const payload = e.dataTransfer.getData('application/pike-node')
      if (!payload) return
      const item: PaletteItem = JSON.parse(payload)
      const pos = screenToFlowPosition({ x: e.clientX, y: e.clientY })
      const id = `node-${Date.now()}`
      const newNode: Node = {
        id,
        type: RFTYPE[item.nodeType],
        position: pos,
        data: {
          nodeType: item.nodeType,
          label: item.label,
          actionType: item.actionType ?? null,
          actionConfig: {},
          branches: item.nodeType === 'if_else'
            ? [{ label: 'Yes', condition: { field: '', op: 'eq', value: '' } }, { label: 'No' }]
            : item.nodeType === 'switch' ? []
            : item.nodeType === 'parallel' ? [{ label: 'Branch 1' }, { label: 'Branch 2' }]
            : undefined,
          loopConfig: item.nodeType === 'loop' ? { items_field: '', item_var: 'item' } : undefined,
        } as FlowNodeData,
      }
      setNodes((nds) => [...nds, newNode])
      setDirty(true)
    },
    [screenToFlowPosition, setNodes],
  )

  const selectedNode = nodes.find((n) => n.id === selectedNodeId)
  const selectedData = selectedNode?.data as FlowNodeData | undefined

  const updateNodeData = useCallback(
    (patch: Partial<FlowNodeData>) => {
      if (!selectedNodeId) return
      setNodes((nds) => nds.map((n) => n.id === selectedNodeId ? { ...n, data: { ...n.data, ...patch } } : n))
      setDirty(true)
    },
    [selectedNodeId, setNodes],
  )

  const deleteSelectedNode = useCallback(() => {
    if (!selectedNodeId) return
    setNodes((nds) => nds.filter((n) => n.id !== selectedNodeId))
    setEdges((eds) => eds.filter((e) => e.source !== selectedNodeId && e.target !== selectedNodeId))
    setSelectedNodeId(null)
    setDirty(true)
  }, [selectedNodeId, setNodes, setEdges])

  const deleteSelectedEdge = useCallback(() => {
    if (!selectedEdgeId) return
    setEdges((eds) => eds.filter((e) => e.id !== selectedEdgeId))
    setSelectedEdgeId(null)
    setDirty(true)
  }, [selectedEdgeId, setEdges])

  // Window-level Delete handler — works regardless of which element has focus.
  // Guards against firing while the user is typing in any editable surface
  // (inputs, textareas, selects, or contenteditable elements like the
  // CodeMirror python/json editors) and while any modal is open — otherwise
  // hitting Delete inside the Debug modal's code editor would silently nuke
  // the selected node behind the modal.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Delete' && e.key !== 'Backspace') return
      const target = e.target as HTMLElement | null
      const tag = target?.tagName?.toUpperCase()
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
      if (target?.isContentEditable) return
      // Skip if focus is anywhere inside an open Radix Dialog (Debug modal,
      // Fullscreen editor, confirm dialogs, etc.).
      if (target?.closest('[role="dialog"]')) return
      // Also skip if any dialog is currently open even when focus is elsewhere
      // (e.g. user clicked on the overlay backdrop before pressing Delete).
      if (document.querySelector('[role="dialog"][data-state="open"]')) return
      if (selectedNodeId) deleteSelectedNode()
      else if (selectedEdgeId) deleteSelectedEdge()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [selectedNodeId, selectedEdgeId, deleteSelectedNode, deleteSelectedEdge])

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-screen bg-background">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    )
  }

  const nonStartNodes = nodes

  // Highlight the selected edge so users can see it's selected before deleting
  const styledEdges = edges.map((e) =>
    e.id === selectedEdgeId
      ? { ...e, style: { stroke: 'hsl(var(--destructive))', strokeWidth: 2.5 }, animated: true }
      : e,
  )

  return (
    <div className="-m-6 flex flex-col bg-surface text-foreground" style={{ height: 'calc(100vh - 48px)' }}>
      {/* Toolbar */}
      <div className="h-12 flex items-center gap-3 px-4 border-b border-border shrink-0" style={{ background: 'hsl(var(--card))' }}>
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/workflows`)}
          className="p-1.5 rounded hover:bg-white/5 text-muted-foreground hover:text-foreground transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <input
          value={workflowName}
          onChange={(e) => { setWorkflowName(e.target.value); setDirty(true) }}
          onBlur={() => {
            if (workflow && workflowName !== workflow.name)
              workflowsApi.update(orgId, appId, workflowId, { name: workflowName })
          }}
          className="bg-transparent text-sm font-semibold text-foreground border-none outline-none w-52"
        />
        {dirty && <Badge variant="secondary" className="text-[10px] px-1.5 py-0">Unsaved</Badge>}
        <div className="ml-auto flex items-center gap-2">
          <Button
            variant="outline" size="sm" className="h-7 text-xs"
            onClick={() => {
              // Seed the textarea with the trigger table's field names so
              // the user has a starting point that matches their workflow.
              const triggerTable = tables.find((t) => t.id === triggers[0]?.table_id)
              const fieldNames = triggerTable?.fields?.filter((f) => !f.is_system).map((f) => f.name) ?? []
              if (fieldNames.length > 0) {
                const skeleton = Object.fromEntries(fieldNames.map((n) => [n, '']))
                setTestRecordJSON(JSON.stringify(skeleton, null, 2))
              } else {
                setTestRecordJSON('{}')
              }
              setTestRecordError(null)
              setShowTestModal(true)
            }}
            disabled={testMutation.isPending}
          >
            {testMutation.isPending
              ? <Loader2 className="h-3 w-3 mr-1 animate-spin" />
              : <Play className="h-3 w-3 mr-1" />}
            {testMutation.isPending ? 'Running…' : 'Test'}
          </Button>
          <Button
            variant={showSecrets ? 'secondary' : 'outline'} size="sm" className="h-7 text-xs"
            onClick={() => { setShowSecrets((v) => !v); if (showRuns) setShowRuns(false) }}
            title="Manage workflow secrets"
          >
            🔑 Secrets
          </Button>
          <Button
            variant={showRuns ? 'secondary' : 'outline'} size="sm" className="h-7 text-xs"
            onClick={() => { setShowRuns((v) => !v); setExpandedRunId(null); if (showSecrets) setShowSecrets(false) }}
          >
            <History className="h-3 w-3 mr-1" /> Runs
          </Button>
          <Button
            variant="outline" size="sm" className="h-7 text-xs"
            onClick={async () => {
              try {
                const payload = await workflowsApi.exportWorkflow(workflowId)
                const json = JSON.stringify(payload, null, 2)
                const blob = new Blob([json], { type: 'application/json' })
                const url = URL.createObjectURL(blob)
                const safeName = (workflowName || 'workflow').replace(/[^a-z0-9_-]+/gi, '_').replace(/^_+|_+$/g, '') || 'workflow'
                const a = document.createElement('a')
                a.href = url
                a.download = `${safeName}.workflow.json`
                document.body.appendChild(a)
                a.click()
                document.body.removeChild(a)
                URL.revokeObjectURL(url)
              } catch (err) {
                alert('Export failed: ' + ((err as Error)?.message ?? 'unknown error'))
              }
            }}
            title="Download workflow as JSON"
          >
            <Download className="h-3 w-3 mr-1" /> Download
          </Button>
          <Button size="sm" className="h-7 text-xs" onClick={() => saveMutation.mutate()} disabled={saveMutation.isPending}>
            {saveMutation.isPending ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : <Save className="h-3 w-3 mr-1" />}
            Save
          </Button>
          <button
            onClick={() => toggleMutation.mutate()}
            className={cn(
              'h-7 px-3 rounded text-xs font-medium border transition-colors',
              workflow?.is_active
                ? 'border-emerald-500/50 text-emerald-400 bg-emerald-500/10 hover:bg-emerald-500/20'
                : 'border-border text-muted-foreground hover:text-foreground hover:bg-white/5',
            )}
          >
            {workflow?.is_active ? 'Active' : 'Inactive'}
          </button>
          <button
            onClick={() => setConfirmDelete(true)}
            className="h-7 px-2 rounded text-xs border border-border text-muted-foreground hover:text-destructive hover:border-destructive/50 hover:bg-destructive/10 transition-colors"
            title="Delete workflow"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      <div className="flex flex-1 overflow-hidden">
        {/* Node palette sidebar */}
        <div className="w-44 shrink-0 border-r border-border overflow-y-auto flex flex-col" style={{ background: 'hsl(var(--card))' }}>
          <div className="px-3 py-2.5 border-b border-border shrink-0">
            <p className="text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">Nodes</p>
          </div>
          <div className="p-2 flex-1">
            {PALETTE.map((section) => (
              <div key={section.section} className="mb-3">
                <p className="text-[10px] font-semibold text-muted-foreground uppercase tracking-wider mb-1 px-1">{section.section}</p>
                {section.items.map((item) => {
                  const { icon: iconColor } = NODE_COLORS[item.nodeType]
                  return (
                    <div
                      key={`${item.nodeType}-${item.actionType ?? ''}`}
                      draggable
                      onDragStart={(e) => {
                        e.dataTransfer.setData('application/pike-node', JSON.stringify(item))
                        e.dataTransfer.effectAllowed = 'move'
                      }}
                      className="flex items-center gap-2 px-2 py-1.5 rounded-lg mb-0.5 cursor-grab active:cursor-grabbing border border-transparent hover:border-border hover:bg-white/5 transition-all"
                    >
                      <span className={cn('shrink-0', iconColor)}>{item.icon}</span>
                      <div>
                        <p className="text-xs font-medium text-foreground leading-tight">{item.label}</p>
                        <p className="text-[10px] text-muted-foreground leading-tight">{item.description}</p>
                      </div>
                    </div>
                  )
                })}
              </div>
            ))}
          </div>
        </div>

        {/* React Flow canvas */}
        <div className="flex-1 relative" style={{ background: 'hsl(var(--surface))' }}>
          <ReactFlow
            colorMode={flowColorMode}
            nodes={nodes}
            edges={styledEdges}
            onNodesChange={(changes) => { onNodesChange(changes); if (changes.some((c) => c.type !== 'select' && c.type !== 'dimensions')) setDirty(true) }}
            onEdgesChange={(changes) => { onEdgesChange(changes); if (changes.some((c) => c.type !== 'select')) setDirty(true) }}
            onConnect={onConnect}
            onDrop={onDrop}
            onDragOver={onDragOver}
            nodeTypes={nodeTypes}
            onNodeClick={(_, node) => { setSelectedNodeId(node.id); setSelectedEdgeId(null) }}
            onEdgeClick={(_, edge) => { setSelectedEdgeId(edge.id); setSelectedNodeId(null) }}
            onPaneClick={() => { setSelectedNodeId(null); setSelectedEdgeId(null) }}
            defaultEdgeOptions={{
              type: 'default',
              animated: true,
              markerEnd: { type: MarkerType.ArrowClosed },
              style: { stroke: 'hsl(var(--accent))', strokeWidth: 2 },
            }}
            fitView
            proOptions={{ hideAttribution: true }}
          >
            <Background variant={BackgroundVariant.Dots} gap={24} size={1} color="hsl(var(--border))" />
            <Controls />
            <MiniMap />
            {nonStartNodes.length === 0 && (
              <Panel position="top-center" className="mt-20">
                <div className="flex flex-col items-center gap-2 text-muted-foreground pointer-events-none">
                  <AlertCircle className="h-8 w-8" />
                  <p className="text-sm">Drag nodes from the left panel to build your workflow</p>
                </div>
              </Panel>
            )}
          </ReactFlow>
        </div>

        {/* Config panel */}
        {selectedData && !showRuns && (
          <div className="w-72 shrink-0 border-l border-border overflow-y-auto flex flex-col" style={{ background: 'hsl(var(--card))' }}>
            <div className="flex items-center justify-between px-3 py-2.5 border-b border-border shrink-0">
              <span className="text-xs font-semibold text-foreground">Node config</span>
              <div className="flex items-center gap-1">
                {['action', 'if_else', 'switch', 'loop', 'parallel'].includes(selectedData.nodeType) && (
                  <button
                    onClick={() => setDebugStepOpen((v) => !v)}
                    className={cn(
                      'flex items-center gap-1 p-1 px-1.5 rounded transition-colors text-[11px]',
                      debugStepOpen
                        ? 'bg-accent/15 text-accent'
                        : 'text-muted-foreground hover:bg-accent/15 hover:text-accent',
                    )}
                    title={
                      selectedData.nodeType === 'action'
                        ? 'Run this step in isolation'
                        : 'Evaluate this node — see which branch / items it would pick'
                    }
                  >
                    <Bug className="h-3.5 w-3.5" /> Debug
                  </button>
                )}
                <button onClick={deleteSelectedNode} className="p-1 rounded hover:bg-destructive/20 text-muted-foreground hover:text-destructive transition-colors">
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
            <div className="p-3">
              {selectedData.nodeType === 'action'  && <ActionConfigPanel
                data={selectedData}
                onChange={updateNodeData}
                tables={tables}
                secrets={secrets}
                appId={appId}
                orgId={orgId}
                triggerType={triggers[0]?.trigger_type ?? 'manual'}
                tableFields={tables.find((t) => t.id === triggers[0]?.table_id)?.fields?.map((f) => f.name) ?? []}
                triggerFileFields={
                  tables.find((t) => t.id === triggers[0]?.table_id)
                    ?.fields?.filter((f) => f.field_type === 'file')
                    ?.map((f) => f.name)
                  ?? []
                }
              />}
              {selectedData.nodeType === 'if_else'  && <IfElseConfigPanel   data={selectedData} onChange={updateNodeData} appId={appId} />}
              {selectedData.nodeType === 'switch'   && <SwitchConfigPanel   data={selectedData} onChange={updateNodeData} />}
              {selectedData.nodeType === 'loop'     && <LoopConfigPanel     data={selectedData} onChange={updateNodeData} />}
              {selectedData.nodeType === 'parallel' && <ParallelConfigPanel data={selectedData} onChange={updateNodeData} />}
              {selectedData.nodeType === 'end'      && <p className="text-xs text-muted-foreground">End node — no configuration needed.</p>}
            </div>

            {/* Fullscreen debug modal — rendered conditionally so internal
                state resets cleanly when the user picks a different node.
                Cache (per-node record/context/output) is preserved in the
                parent's ref so the new mount can hydrate from it. Renders
                via Radix Portal, so its position in this tree is just a
                mount point. */}
            {debugStepOpen && ['action', 'if_else', 'switch', 'loop', 'parallel'].includes(selectedData.nodeType) && (
              <DebugStepPanel
                key={selectedNodeId ?? 'debug'}
                workflowId={workflowId}
                stepId={selectedNodeId}
                nodeLabel={selectedData.label ?? ''}
                nodeType={selectedData.nodeType}
                actionType={selectedData.actionType ?? ''}
                actionConfig={(selectedData.actionConfig as Record<string, unknown>) ?? {}}
                branches={(selectedData.branches as unknown[] | undefined) ?? []}
                loopConfig={(selectedData.loopConfig as Record<string, unknown> | undefined) ?? {}}
                getInitialCache={getCachedDebugState}
                onPersist={(state) => { if (selectedNodeId) persistDebugState(selectedNodeId, state) }}
                onRunSuccess={(output) => { if (selectedNodeId) propagateRunOutput(selectedNodeId, output) }}
                onActionConfigChange={(cfg) => updateNodeData({ actionConfig: cfg })}
                appId={appId}
                triggerType={triggers[0]?.trigger_type ?? 'manual'}
                tableFields={tables.find((t) => t.id === triggers[0]?.table_id)?.fields?.map((f) => f.name) ?? []}
                onSave={() => saveMutation.mutate()}
                isSaving={saveMutation.isPending}
                onClose={() => setDebugStepOpen(false)}
              />
            )}
          </div>
        )}

        {/* Secrets panel */}
        {showSecrets && (
          <SecretsManagerPanel appId={appId} onClose={() => setShowSecrets(false)} />
        )}

        {/* Runs panel */}
        {showRuns && (
          <div className="w-80 shrink-0 border-l border-border flex flex-col" style={{ background: 'hsl(var(--card))' }}>
            <div className="flex items-center justify-between px-3 py-2.5 border-b border-border shrink-0">
              <span className="text-xs font-semibold text-foreground flex items-center gap-1.5">
                <History className="h-3.5 w-3.5" /> Run History
              </span>
              <button onClick={() => setShowRuns(false)} className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-white/5 transition-colors">
                <XCircle className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="overflow-y-auto flex-1">
              {runsLoading ? (
                <div className="flex items-center justify-center py-8">
                  <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
                </div>
              ) : runs.length === 0 ? (
                <p className="text-xs text-muted-foreground text-center py-8">No runs yet</p>
              ) : (
                <div className="divide-y divide-border">
                  {runs.map((run) => (
                    <div key={run.id}>
                      <button
                        className="w-full px-3 py-2.5 text-left hover:bg-white/5 transition-colors flex items-center gap-2"
                        onClick={() => setExpandedRunId(expandedRunId === run.id ? null : run.id)}
                      >
                        {run.status === 'success' ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
                        ) : run.status === 'failed' ? (
                          <XCircle className="h-3.5 w-3.5 text-destructive shrink-0" />
                        ) : run.status === 'pending_approval' ? (
                          <Clock className="h-3.5 w-3.5 text-amber-400 shrink-0" />
                        ) : (
                          <Clock className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                        )}
                        <div className="flex-1 min-w-0">
                          <p className="text-xs text-foreground truncate">
                            {new Date(run.triggered_at).toLocaleString(undefined, {
                              month: 'short', day: 'numeric',
                              hour: '2-digit', minute: '2-digit', second: '2-digit',
                            })}
                          </p>
                          <p className="text-[10px] text-muted-foreground">
                            {run.steps_succeeded}/{run.steps_total} steps
                            {run.duration_ms != null && ` · ${run.duration_ms < 1000 ? `${run.duration_ms}ms` : `${(run.duration_ms / 1000).toFixed(1)}s`}`}
                            {run.status === 'pending_approval' && ' · awaiting approval'}
                          </p>
                        </div>
                        {expandedRunId === run.id
                          ? <ChevronDownIcon className="h-3 w-3 text-muted-foreground shrink-0" />
                          : <ChevronRight className="h-3 w-3 text-muted-foreground shrink-0" />
                        }
                      </button>

                      {expandedRunId === run.id && (
                        <div className="px-3 pb-3 space-y-1.5 bg-black/10">
                          {run.error && (
                            <div className="rounded-md bg-destructive/10 border border-destructive/20 px-2.5 py-1.5 text-[10px] text-destructive mb-2">
                              {run.error}
                            </div>
                          )}
                          {stepsLoading ? (
                            <p className="text-[10px] text-muted-foreground py-1 animate-pulse">Loading steps…</p>
                          ) : run.steps_total === 0 ? (
                            <p className="text-[10px] text-muted-foreground py-1">No action steps — add steps to this workflow to see traces.</p>
                          ) : expandedSteps.length === 0 ? (
                            <p className="text-[10px] text-muted-foreground py-1">No step details recorded.</p>
                          ) : (
                            expandedSteps.map((step, idx) => (
                              <div key={step.id} className="rounded-md border border-border bg-background/40 p-2 text-[10px]">
                                <div className="flex items-center gap-1.5 mb-1">
                                  {step.status === 'success' ? (
                                    <CheckCircle2 className="h-3 w-3 text-emerald-400 shrink-0" />
                                  ) : step.status === 'failed' ? (
                                    <XCircle className="h-3 w-3 text-destructive shrink-0" />
                                  ) : (
                                    <Clock className="h-3 w-3 text-muted-foreground shrink-0" />
                                  )}
                                  <span className="font-medium text-foreground">{step.step_label || step.action_type || `Step ${idx + 1}`}</span>
                                  <span className="ml-auto text-muted-foreground flex items-center gap-1.5">
                                    {step.started_at && new Date(step.started_at).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
                                    {step.duration_ms != null && <span>· {step.duration_ms}ms</span>}
                                  </span>
                                </div>
                                {step.error && (
                                  <p className="text-destructive bg-destructive/10 rounded px-1.5 py-1 mb-1">{step.error}</p>
                                )}
                                {step.logs && (
                                  <pre className="text-muted-foreground bg-black/20 rounded px-1.5 py-1 overflow-x-auto whitespace-pre-wrap break-all mb-1">{step.logs}</pre>
                                )}
                                {step.output && Object.keys(step.output).length > 0 && (
                                  <pre className="text-muted-foreground bg-black/20 rounded px-1.5 py-1 overflow-x-auto whitespace-pre-wrap break-all">
                                    {JSON.stringify(step.output, null, 2)}
                                  </pre>
                                )}
                              </div>
                            ))
                          )}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      <Modal open={confirmDelete} onClose={() => setConfirmDelete(false)} title="Delete Workflow" size="sm">
        <div className="space-y-4">
          <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
            <AlertTriangle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
            <p className="text-sm text-destructive">
              This will permanently delete <strong>{workflowName}</strong> and all its run history. This <strong>cannot be undone</strong>.
            </p>
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setConfirmDelete(false)}>Cancel</Button>
            <Button variant="destructive" onClick={() => deleteMutation.mutate()} isLoading={deleteMutation.isPending}>
              Delete Workflow
            </Button>
          </div>
        </div>
      </Modal>

      {/* Test input — captures the trigger record so {{trigger.*}} tokens resolve.
          Without a record dict here, every template token stays literal in the
          inserted row (e.g. "{{trigger.pole_id}}" appears verbatim instead of
          the pole_id value). */}
      <Modal
        open={showTestModal}
        onClose={() => setShowTestModal(false)}
        title="Test workflow"
        description={(() => {
          const tt = triggers[0]?.trigger_type
          if (tt === 'record_created' || tt === 'record_updated' || tt === 'record_deleted') {
            const tbl = tables.find((t) => t.id === triggers[0]?.table_id)
            return `Provide a sample record from "${tbl?.name ?? 'the trigger table'}" — values here become \`{{trigger.<field>}}\` lookups in your actions.`
          }
          return 'Provide a sample trigger record. Field names here become {{trigger.<field>}} lookups in your actions.'
        })()}
        size="lg"
      >
        <div className="space-y-3">
          {(() => {
            const tbl = tables.find((t) => t.id === triggers[0]?.table_id)
            const fieldNames = tbl?.fields?.filter((f) => !f.is_system).map((f) => f.name) ?? []
            if (fieldNames.length === 0) return null
            return (
              <div className="rounded-md bg-muted/30 border border-border p-2.5">
                <p className="text-[11px] font-medium text-muted-foreground mb-1">
                  Available fields on <span className="text-foreground">{tbl?.name}</span>:
                </p>
                <div className="flex flex-wrap gap-1">
                  {fieldNames.map((n) => (
                    <code key={n} className="text-[11px] px-1.5 py-0.5 rounded bg-card border border-border text-foreground">{n}</code>
                  ))}
                </div>
              </div>
            )
          })()}
          <div>
            <label className="text-xs font-medium text-foreground block mb-1">Sample record (JSON)</label>
            <textarea
              value={testRecordJSON}
              onChange={(e) => { setTestRecordJSON(e.target.value); setTestRecordError(null) }}
              className="w-full min-h-[240px] font-mono text-xs rounded-md border border-border bg-background p-2.5 text-foreground"
              spellCheck={false}
              placeholder='{ "pole_id": "P-1234", "status": "active" }'
            />
            {testRecordError && (
              <p className="text-[11px] text-destructive mt-1 flex items-center gap-1">
                <AlertCircle className="h-3 w-3" /> {testRecordError}
              </p>
            )}
          </div>
          <div className="flex justify-end gap-2 pt-1">
            <Button variant="outline" onClick={() => setShowTestModal(false)}>Cancel</Button>
            <Button
              onClick={() => {
                let parsed: Record<string, unknown> = {}
                const raw = testRecordJSON.trim()
                if (raw && raw !== '{}') {
                  try {
                    const obj = JSON.parse(raw)
                    if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
                      setTestRecordError('Record must be a JSON object, e.g. { "pole_id": "P-1234" }.')
                      return
                    }
                    parsed = obj as Record<string, unknown>
                  } catch (err) {
                    setTestRecordError(`Invalid JSON: ${(err as Error).message}`)
                    return
                  }
                }
                testMutation.mutate(parsed)
              }}
              isLoading={testMutation.isPending}
            >
              <Play className="h-3 w-3 mr-1" /> Run test
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}

// ── Inline single-step debug panel ────────────────────────────────────────────

/**
 * Runs one action handler with a sample record + context. Lives inside the
 * node config column so it can follow the canvas selection — pick a
 * different action node and the panel re-targets it automatically.
 *
 * Side effects (email, webhook, db writes) DO happen — same as a real run.
 *
 * Why inline (not a modal): a modal overlay swallows clicks on the canvas,
 * so users couldn't switch between nodes without first closing it.
 */
function DebugStepPanel({
  workflowId, stepId, nodeLabel, nodeType, actionType, actionConfig, branches, loopConfig,
  getInitialCache, onPersist, onRunSuccess, onActionConfigChange,
  appId, triggerType, tableFields, onSave, isSaving, onClose,
}: {
  workflowId: string
  stepId: string | null
  nodeLabel: string
  nodeType: 'action' | 'if_else' | 'switch' | 'loop' | 'parallel' | string
  actionType: string
  actionConfig: Record<string, unknown>
  branches: unknown[]
  loopConfig: Record<string, unknown>
  getInitialCache?: (stepId: string) => ({
    recordJSON: string
    contextJSON: string
    result: Awaited<ReturnType<typeof workflowsApi.testStep>> | null
  } | undefined)
  onPersist?: (state: {
    recordJSON: string
    contextJSON: string
    result: Awaited<ReturnType<typeof workflowsApi.testStep>> | null
  }) => void
  onRunSuccess?: (output: Record<string, unknown>) => void
  /** Optional callback to push actionConfig edits (e.g. Python code) back to
   *  the parent node. When omitted, the middle-pane code editor is read-only. */
  onActionConfigChange?: (cfg: Record<string, unknown>) => void
  /** Context passed to the AI Python code generator. AI bar hidden when
   *  appId is missing or the step isn't a Python step. */
  appId?: string
  triggerType?: string
  tableFields?: string[]
  /** Save the whole workflow (same action as the topbar Save button). When
   *  omitted, the Save button in the modal header is hidden. */
  onSave?: () => void
  isSaving?: boolean
  onClose: () => void
}) {
  // Hydrate from the parent's per-node cache if present — this is what makes
  // record/context/output stick around when you close and re-open the panel
  // on the same node, and what auto-populates a downstream node with the
  // upstream node's run output.
  const [recordJSON, setRecordJSON] = useState(() => {
    if (stepId && getInitialCache) return getInitialCache(stepId)?.recordJSON ?? '{}'
    return '{}'
  })
  const [contextJSON, setContextJSON] = useState(() => {
    if (stepId && getInitialCache) return getInitialCache(stepId)?.contextJSON ?? '{}'
    return '{}'
  })
  const [recordErr, setRecordErr] = useState<string | null>(null)
  const [contextErr, setContextErr] = useState<string | null>(null)
  const [result, setResult] = useState<Awaited<ReturnType<typeof workflowsApi.testStep>> | null>(() => {
    if (stepId && getInitialCache) return getInitialCache(stepId)?.result ?? null
    return null
  })
  const hasPrefilledRef = useRef(false)

  // Theme for the embedded CodeMirror editors — mirrors the rest of the app.
  const { resolvedTheme } = useTheme()
  const isLight = CM_LIGHT_THEMES.has(resolvedTheme ?? '')

  const isPython = actionType === 'python'
  const pythonCode = (actionConfig.code as string | undefined) ?? ''
  const setPythonCode = (v: string) => {
    if (!onActionConfigChange) return
    onActionConfigChange({ ...actionConfig, code: v })
  }

  // AI is now invoked inline via Ctrl/⌘+K — the top chat panel was removed.
  // `aiAvailable` still gates the inline keymap and the header hint.
  const aiAvailable = isPython && !!appId && !!onActionConfigChange

  // Inline AI prompt — Copilot-style Ctrl+K (Cmd+K) overlay anchored to the
  // CodeMirror selection. Holds a ref to the EditorView so the keymap handler
  // and the submit handler can read selection / dispatch changes against the
  // same instance. Position is in viewport coords (fixed positioning).
  const editorViewRef = useRef<EditorViewType | null>(null)
  const [inlineAi, setInlineAi] = useState<{
    x: number
    y: number
    selFrom: number
    selTo: number
    prompt: string
    generating: boolean
    error: string | null
  } | null>(null)

  // Open the inline prompt at the current selection. Stored as a ref so the
  // CodeMirror dom-event handler (which captures stale closures otherwise)
  // can always invoke the latest version.
  //
  // Positioning: anchor at the START of the selection (not `head` — for
  // multi-line / select-all selections, `head` is at the bottom and would
  // push the popup off the editor). If even the top anchor would clip past
  // the editor's bottom edge, flip the popup above the line. Horizontal
  // bounds are clamped to the editor's rect so it can't escape sideways
  // either (e.g. when the editor doesn't span the full viewport width).
  const openInlineAiAtSelection = useCallback((view: EditorViewType) => {
    if (!aiAvailable) return
    const sel = view.state.selection.main
    const start = Math.min(sel.from, sel.to)
    const coords = view.coordsAtPos(start)
    if (!coords) return

    const editorRect = view.dom.getBoundingClientRect()
    const POPUP_W = 360
    const POPUP_H = 100  // rough — header + input + hint row

    // Vertical: below the anchor line, flipped above if it would clip.
    let top = coords.bottom + 6
    if (top + POPUP_H > editorRect.bottom) {
      top = Math.max(editorRect.top + 4, coords.top - POPUP_H - 6)
    }

    // Horizontal: anchor to coords.left, clamped to editor rect.
    let left = coords.left
    if (left + POPUP_W > editorRect.right) left = editorRect.right - POPUP_W - 4
    if (left < editorRect.left) left = editorRect.left + 4

    setInlineAi({
      x: left,
      y: top,
      selFrom: sel.from,
      selTo: sel.to,
      prompt: '',
      generating: false,
      error: null,
    })
  }, [aiAvailable])
  const openInlineRef = useRef(openInlineAiAtSelection)
  useEffect(() => { openInlineRef.current = openInlineAiAtSelection }, [openInlineAiAtSelection])

  // CodeMirror extension that listens for Ctrl/Cmd+K. Memoised so we don't
  // recreate the EditorView on every render.
  const inlineAiExtension = useMemo(() => EditorView.domEventHandlers({
    keydown(event, view) {
      if ((event.ctrlKey || event.metaKey) && (event.key === 'k' || event.key === 'K')) {
        event.preventDefault()
        // stopPropagation prevents the Topbar's document-level Ctrl+K
        // listener (global search) from firing alongside the inline AI
        // prompt — without it, both trigger on the same keystroke.
        event.stopPropagation()
        editorViewRef.current = view
        openInlineRef.current(view)
        return true
      }
      return false
    },
  }), [])

  const submitInlineAi = () => {
    if (!inlineAi || !appId || !inlineAi.prompt.trim() || inlineAi.generating) return
    setInlineAi((prev) => prev ? { ...prev, generating: true, error: null } : prev)
    aiApi.inlinePythonEdit(appId, {
      prompt: inlineAi.prompt.trim(),
      fullCode: pythonCode,
      selectionStart: inlineAi.selFrom,
      selectionEnd: inlineAi.selTo,
      triggerType,
      tableFields,
    })
      .then((r) => {
        const view = editorViewRef.current
        if (!view) return
        view.dispatch({
          changes: { from: inlineAi.selFrom, to: inlineAi.selTo, insert: r.snippet },
          selection: { anchor: inlineAi.selFrom + r.snippet.length },
        })
        setInlineAi(null)
        view.focus()
      })
      .catch((err) => {
        setInlineAi((prev) => prev ? {
          ...prev,
          generating: false,
          error: err?.response?.data?.detail ?? err?.message ?? 'Generation failed',
        } : prev)
      })
  }

  // Pretty-print one of the JSON editors. Surfaces parse errors via the
  // existing setErr channel so users see why nothing happened.
  const formatJson = (which: 'record' | 'context') => {
    const json = which === 'record' ? recordJSON : contextJSON
    const setJson = which === 'record' ? setRecordJSON : setContextJSON
    const setErr = which === 'record' ? setRecordErr : setContextErr
    try {
      setErr(null)
      setJson(JSON.stringify(JSON.parse(json || '{}'), null, 2))
    } catch (e) {
      setErr(`Invalid JSON: ${(e as Error).message}`)
    }
  }

  const loadLastRun = () => {
    if (!stepId) return
    workflowsApi.getStepLastInput(stepId).then((data) => {
      setRecordJSON(JSON.stringify(data.record ?? {}, null, 2))
      setContextJSON(JSON.stringify(data.context ?? {}, null, 2))
      setRecordErr(null); setContextErr(null)
    }).catch(() => { /* ignore */ })
  }

  // View vs edit mode for the JSON editors. View mode uses the compact viewer
  // (long strings collapsed behind click-to-expand). Edit mode shows the raw
  // CodeMirror so the user can modify the value. Default to view so big blobs
  // (base64 images, file content) don't dominate the first paint.
  const [recordMode, setRecordMode] = useState<'view' | 'edit'>('view')
  const [contextMode, setContextMode] = useState<'view' | 'edit'>('view')
  // Parse JSON for compact viewer; falls back to raw string display if invalid.
  const parseSafe = (s: string): unknown => {
    try { return JSON.parse(s || '{}') } catch { return null }
  }
  const recordParsed = recordMode === 'view' ? parseSafe(recordJSON) : null
  const contextParsed = contextMode === 'view' ? parseSafe(contextJSON) : null

  const runMutation = useMutation({
    mutationFn: (payload: { record: Record<string, unknown>; context: Record<string, unknown> }) =>
      workflowsApi.testStep(workflowId, {
        node_type: nodeType as 'action' | 'if_else' | 'switch' | 'loop' | 'parallel',
        action_type: actionType,
        action_config: actionConfig,
        branches,
        loop_config: loopConfig,
        record: payload.record,
        context: payload.context,
      }),
    onSuccess: (data) => {
      setResult(data)
      // Push the action's output keys into downstream nodes' cached context
      // so the next-node debug panel opens already populated.
      if (data.status === 'success' && data.output && Object.keys(data.output).length > 0) {
        onRunSuccess?.(data.output as Record<string, unknown>)
      }
    },
  })

  // Persist record/context/output to the parent's cache so re-opening the
  // panel (or remounting on node switch) finds the same values back.
  useEffect(() => {
    onPersist?.({ recordJSON, contextJSON, result })
  }, [recordJSON, contextJSON, result, onPersist])

  // Pre-fill from the most recent real run of this step — ONLY if the
  // per-node cache had nothing in it (otherwise we'd clobber values the
  // user typed or that flowed in from an upstream node's run).
  useEffect(() => {
    if (!stepId || hasPrefilledRef.current) return
    hasPrefilledRef.current = true
    const cached = getInitialCache?.(stepId)
    const cacheHadContent = !!cached && (
      cached.recordJSON !== '{}'
      || cached.contextJSON !== '{}'
      || cached.result !== null
    )
    if (cacheHadContent) return
    workflowsApi.getStepLastInput(stepId).then((data) => {
      if (data.record && Object.keys(data.record).length > 0) {
        setRecordJSON(JSON.stringify(data.record, null, 2))
      }
      if (data.context && Object.keys(data.context).length > 0) {
        setContextJSON(JSON.stringify(data.context, null, 2))
      }
    }).catch(() => { /* no last run — leave empty */ })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stepId])

  function parseOr<T>(json: string, fallback: T, setErr: (v: string | null) => void): T | null {
    setErr(null)
    const trimmed = json.trim()
    if (!trimmed || trimmed === '{}') return fallback
    try {
      const obj = JSON.parse(trimmed)
      if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
        setErr('Must be a JSON object, e.g. { "field": "value" }')
        return null
      }
      return obj as T
    } catch (e) {
      setErr(`Invalid JSON: ${(e as Error).message}`)
      return null
    }
  }

  const handleRun = () => {
    const record = parseOr<Record<string, unknown>>(recordJSON, {}, setRecordErr)
    const ctx = parseOr<Record<string, unknown>>(contextJSON, {}, setContextErr)
    if (record === null || ctx === null) return
    runMutation.mutate({ record, context: ctx })
  }

  // Split between the left (record + context + output) and right (python code)
  // panes. Stored as a % so it stays consistent when the modal resizes with
  // the viewport. Bounds keep both sides usable at any width.
  const [leftPct, setLeftPct] = useState(30)
  const rowRef = useRef<HTMLDivElement>(null)
  const onResizeStart = (e: React.PointerEvent) => {
    e.preventDefault()
    const row = rowRef.current
    if (!row) return
    const rect = row.getBoundingClientRect()
    const startX = e.clientX
    const startPct = leftPct
    const onMove = (ev: PointerEvent) => {
      const dx = ev.clientX - startX
      const next = startPct + (dx / rect.width) * 100
      setLeftPct(Math.max(15, Math.min(70, next)))
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  // Vertical splits inside the LEFT column — Record / Context / Output.
  // Stored as percentages summing to 100; each pane gets `flex-grow: pct`
  // and `flex-basis: 0` so they share the column proportionally. Drag the
  // bar between Record↔Context to shift those two; drag Context↔Output to
  // shift those. The non-adjacent pane stays untouched, mirroring how
  // VSCode / IDE pane splitters behave.
  const leftColRef = useRef<HTMLDivElement>(null)
  const [recordPct, setRecordPct] = useState(33)
  const [contextPct, setContextPct] = useState(34)
  const outputPct = Math.max(10, 100 - recordPct - contextPct)
  const MIN_PANE_PCT = 10

  const onRecordContextResize = (e: React.PointerEvent) => {
    e.preventDefault()
    const col = leftColRef.current
    if (!col) return
    const rect = col.getBoundingClientRect()
    const startY = e.clientY
    const startRecord = recordPct
    const startContext = contextPct
    const combined = startRecord + startContext
    const onMove = (ev: PointerEvent) => {
      const dy = ev.clientY - startY
      const deltaPct = (dy / rect.height) * 100
      const next = Math.max(MIN_PANE_PCT, Math.min(combined - MIN_PANE_PCT, startRecord + deltaPct))
      setRecordPct(next)
      setContextPct(combined - next)
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  const onContextOutputResize = (e: React.PointerEvent) => {
    e.preventDefault()
    const col = leftColRef.current
    if (!col) return
    const rect = col.getBoundingClientRect()
    const startY = e.clientY
    const startContext = contextPct
    const startOutput = outputPct
    const combined = startContext + startOutput
    const onMove = (ev: PointerEvent) => {
      const dy = ev.clientY - startY
      const deltaPct = (dy / rect.height) * 100
      const next = Math.max(MIN_PANE_PCT, Math.min(combined - MIN_PANE_PCT, startContext + deltaPct))
      setContextPct(next)
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  return (
    <Dialog.Root open onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm data-[state=open]:animate-fade-in" />
        <Dialog.Content
          aria-describedby={undefined}
          className="fixed left-1/2 top-1/2 z-50 w-[96vw] h-[94vh] -translate-x-1/2 -translate-y-1/2 rounded-lg border border-border bg-card shadow-xl flex flex-col"
        >
          {/* Header — title + run controls */}
          <div className="flex items-center gap-2 p-3 border-b border-border shrink-0">
            <Bug className="h-4 w-4 text-accent shrink-0" />
            <Dialog.Title className="text-sm font-medium text-foreground truncate flex-1" title={nodeLabel || actionType || 'step'}>
              Debug · {nodeLabel || actionType || 'step'}
            </Dialog.Title>
            <Button
              variant="ghost"
              size="sm"
              onClick={loadLastRun}
              disabled={!stepId}
              title="Pre-fill record + context from this step's most recent real run"
            >
              <History className="h-3.5 w-3.5 mr-1" /> Load from last run
            </Button>
            <Button onClick={handleRun} isLoading={runMutation.isPending} size="sm">
              <Play className="h-3.5 w-3.5 mr-1" />
              {result ? 'Run again' : 'Run'}
            </Button>
            {onSave && (
              <Button
                onClick={onSave}
                isLoading={!!isSaving}
                size="sm"
                variant="outline"
                title="Save the workflow (same as the topbar Save button)"
              >
                <Save className="h-3.5 w-3.5 mr-1" /> Save
              </Button>
            )}
            <Button variant="ghost" size="icon-sm" onClick={onClose} title="Close — your code edits stay; click Save to persist them">
              <X className="h-4 w-4" />
            </Button>
          </div>

          {/* 2-column resizable layout: (record + context + output) | python code.
              Left default 30%, right 70%. Drag the divider to rebalance. */}
          <div ref={rowRef} className="flex-1 flex bg-border overflow-hidden">

            {/* LEFT — Record / Context / Output stacked, each individually
                resizable via the horizontal splitters between them. */}
            <div
              ref={leftColRef}
              style={{ width: `${leftPct}%` }}
              className="flex flex-col bg-card overflow-hidden min-w-0 shrink-0"
            >
              {/* Record */}
              <div style={{ flex: `${recordPct} 1 0` }} className="flex flex-col min-h-0">
                <div className="flex items-center justify-between px-3 py-2 border-b border-border bg-accent/5 shrink-0">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Record (JSON)</span>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => setRecordMode((m) => m === 'view' ? 'edit' : 'view')}
                      className="flex items-center gap-1 text-[10px] text-muted-foreground hover:text-foreground rounded px-1.5 py-0.5 hover:bg-muted/40"
                      title="Toggle between compact viewer and raw editor"
                    >
                      {recordMode === 'view' ? 'Edit' : 'View'}
                    </button>
                    <button
                      type="button"
                      onClick={() => formatJson('record')}
                      className="flex items-center gap-1 text-[10px] text-muted-foreground hover:text-foreground rounded px-1.5 py-0.5 hover:bg-muted/40"
                      title="Pretty-print JSON"
                    >
                      <Sparkles className="h-3 w-3" /> Format
                    </button>
                  </div>
                </div>
                <div className="flex-1 min-h-0 overflow-hidden">
                  {recordMode === 'view' && recordParsed !== null ? (
                    <CompactJsonView value={recordParsed} className="h-full" />
                  ) : (
                    <CodeMirror
                      value={recordJSON}
                      height="100%"
                      theme={isLight ? 'light' : dracula}
                      extensions={[json()]}
                      onChange={(v) => { setRecordJSON(v); setRecordErr(null) }}
                      basicSetup={{ lineNumbers: true, foldGutter: true, bracketMatching: true, closeBrackets: true, indentOnInput: true }}
                      style={{ height: '100%', fontSize: '13px' }}
                    />
                  )}
                </div>
                {recordErr && (
                  <div className="px-3 py-1.5 border-t border-border bg-destructive/10 text-[10px] text-destructive flex items-center gap-1 shrink-0">
                    <AlertCircle className="h-3 w-3" /> {recordErr}
                  </div>
                )}
              </div>

              {/* Splitter: Record ↔ Context */}
              <div
                onPointerDown={onRecordContextResize}
                role="separator"
                aria-orientation="horizontal"
                title="Drag to resize"
                className="h-1.5 cursor-row-resize bg-border hover:bg-accent/50 active:bg-accent transition-colors shrink-0 group"
              >
                <div className="w-full h-px my-auto bg-border group-hover:bg-accent/70" />
              </div>

              {/* Context */}
              <div style={{ flex: `${contextPct} 1 0` }} className="flex flex-col min-h-0">
                <div className="flex items-center justify-between px-3 py-2 border-b border-border bg-accent/5 shrink-0">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Context (JSON)</span>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => setContextMode((m) => m === 'view' ? 'edit' : 'view')}
                      className="flex items-center gap-1 text-[10px] text-muted-foreground hover:text-foreground rounded px-1.5 py-0.5 hover:bg-muted/40"
                      title="Toggle between compact viewer and raw editor"
                    >
                      {contextMode === 'view' ? 'Edit' : 'View'}
                    </button>
                    <button
                      type="button"
                      onClick={() => formatJson('context')}
                      className="flex items-center gap-1 text-[10px] text-muted-foreground hover:text-foreground rounded px-1.5 py-0.5 hover:bg-muted/40"
                      title="Pretty-print JSON"
                    >
                      <Sparkles className="h-3 w-3" /> Format
                    </button>
                  </div>
                </div>
                <div className="flex-1 min-h-0 overflow-hidden">
                  {contextMode === 'view' && contextParsed !== null ? (
                    <CompactJsonView value={contextParsed} className="h-full" />
                  ) : (
                    <CodeMirror
                      value={contextJSON}
                      height="100%"
                      theme={isLight ? 'light' : dracula}
                      extensions={[json()]}
                      onChange={(v) => { setContextJSON(v); setContextErr(null) }}
                      basicSetup={{ lineNumbers: true, foldGutter: true, bracketMatching: true, closeBrackets: true, indentOnInput: true }}
                      style={{ height: '100%', fontSize: '13px' }}
                    />
                  )}
                </div>
                {contextErr && (
                  <div className="px-3 py-1.5 border-t border-border bg-destructive/10 text-[10px] text-destructive flex items-center gap-1 shrink-0">
                    <AlertCircle className="h-3 w-3" /> {contextErr}
                  </div>
                )}
              </div>

              {/* Splitter: Context ↔ Output */}
              <div
                onPointerDown={onContextOutputResize}
                role="separator"
                aria-orientation="horizontal"
                title="Drag to resize"
                className="h-1.5 cursor-row-resize bg-border hover:bg-accent/50 active:bg-accent transition-colors shrink-0 group"
              >
                <div className="w-full h-px my-auto bg-border group-hover:bg-accent/70" />
              </div>

              {/* Output */}
              <div style={{ flex: `${outputPct} 1 0` }} className="flex flex-col min-h-0">
                <div className="px-3 py-2 border-b border-border bg-accent/5 shrink-0">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Output</span>
                </div>
                <div className="flex-1 min-h-0 overflow-auto p-3 space-y-3">
                  {!result && (
                    <p className="text-[11px] text-muted-foreground">
                      Click <span className="font-medium text-foreground">Run</span> to test this step. Output, logs, and errors appear here.
                    </p>
                  )}
                  {result && (
                    <>
                      <div className="flex items-center gap-1.5 text-[11px]">
                        {result.status === 'success' ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                        ) : result.status === 'failed' ? (
                          <XCircle className="h-3.5 w-3.5 text-destructive" />
                        ) : (
                          <AlertCircle className="h-3.5 w-3.5 text-muted-foreground" />
                        )}
                        <span className={cn(
                          'font-medium uppercase tracking-wider text-[10px]',
                          result.status === 'success' && 'text-emerald-400',
                          result.status === 'failed' && 'text-destructive',
                          (result.status === 'skipped' || result.status === 'pending') && 'text-muted-foreground',
                        )}>
                          {result.status}
                        </span>
                        <span className="text-muted-foreground">· {result.duration_ms}ms</span>
                        {result.pause_signal && (
                          <span className="text-muted-foreground">· paused</span>
                        )}
                      </div>

                      {result.error && (
                        <div>
                          <div className="text-[10px] font-semibold uppercase tracking-wider text-destructive mb-1">Error</div>
                          <pre className="rounded bg-destructive/10 border border-destructive/30 px-2 py-1.5 text-[11px] text-destructive whitespace-pre-wrap break-all font-mono">
                            {result.error}
                          </pre>
                        </div>
                      )}

                      {result.logs && (
                        <div>
                          <div className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground mb-1">Logs</div>
                          <pre className="rounded bg-black/30 border border-border px-2 py-1.5 text-[11px] text-muted-foreground whitespace-pre-wrap break-all font-mono">
                            {result.logs}
                          </pre>
                        </div>
                      )}

                      {result.output && Object.keys(result.output).length > 0 && (
                        <div>
                          <div className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground mb-1">Output</div>
                          <div className="rounded bg-black/30 border border-border max-h-[40vh] overflow-auto">
                            <CompactJsonView value={result.output} />
                          </div>
                        </div>
                      )}
                    </>
                  )}
                </div>
              </div>
            </div>

            {/* Resize handle. Wider hit area than the visible 1px line so it's
                easy to grab; the inner div is the visual marker. */}
            <div
              onPointerDown={onResizeStart}
              role="separator"
              aria-orientation="vertical"
              title="Drag to resize"
              className="w-1.5 cursor-col-resize bg-border hover:bg-accent/50 active:bg-accent transition-colors shrink-0 group"
            >
              <div className="h-full w-px mx-auto bg-border group-hover:bg-accent/70" />
            </div>

            {/* RIGHT — Python code (or read-only step config for non-python). */}
            <div className="flex flex-col bg-card overflow-hidden min-w-0 flex-1">
              <div className="flex items-center justify-between px-3 py-2 border-b border-border bg-accent/5 shrink-0">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  {isPython ? 'Python code' : 'Step config'}
                </span>
                <div className="flex items-center gap-2">
                  {isPython && aiAvailable && (
                    <span className="text-[10px] text-muted-foreground" title="Select code (or place cursor) and press Ctrl/⌘+K to edit with AI inline">
                      <kbd className="px-1 py-0.5 rounded bg-muted/60 border border-border text-[9px]">⌘K</kbd> AI edit
                    </span>
                  )}
                  {isPython && !onActionConfigChange && (
                    <span className="text-[10px] text-muted-foreground italic">read-only</span>
                  )}
                </div>
              </div>

              <div className="flex-1 min-h-0 overflow-hidden relative">
                {isPython ? (
                  <CodeMirror
                    value={pythonCode}
                    height="100%"
                    theme={isLight ? 'light' : dracula}
                    extensions={[python(), inlineAiExtension]}
                    onChange={setPythonCode}
                    onCreateEditor={(view) => { editorViewRef.current = view }}
                    editable={!!onActionConfigChange}
                    readOnly={!onActionConfigChange}
                    basicSetup={{ lineNumbers: true, foldGutter: true, bracketMatching: true, closeBrackets: true, indentOnInput: true, autocompletion: true }}
                    style={{ height: '100%', fontSize: '13px' }}
                  />
                ) : (
                  <pre className="h-full overflow-auto p-3 text-[11px] text-muted-foreground whitespace-pre-wrap break-all font-mono">
                    {JSON.stringify(actionConfig, null, 2)}
                  </pre>
                )}

                {/* Inline AI prompt — floats over the editor, anchored to the
                    current selection. Hit Ctrl/Cmd+K with text selected (or
                    cursor placed) to open. Esc to dismiss. Enter to submit. */}
                {inlineAi && (
                  <div
                    style={{
                      position: 'fixed',
                      left: Math.max(8, Math.min(window.innerWidth - 380, inlineAi.x)),
                      top: Math.max(8, Math.min(window.innerHeight - 80, inlineAi.y)),
                      width: 360,
                      zIndex: 60,
                    }}
                    className="rounded-md border border-border bg-card shadow-xl"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <div className="flex items-center gap-1.5 px-2 pt-2 text-[11px] font-semibold text-primary">
                      <Wand2 className="h-3.5 w-3.5" />
                      {inlineAi.selFrom !== inlineAi.selTo ? 'Edit selection with AI' : 'Insert with AI'}
                      <button
                        type="button"
                        onClick={() => setInlineAi(null)}
                        className="ml-auto text-muted-foreground hover:text-foreground"
                        title="Cancel (Esc)"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                    <div className="flex gap-1.5 px-2 py-2">
                      <input
                        autoFocus
                        type="text"
                        value={inlineAi.prompt}
                        onChange={(e) => setInlineAi((prev) => prev ? { ...prev, prompt: e.target.value, error: null } : prev)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') { e.preventDefault(); submitInlineAi() }
                          if (e.key === 'Escape') { e.preventDefault(); setInlineAi(null); editorViewRef.current?.focus() }
                        }}
                        placeholder={inlineAi.selFrom !== inlineAi.selTo
                          ? 'Describe how to change the selection…'
                          : 'Describe what to insert at the cursor…'}
                        className="flex-1 min-w-0 h-7 text-xs bg-background border border-border rounded px-2 text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary/50"
                        disabled={inlineAi.generating}
                      />
                      <button
                        disabled={!inlineAi.prompt.trim() || inlineAi.generating}
                        onClick={submitInlineAi}
                        className="shrink-0 h-7 w-7 rounded bg-primary text-primary-foreground hover:bg-primary/90 disabled:opacity-40 disabled:cursor-not-allowed transition-colors flex items-center justify-center"
                        title={inlineAi.generating ? 'Generating…' : 'Apply (Enter)'}
                      >
                        {inlineAi.generating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Wand2 className="h-3.5 w-3.5" />}
                      </button>
                    </div>
                    {inlineAi.error && (
                      <p className="px-2 pb-2 text-[10px] text-destructive flex items-center gap-1">
                        <AlertCircle className="h-3 w-3" /> {inlineAi.error}
                      </p>
                    )}
                    <p className="px-2 pb-2 text-[10px] text-muted-foreground">
                      Enter to apply · Esc to cancel
                    </p>
                  </div>
                )}
              </div>
            </div>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

export default function WorkflowBuilderPage() {
  const { orgId = '', appId = '', workflowId = '' } = useParams()
  return (
    <ReactFlowProvider>
      <WorkflowCanvas workflowId={workflowId} appId={appId} orgId={orgId} />
    </ReactFlowProvider>
  )
}
