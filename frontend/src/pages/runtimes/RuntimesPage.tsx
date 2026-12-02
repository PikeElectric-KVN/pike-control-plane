import { useState } from 'react'
import { useParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { runtimesApi, type Runtime, type RuntimeCreated } from '@/api/runtimes'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { Server, Plus, RotateCcw, Trash2, Star, Copy, Check, Activity, RefreshCw, Terminal } from 'lucide-react'
import { cn } from '@/utils/cn'

// ── Secret key reveal dialog ─────────────────────────────────────────────────

/** The backend's API base as an absolute URL — what a server elsewhere calls. */
function apiBaseUrl(): string {
  const base = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '/api/v1'
  return new URL(base, window.location.origin).toString().replace(/\/$/, '')
}

/** The PowerShell one-liners for a Windows runtime (see runtime_package/install.ps1).
 *  Upgrade and uninstall need no key: the installer reuses the one saved on the server. */
function windowsCommand(action: 'install' | 'upgrade' | 'uninstall' | 'uninstall-all', key?: string): string {
  const load = `irm '${apiBaseUrl()}/runtime/install.ps1' | iex`
  switch (action) {
    case 'install': return `${load}; Install-PikeRuntime -Key '${key}'`
    case 'upgrade': return `${load}; Install-PikeRuntime`
    case 'uninstall': return `${load}; Uninstall-PikeRuntime`
    case 'uninstall-all': return `${load}; Uninstall-PikeRuntime -RemoveFiles`
  }
}

function CopyRow({ value, label }: { value: string; label: string }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    await navigator.clipboard.writeText(value)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }
  return (
    <div className="flex items-start gap-2">
      <code className="flex-1 rounded-md bg-muted px-3 py-2 text-xs font-mono text-foreground break-all whitespace-pre-wrap">
        {value}
      </code>
      <Button size="sm" variant="outline" onClick={copy} title={`Copy ${label}`}>
        {copied ? <Check className="h-4 w-4 text-emerald-400" /> : <Copy className="h-4 w-4" />}
      </Button>
    </div>
  )
}

function KeyRevealDialog({
  keyValue,
  runtimeName,
  onClose,
}: {
  keyValue: string
  runtimeName: string
  onClose: () => void
}) {
  const [tab, setTab] = useState<'windows' | 'container'>('windows')
  const api = apiBaseUrl()
  // One line for an elevated PowerShell: fetches the installer from this
  // backend and runs it with this runtime's key (see runtime_package/install.ps1).
  const command = windowsCommand('install', keyValue)
  const tabCls = (t: typeof tab) => cn(
    'px-3 py-1.5 text-xs font-medium rounded-md transition-colors',
    tab === t ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground',
  )

  return (
    <Modal open title={`Set up ${runtimeName}`} onClose={onClose} size="md">
      <div className="space-y-4">
        <p className="text-sm text-muted-foreground">
          The key below is shown <strong className="text-foreground">only now</strong> — copy what you need before closing.
        </p>
        <div className="inline-flex gap-1 rounded-lg bg-muted p-1">
          <button type="button" className={tabCls('windows')} onClick={() => setTab('windows')}>Install on Windows</button>
          <button type="button" className={tabCls('container')} onClick={() => setTab('container')}>Container / manual</button>
        </div>

        {tab === 'windows' ? (
          <div className="space-y-2">
            <p className="text-xs text-muted-foreground">
              On the Windows server, open <strong className="text-foreground">PowerShell as administrator</strong> and run:
            </p>
            <CopyRow value={command} label="install command" />
            <ul className="text-[11px] text-muted-foreground list-disc pl-4 space-y-0.5">
              <li>Installs Python 3.12 if needed, downloads the runtime from this environment, installs its libraries, and starts it — it then shows <strong>Online</strong> here.</li>
              <li>It keeps running across reboots (scheduled task <code>PikeRuntime</code>, files in <code>C:\PikeRuntime</code>).</li>
              <li>Run the same command again to upgrade after a release. The server needs outbound HTTPS to <code>{new URL(api).host}</code>.</li>
              <li>The command contains the key — treat it like a password.</li>
            </ul>
            <p className="text-xs text-muted-foreground pt-1">To remove it from the server later (also under <strong className="text-foreground">Server commands</strong> on the runtime):</p>
            <CopyRow value={windowsCommand('uninstall')} label="uninstall command" />
          </div>
        ) : (
          <div className="space-y-2">
            <p className="text-xs text-muted-foreground">Set these environment variables on the runtime container or process:</p>
            <CopyRow value={`PIKE_API_URL=${api}\nPIKE_RUNTIME_KEY=${keyValue}`} label="environment variables" />
          </div>
        )}

        <div className="flex justify-end">
          <Button onClick={onClose}>Done</Button>
        </div>
      </div>
    </Modal>
  )
}

// ── Create dialog ────────────────────────────────────────────────────────────

function CreateRuntimeDialog({
  orgId,
  onClose,
  onCreated,
}: {
  orgId: string
  onClose: () => void
  onCreated: (r: RuntimeCreated) => void
}) {
  const [name, setName] = useState('')
  const qc = useQueryClient()

  const create = useMutation({
    mutationFn: () => runtimesApi.create(orgId, name.trim()),
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ['runtimes', orgId] })
      onCreated(data)
    },
  })

  return (
    <Modal open title="New Runtime" onClose={onClose} size="sm">
      <div className="space-y-4">
        <div className="space-y-1.5">
          <p className="text-sm font-medium text-foreground">Name</p>
          <Input
            placeholder="e.g. Production Worker"
            value={name}
            onChange={e => setName(e.target.value)}
            onKeyDown={e => e.key === 'Enter' && name.trim() && create.mutate()}
            autoFocus
          />
        </div>
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button
            onClick={() => create.mutate()}
            disabled={!name.trim() || create.isPending}
            isLoading={create.isPending}
          >
            Create
          </Button>
        </div>
      </div>
    </Modal>
  )
}

// ── Server commands (Windows) ────────────────────────────────────────────────

function ServerCommandsDialog({ runtimeName, onClose }: { runtimeName: string; onClose: () => void }) {
  return (
    <Modal open title={`Server commands — ${runtimeName}`} onClose={onClose} size="md">
      <div className="space-y-4">
        <p className="text-xs text-muted-foreground">
          Run these on the Windows server in <strong className="text-foreground">PowerShell as administrator</strong>.
          None of them contains the key — the server already has it.
        </p>
        <div className="space-y-1.5">
          <p className="text-sm font-medium">Upgrade</p>
          <p className="text-[11px] text-muted-foreground">After a release: downloads this environment's runtime again, updates its libraries and restarts it.</p>
          <CopyRow value={windowsCommand('upgrade')} label="upgrade command" />
        </div>
        <div className="space-y-1.5">
          <p className="text-sm font-medium">Uninstall</p>
          <p className="text-[11px] text-muted-foreground">Stops the runtime and removes its scheduled task; files stay in <code>C:\PikeRuntime</code>.</p>
          <CopyRow value={windowsCommand('uninstall')} label="uninstall command" />
          <p className="text-[11px] text-muted-foreground pt-1">…and also delete <code>C:\PikeRuntime</code> (settings, logs, libraries):</p>
          <CopyRow value={windowsCommand('uninstall-all')} label="uninstall and delete files command" />
        </div>
        <p className="text-[11px] text-muted-foreground">
          Moving it to another key? Use <strong>Rotate key</strong> for a new install command.
        </p>
        <div className="flex justify-end"><Button onClick={onClose}>Done</Button></div>
      </div>
    </Modal>
  )
}

// ── Delete confirm dialog ────────────────────────────────────────────────────

function DeleteConfirmDialog({
  runtimeName,
  onConfirm,
  onClose,
  isPending,
}: {
  runtimeName: string
  onConfirm: () => void
  onClose: () => void
  isPending: boolean
}) {
  return (
    <Modal open title="Delete runtime?" onClose={onClose} size="md">
      <div className="space-y-4">
        <p className="text-sm text-muted-foreground">
          <strong className="text-foreground">{runtimeName}</strong> will be deleted.
          Any workflow jobs assigned to this runtime will stall until reassigned.
        </p>
        <div className="space-y-1.5">
          <p className="text-xs text-muted-foreground">
            Deleting it here doesn't stop the server. On a Windows server, remove it there too (PowerShell as administrator):
          </p>
          <CopyRow value={windowsCommand('uninstall-all')} label="uninstall command" />
        </div>
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button
            onClick={onConfirm}
            disabled={isPending}
            isLoading={isPending}
            className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
          >
            Delete
          </Button>
        </div>
      </div>
    </Modal>
  )
}

// ── Runtime card ─────────────────────────────────────────────────────────────

function RuntimeCard({
  runtime,
  orgId,
  onKeyRevealed,
}: {
  runtime: Runtime
  orgId: string
  onKeyRevealed: (r: RuntimeCreated) => void
}) {
  const qc = useQueryClient()
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [showCommands, setShowCommands] = useState(false)

  const setDefault = useMutation({
    mutationFn: () => runtimesApi.update(orgId, runtime.id, { is_default: true }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['runtimes', orgId] }),
  })

  const rotateKey = useMutation({
    mutationFn: () => runtimesApi.rotateKey(orgId, runtime.id),
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ['runtimes', orgId] })
      onKeyRevealed(data)
    },
  })

  const del = useMutation({
    mutationFn: () => runtimesApi.delete(orgId, runtime.id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['runtimes', orgId] })
      setConfirmDelete(false)
    },
  })

  const isOnline = runtime.status === 'online'
  const lastSeen = runtime.last_heartbeat
    ? new Date(runtime.last_heartbeat).toLocaleString()
    : 'Never'

  return (
    <>
      <div className="rounded-xl border border-border bg-card p-5">
        <div className="flex items-start gap-4">
          <div className={cn(
            'mt-0.5 rounded-lg p-2',
            isOnline ? 'bg-emerald-400/10 text-emerald-400' : 'bg-muted text-muted-foreground',
          )}>
            <Server className="h-5 w-5" />
          </div>

          <div className="flex-1 min-w-0">
            <div className="flex flex-wrap items-center gap-2 mb-0.5">
              <span className="text-sm font-semibold text-foreground">{runtime.name}</span>
              {runtime.is_default && (
                <span className="inline-flex items-center gap-1 rounded-full bg-primary/10 border border-primary/20 px-2 py-0.5 text-[10px] font-semibold text-primary">
                  <Star className="h-2.5 w-2.5" /> Default
                </span>
              )}
              <span className={cn(
                'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold',
                isOnline
                  ? 'bg-emerald-400/10 border-emerald-400/20 text-emerald-400'
                  : 'bg-muted border-border text-muted-foreground',
              )}>
                <span className={cn('h-1.5 w-1.5 rounded-full', isOnline ? 'bg-emerald-400' : 'bg-muted-foreground')} />
                {isOnline ? 'Online' : 'Offline'}
              </span>
            </div>

            <div className="text-xs text-muted-foreground space-y-0.5 mt-1">
              <div>Key: <code className="font-mono text-foreground/80">{runtime.key_prefix}</code></div>
              <div className="flex items-center gap-1">
                <Activity className="h-3 w-3" />
                Last heartbeat: {lastSeen}
              </div>
            </div>

            <div className="flex flex-wrap gap-2 mt-4">
              {!runtime.is_default && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => setDefault.mutate()}
                  disabled={setDefault.isPending}
                  className="h-7 text-xs"
                >
                  <Star className="h-3 w-3 mr-1" />
                  Set as default
                </Button>
              )}
              <Button
                size="sm"
                variant="outline"
                onClick={() => rotateKey.mutate()}
                disabled={rotateKey.isPending}
                className="h-7 text-xs"
              >
                <RotateCcw className="h-3 w-3 mr-1" />
                Rotate key
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => setShowCommands(true)}
                className="h-7 text-xs"
                title="Upgrade or uninstall on a Windows server"
              >
                <Terminal className="h-3 w-3 mr-1" />
                Server commands
              </Button>
              {!runtime.is_default && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => setConfirmDelete(true)}
                  className="h-7 text-xs text-destructive hover:text-destructive border-destructive/30 hover:border-destructive/60"
                >
                  <Trash2 className="h-3 w-3 mr-1" />
                  Delete
                </Button>
              )}
            </div>
          </div>
        </div>
      </div>

      {showCommands && (
        <ServerCommandsDialog runtimeName={runtime.name} onClose={() => setShowCommands(false)} />
      )}
      {confirmDelete && (
        <DeleteConfirmDialog
          runtimeName={runtime.name}
          onConfirm={() => del.mutate()}
          onClose={() => setConfirmDelete(false)}
          isPending={del.isPending}
        />
      )}
    </>
  )
}

// ── Page ─────────────────────────────────────────────────────────────────────

export function RuntimesPage() {
  const { orgId } = useParams<{ orgId: string }>()
  const [showCreate, setShowCreate] = useState(false)
  const [revealedKey, setRevealedKey] = useState<RuntimeCreated | null>(null)

  const { data: runtimes = [], isLoading, isFetching, refetch } = useQuery({
    queryKey: ['runtimes', orgId],
    queryFn: () => runtimesApi.list(orgId!),
    enabled: !!orgId,
    refetchInterval: 15_000,
  })

  const handleCreated = (r: RuntimeCreated) => {
    setShowCreate(false)
    setRevealedKey(r)
  }

  return (
    <div className="flex-1 overflow-auto">
      <div className="max-w-2xl mx-auto px-6 py-8">

        <div className="flex items-center justify-between mb-6">
          <div>
            <h1 className="text-xl font-bold text-foreground">Runtimes</h1>
            <p className="text-sm text-muted-foreground mt-0.5">
              Workflow execution environments. The default runtime processes all queued jobs.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Button variant="outline" size="sm" onClick={() => refetch()} disabled={isFetching} className="shrink-0">
              <RefreshCw className={cn('h-4 w-4', isFetching && 'animate-spin')} />
            </Button>
            <Button onClick={() => setShowCreate(true)} size="sm" className="shrink-0 whitespace-nowrap">
              <Plus className="h-4 w-4 mr-1.5" />
              New Runtime
            </Button>
          </div>
        </div>

        {/* How to use */}
        <div className="mb-6 rounded-xl border border-border bg-muted/20 p-4 text-xs text-muted-foreground space-y-1">
          <p className="font-semibold text-foreground text-sm mb-2">Deploying a standalone runtime</p>
          <p>1. Create a runtime here and copy the API key (shown once).</p>
          <p>2. Set the following env vars on your runtime container:</p>
          <div className="mt-2 space-y-1 font-mono text-[11px] text-foreground/80">
            <div className="rounded bg-muted px-2 py-1">PIKE_API_URL=https://your-backend/api/v1</div>
            <div className="rounded bg-muted px-2 py-1">PIKE_RUNTIME_KEY=pk_rt_…</div>
          </div>
          <p className="mt-2">3. Run: <code className="bg-muted px-1 rounded">docker run pike-runtime</code></p>
          <p>4. Set the runtime as <strong>Default</strong> so new workflow jobs are routed to it.</p>
        </div>

        {isLoading ? (
          <div className="space-y-3">
            {[1, 2].map(i => (
              <div key={i} className="h-28 rounded-xl border border-border bg-card animate-pulse" />
            ))}
          </div>
        ) : runtimes.length === 0 ? (
          <div className="rounded-xl border border-dashed border-border p-10 text-center">
            <Server className="h-8 w-8 mx-auto text-muted-foreground/40 mb-3" />
            <p className="text-sm font-medium text-foreground">No runtimes yet</p>
            <p className="text-xs text-muted-foreground mt-1 mb-4">
              The embedded runtime (running inside the backend process) handles jobs by default.
              Create a standalone runtime to move execution to a dedicated container.
            </p>
            <Button size="sm" onClick={() => setShowCreate(true)}>
              <Plus className="h-4 w-4 mr-1.5" />
              New Runtime
            </Button>
          </div>
        ) : (
          <div className="space-y-3">
            {runtimes.map(r => (
              <RuntimeCard
                key={r.id}
                runtime={r}
                orgId={orgId!}
                onKeyRevealed={setRevealedKey}
              />
            ))}
          </div>
        )}
      </div>

      {showCreate && orgId && (
        <CreateRuntimeDialog
          orgId={orgId}
          onClose={() => setShowCreate(false)}
          onCreated={handleCreated}
        />
      )}

      {revealedKey && (
        <KeyRevealDialog
          keyValue={revealedKey.key}
          runtimeName={revealedKey.name}
          onClose={() => setRevealedKey(null)}
        />
      )}
    </div>
  )
}
