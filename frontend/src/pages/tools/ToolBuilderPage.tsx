import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useTheme } from 'next-themes'
import { ArrowLeft, Settings2, Save, Wrench, CheckCircle2, Send, Loader2, AlertCircle, Sparkles, Copy, Check, Wand2, X, Lock } from 'lucide-react'
import CodeMirror from '@uiw/react-codemirror'
import { dracula } from '@uiw/codemirror-theme-dracula'
import { python } from '@codemirror/lang-python'
import { json as jsonLang } from '@codemirror/lang-json'
import { EditorView } from '@codemirror/view'
import type { EditorView as EditorViewType } from '@codemirror/view'
import { toolsApi } from '@/api/tools'
import { aiApi } from '@/api/ai'
import { workflowSecretsApi } from '@/api/workflowSecrets'
import { Input, Textarea } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { RuntimePicker } from '@/components/RuntimePicker'

const LIGHT_THEMES = new Set(['light', 'lavender', 'sky', 'sage', 'blush', 'sand'])

// ── JSON Schema → sample value ───────────────────────────────────────────────
//
// Walks a (partial) JSON Schema and produces a representative example value.
// Covers the cases the AI Builder generates: object with `properties`, scalar
// types, enums, defaults, arrays with `items`. Unknown / missing types fall
// back to `null` so the user can see the field and fix the type by hand.

type JsonSchema = {
  type?: string
  properties?: Record<string, JsonSchema>
  required?: string[]
  items?: JsonSchema
  default?: unknown
  example?: unknown
  enum?: unknown[]
  format?: string
}

function sampleFromSchema(schema: JsonSchema | null | undefined): unknown {
  if (!schema || typeof schema !== 'object') return null
  if ('default' in schema && schema.default !== undefined) return schema.default
  if ('example' in schema && schema.example !== undefined) return schema.example
  if (Array.isArray(schema.enum) && schema.enum.length > 0) return schema.enum[0]

  const t = schema.type
  if (t === 'object' || schema.properties) {
    const out: Record<string, unknown> = {}
    const props = schema.properties ?? {}
    for (const [key, sub] of Object.entries(props)) {
      out[key] = sampleFromSchema(sub)
    }
    return out
  }
  if (t === 'array') {
    return schema.items ? [sampleFromSchema(schema.items)] : []
  }
  if (t === 'string') {
    if (schema.format === 'date-time') return new Date().toISOString()
    if (schema.format === 'date') return new Date().toISOString().slice(0, 10)
    if (schema.format === 'email') return 'user@example.com'
    if (schema.format === 'uri' || schema.format === 'url') return 'https://example.com'
    return ''
  }
  if (t === 'integer' || t === 'number') return 0
  if (t === 'boolean') return false
  if (t === 'null') return null
  return null
}

export function ToolBuilderPage() {
  const { orgId, appId, toolId } = useParams<{ orgId: string; appId: string; toolId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { resolvedTheme } = useTheme()
  const [showSettings, setShowSettings] = useState(true)

  // Local mirrors of editable fields
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [code, setCode] = useState('')
  const [schemaText, setSchemaText] = useState('')
  const [schemaError, setSchemaError] = useState<string | null>(null)
  const [runtimeId, setRuntimeId] = useState<string | null>(null)
  const [savedAt, setSavedAt] = useState<number | null>(null)

  // Test runner
  const [testInputText, setTestInputText] = useState('{}')
  const [testResult, setTestResult] = useState<{ result: unknown; logs: string; error: string | null; duration_ms: number } | null>(null)
  const [testInputError, setTestInputError] = useState<string | null>(null)
  const [testStatus, setTestStatus] = useState<'idle' | 'queued' | 'running' | 'done'>('idle')
  const [testJobId, setTestJobId] = useState<string | null>(null)
  const [outputPretty, setOutputPretty] = useState(true)
  const [outputCopied, setOutputCopied] = useState(false)

  // Inline AI prompt — Copilot-style Ctrl+K (Cmd+K) overlay anchored to the
  // CodeMirror selection. Mirrors WorkflowBuilderPage's implementation but
  // wired to the tool context (input/secrets/result globals).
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

  // The list of secret names is shown to the AI so it can reference real
  // app-configured secrets instead of inventing names that collide.
  const { data: secretsList = [] } = useQuery({
    queryKey: ['workflow-secrets', appId],
    queryFn: () => workflowSecretsApi.list(appId!),
    enabled: !!appId,
  })
  const secretNames = useMemo(() => secretsList.map((s) => s.name), [secretsList])

  const formatJsonText = (raw: string, setter: (v: string) => void, setError: (v: string | null) => void) => {
    if (!raw.trim()) return
    try {
      const parsed = JSON.parse(raw)
      setter(JSON.stringify(parsed, null, 2))
      setError(null)
    } catch (e) {
      setError((e as Error)?.message ?? 'Invalid JSON.')
    }
  }

  const outputText = testResult
    ? (outputPretty
        ? JSON.stringify(testResult.result, null, 2)
        : JSON.stringify(testResult.result))
    : (testStatus !== 'idle' && testStatus !== 'done' ? '(running…)' : '(no run yet)')

  const copyOutput = async () => {
    try {
      await navigator.clipboard.writeText(outputText)
      setOutputCopied(true)
      setTimeout(() => setOutputCopied(false), 1500)
    } catch {
      /* clipboard API blocked — ignore */
    }
  }

  // Inline AI: open the prompt at the current selection. Same positioning
  // logic as the workflow builder — anchor at the start of the selection,
  // flip above the line if the popup would clip past the editor bottom.
  const aiAvailable = !!appId
  const openInlineAiAtSelection = useCallback((view: EditorViewType) => {
    if (!aiAvailable) return
    const sel = view.state.selection.main
    const start = Math.min(sel.from, sel.to)
    const coords = view.coordsAtPos(start)
    if (!coords) return
    const editorRect = view.dom.getBoundingClientRect()
    const POPUP_W = 360
    const POPUP_H = 100
    let top = coords.bottom + 6
    if (top + POPUP_H > editorRect.bottom) {
      top = Math.max(editorRect.top + 4, coords.top - POPUP_H - 6)
    }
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

  const inlineAiExtension = useMemo(() => EditorView.domEventHandlers({
    keydown(event, view) {
      if ((event.ctrlKey || event.metaKey) && (event.key === 'k' || event.key === 'K')) {
        event.preventDefault()
        // stopPropagation prevents the Topbar's document-level Ctrl+K
        // listener (global search) from firing in addition to the inline
        // AI prompt — without this, both fire on the same keystroke.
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
    let parsedSchema: Record<string, unknown> | null = null
    if (schemaText.trim()) {
      try { parsedSchema = JSON.parse(schemaText) } catch { /* leave null */ }
    }
    aiApi.inlinePythonEdit(appId, {
      prompt: inlineAi.prompt.trim(),
      fullCode: code,
      selectionStart: inlineAi.selFrom,
      selectionEnd: inlineAi.selTo,
      context: 'tool',
      secretNames,
      inputSchema: parsedSchema,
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
      .catch((err: { response?: { data?: { detail?: string } }; message?: string }) => {
        setInlineAi((prev) => prev ? {
          ...prev,
          generating: false,
          error: err?.response?.data?.detail ?? err?.message ?? 'Generation failed',
        } : prev)
      })
  }

  const { data: tool } = useQuery({
    queryKey: ['tool', toolId],
    queryFn: () => toolsApi.get(orgId!, appId!, toolId!),
    enabled: !!toolId,
  })

  // Hydrate local state on first load
  useEffect(() => {
    if (!tool) return
    setName(tool.name)
    setDescription(tool.description ?? '')
    setCode(tool.code ?? '')
    setSchemaText(tool.input_schema ? JSON.stringify(tool.input_schema, null, 2) : '')
    // Auto-fill the test input from the tool's input_schema so users see a
    // skeleton matching what the tool expects, instead of an empty `{}`.
    // Only overwrites the blank/default state — never clobbers user edits.
    if (tool.input_schema && (testInputText === '' || testInputText === '{}')) {
      const sample = sampleFromSchema(tool.input_schema as JsonSchema)
      setTestInputText(JSON.stringify(sample, null, 2))
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tool])

  // Regenerate the test input from the CURRENT schemaText (which may have
  // been edited since load). Called by the "Sample" button.
  const regenerateTestInputFromSchema = () => {
    if (!schemaText.trim()) {
      setTestInputText('{}')
      setTestInputError(null)
      return
    }
    try {
      const parsed = JSON.parse(schemaText) as JsonSchema
      const sample = sampleFromSchema(parsed)
      setTestInputText(JSON.stringify(sample, null, 2))
      setTestInputError(null)
    } catch (e) {
      setTestInputError(`Schema is not valid JSON: ${(e as Error).message}`)
    }
  }

  const updateMutation = useMutation({
    mutationFn: (data: Parameters<typeof toolsApi.update>[3]) => toolsApi.update(orgId!, appId!, toolId!, data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['tool', toolId] })
      qc.invalidateQueries({ queryKey: ['tools', orgId, appId] })
      setSavedAt(Date.now())
    },
  })

  const testMutation = useMutation({
    mutationFn: (input: Record<string, unknown>) => toolsApi.test(orgId!, appId!, toolId!, input, code, runtimeId),
    onSuccess: (res) => {
      if (res.mode === 'queued' && res.status === 'pending' && res.job_id) {
        // Runtime-dispatched: stash job_id, polling effect will pick it up
        setTestJobId(res.job_id)
        setTestStatus('queued')
        setTestResult(null)
      } else {
        // Synchronous in-process result, or queue rejected (offline runtime)
        setTestStatus('done')
        setTestJobId(null)
        setTestResult({
          result: res.result,
          logs: res.logs,
          error: res.error,
          duration_ms: res.duration_ms,
        })
      }
    },
    onError: (err: { message?: string }) => {
      setTestStatus('done')
      setTestJobId(null)
      setTestResult({ result: null, logs: '', error: err?.message ?? 'Test failed.', duration_ms: 0 })
    },
  })

  // Poll the queued job until it reaches a terminal status. Stops after 60s.
  useEffect(() => {
    if (!testJobId) return
    let cancelled = false
    const startedAt = Date.now()
    const poll = async () => {
      try {
        const job = await toolsApi.getTestJob(testJobId)
        if (cancelled) return
        if (job.status === 'pending' || job.status === 'running') {
          setTestStatus(job.status === 'running' ? 'running' : 'queued')
          if (Date.now() - startedAt > 60_000) {
            setTestStatus('done')
            setTestJobId(null)
            setTestResult({
              result: null,
              logs: '',
              error: 'Timed out waiting for the runtime to claim and execute this test.',
              duration_ms: Date.now() - startedAt,
            })
          }
        } else {
          setTestStatus('done')
          setTestJobId(null)
          setTestResult({
            result: job.result,
            logs: job.logs,
            error: job.error,
            duration_ms: job.duration_ms,
          })
        }
      } catch (e) {
        if (cancelled) return
        setTestStatus('done')
        setTestJobId(null)
        setTestResult({
          result: null,
          logs: '',
          error: (e as Error)?.message ?? 'Polling failed.',
          duration_ms: 0,
        })
      }
    }
    const interval = setInterval(poll, 1500)
    poll()
    return () => { cancelled = true; clearInterval(interval) }
  }, [testJobId])

  const runTest = () => {
    let parsed: Record<string, unknown> = {}
    if (testInputText.trim()) {
      try {
        parsed = JSON.parse(testInputText)
        if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
          throw new Error('Input must be a JSON object.')
        }
        setTestInputError(null)
      } catch (e) {
        setTestInputError((e as Error)?.message ?? 'Invalid JSON.')
        return
      }
    }
    setTestStatus('queued')
    setTestResult(null)
    testMutation.mutate(parsed)
  }

  const isTestBusy = testMutation.isPending || testStatus === 'queued' || testStatus === 'running'

  const handleSave = () => {
    let parsedSchema: Record<string, unknown> | null = null
    if (schemaText.trim()) {
      try {
        parsedSchema = JSON.parse(schemaText)
        setSchemaError(null)
      } catch {
        setSchemaError('Input schema must be valid JSON.')
        return
      }
    }
    updateMutation.mutate({
      name: name.trim() || tool?.name,
      description: description || null,
      code,
      input_schema: parsedSchema,
    })
  }

  const isLight = LIGHT_THEMES.has(resolvedTheme ?? '')
  const justSaved = savedAt && Date.now() - savedAt < 2500
  const isSystem = Boolean(tool?.is_system)

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center gap-3 mb-6">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/tools`)}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <div>
          <h1 className="text-xl font-semibold text-foreground flex items-center gap-2">
            {tool?.name ?? 'Tool Builder'}
            {isSystem && (
              <span className="text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded bg-accent/15 text-accent font-medium">
                System
              </span>
            )}
          </h1>
          {tool?.description && <p className="text-sm text-muted-foreground mt-0.5">{tool.description}</p>}
        </div>
        <Badge variant="secondary" className="ml-2 gap-1.5">
          <Wrench className="h-3 w-3" />
          tool
        </Badge>
        {runtimeId === null && <Badge variant="outline">runtime: auto</Badge>}
        <div className="ml-auto flex items-center gap-2">
          {justSaved && (
            <span className="flex items-center gap-1 text-xs text-success">
              <CheckCircle2 className="h-3.5 w-3.5" />
              Saved
            </span>
          )}
          <button
            onClick={() => setShowSettings((p) => !p)}
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-sm font-medium transition-colors ${
              showSettings ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:text-foreground hover:bg-muted/50'
            }`}
          >
            <Settings2 className="h-3.5 w-3.5" />
            Schema
          </button>
          {!isSystem && (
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

      {/* System-tool banner */}
      {isSystem && (
        <div className="mb-4 rounded-md border border-accent/30 bg-accent/5 px-4 py-2.5 text-xs text-accent">
          This is a platform system tool. Its code, schema, and configuration are managed by Pike
          and cannot be modified — the Python below is read-only.
        </div>
      )}

      <div className={`grid gap-6 flex-1 min-h-0 ${showSettings ? 'grid-cols-[260px_1fr_320px]' : 'grid-cols-[260px_1fr]'}`}>
        {/* Left: meta */}
        <div className="flex flex-col gap-3 overflow-y-auto">
          <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Tool Meta</p>
          <Input label="Name" value={name} disabled={isSystem} onChange={(e) => setName(e.target.value)} />
          <Textarea
            label="Description"
            value={description}
            disabled={isSystem}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="What does this tool do? Agents see this to decide when to call it."
            rows={4}
          />
        </div>

        {/* Center: code editor + test panel */}
        <div className="flex flex-col gap-3 min-h-0">
          <div className="flex items-center justify-between">
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Python Code</p>
            <div className="flex items-center gap-3 text-[11px] text-muted-foreground">
              {!isSystem && aiAvailable && (
                <span className="flex items-center gap-1">
                  <kbd className="px-1 py-0.5 rounded bg-muted/60 border border-border text-[9px]">⌘K</kbd>
                  AI edit
                </span>
              )}
              <span>
                Receives <code className="font-mono">input</code> dict; assign to <code className="font-mono">result</code> to return.
              </span>
            </div>
          </div>
          <div className="min-h-[260px] flex-1 rounded-lg overflow-hidden border border-border bg-surface relative">
            <CodeMirror
              value={code}
              height="100%"
              theme={isLight ? 'light' : dracula}
              onChange={setCode}
              editable={!isSystem}
              readOnly={isSystem}
              extensions={isSystem ? [python()] : [python(), inlineAiExtension]}
              onCreateEditor={(view) => { editorViewRef.current = view }}
              basicSetup={{
                lineNumbers: true,
                highlightActiveLine: !isSystem,
                foldGutter: true,
                indentOnInput: !isSystem,
                bracketMatching: true,
                closeBrackets: !isSystem,
                autocompletion: !isSystem,
              }}
              style={{ height: '100%', fontSize: '13px' }}
            />

            {/* Inline AI prompt — floats over the editor, anchored to the
                current selection. Ctrl/⌘+K opens it. Esc dismisses. */}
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
                    onChange={(e) =>
                      setInlineAi((prev) => prev ? { ...prev, prompt: e.target.value, error: null } : prev)
                    }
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

          {/* Test runner — hidden on system tools (backend returns 403 on /test for is_system=true). */}
          {!isSystem && (
          <div className="rounded-lg border border-border bg-surface p-4 space-y-3 shrink-0">
            <div className="flex items-center justify-between">
              <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Test Tool</p>
              <div className="flex items-center gap-2">
                {testStatus === 'queued' && (
                  <span className="flex items-center gap-1 text-[11px] text-muted-foreground">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    Waiting for runtime…
                  </span>
                )}
                {testStatus === 'running' && (
                  <span className="flex items-center gap-1 text-[11px] text-primary">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    Executing on runtime…
                  </span>
                )}
              </div>
            </div>
            <RuntimePicker
              orgId={orgId}
              value={runtimeId}
              onChange={setRuntimeId}
              label="Run on"
              description="Auto = run in-process on the backend. Pick a runtime to execute this test on that worker."
            />
            <div className="grid grid-cols-2 gap-3">
              <div>
                <div className="flex items-center justify-between mb-1">
                  <p className="text-[11px] text-muted-foreground">Input (JSON)</p>
                  <div className="flex items-center gap-2">
                    <button
                      onClick={regenerateTestInputFromSchema}
                      disabled={!schemaText.trim()}
                      className="flex items-center gap-1 text-[10px] text-muted-foreground hover:text-foreground disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                      title="Generate a sample input matching the tool's input_schema"
                    >
                      <Wand2 className="h-3 w-3" />
                      Sample
                    </button>
                    <button
                      onClick={() => formatJsonText(testInputText, setTestInputText, setTestInputError)}
                      className="flex items-center gap-1 text-[10px] text-muted-foreground hover:text-foreground transition-colors"
                      title="Pretty-print JSON"
                    >
                      <Sparkles className="h-3 w-3" />
                      Format
                    </button>
                  </div>
                </div>
                <div className="h-32 rounded-md border border-border bg-background overflow-hidden">
                  <CodeMirror
                    value={testInputText}
                    height="100%"
                    theme={isLight ? 'light' : dracula}
                    onChange={(v) => { setTestInputText(v); setTestInputError(null) }}
                    extensions={[jsonLang()]}
                    basicSetup={{
                      lineNumbers: true,
                      foldGutter: false,
                      bracketMatching: true,
                      closeBrackets: true,
                      autocompletion: false,
                      highlightActiveLine: true,
                    }}
                    placeholder={'{\n  "query": "abc"\n}'}
                    style={{ height: '100%', fontSize: '12px' }}
                  />
                </div>
                {testInputError && (
                  <p className="text-xs text-destructive mt-1 flex items-center gap-1">
                    <AlertCircle className="h-3 w-3" />
                    {testInputError}
                  </p>
                )}
                <button
                  onClick={runTest}
                  disabled={isTestBusy}
                  className="mt-2 w-full rounded-md bg-primary text-primary-foreground hover:bg-primary/90 disabled:opacity-50 px-3 py-1.5 text-sm font-medium transition-colors flex items-center justify-center gap-1.5"
                >
                  {isTestBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
                  {testStatus === 'queued' ? 'Waiting…' : testStatus === 'running' ? 'Running…' : 'Run Test'}
                </button>
                {runtimeId && (
                  <p className="text-[11px] text-muted-foreground mt-1.5">
                    Will dispatch to the configured runtime.
                  </p>
                )}
                <div className="mt-1.5 text-[11px] text-muted-foreground flex items-start gap-1">
                  <Lock className="h-3 w-3 mt-0.5 shrink-0" />
                  <span>
                    Visible to <code className="font-mono">secrets.get(...)</code>:{' '}
                    {secretNames.length === 0 ? (
                      <span className="italic">none — add one in App Settings → Secrets</span>
                    ) : (
                      <span className="font-mono">{secretNames.join(', ')}</span>
                    )}
                  </span>
                </div>
              </div>
              <div>
                <div className="flex items-center justify-between mb-1">
                  <p className="text-[11px] text-muted-foreground">
                    Output{testResult ? ` · ${testResult.duration_ms}ms` : ''}
                  </p>
                  {testResult && !testResult.error && (
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => setOutputPretty((v) => !v)}
                        className="flex items-center gap-1 text-[10px] text-muted-foreground hover:text-foreground transition-colors"
                        title={outputPretty ? 'Switch to compact JSON' : 'Switch to pretty-printed JSON'}
                      >
                        <Sparkles className="h-3 w-3" />
                        {outputPretty ? 'Compact' : 'Pretty'}
                      </button>
                      <button
                        onClick={copyOutput}
                        className="flex items-center gap-1 text-[10px] text-muted-foreground hover:text-foreground transition-colors"
                        title="Copy output to clipboard"
                      >
                        {outputCopied ? <Check className="h-3 w-3 text-success" /> : <Copy className="h-3 w-3" />}
                        {outputCopied ? 'Copied' : 'Copy'}
                      </button>
                    </div>
                  )}
                </div>
                {testResult?.error ? (
                  <pre className="w-full h-32 rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs font-mono text-destructive overflow-auto whitespace-pre-wrap">
                    {testResult.error}
                  </pre>
                ) : (
                  <div className="h-32 rounded-md border border-border bg-background overflow-hidden">
                    <CodeMirror
                      value={outputText}
                      height="100%"
                      theme={isLight ? 'light' : dracula}
                      editable={false}
                      readOnly
                      extensions={[jsonLang()]}
                      basicSetup={{
                        lineNumbers: true,
                        foldGutter: true,
                        bracketMatching: true,
                        highlightActiveLine: false,
                      }}
                      style={{ height: '100%', fontSize: '12px' }}
                    />
                  </div>
                )}
                {testResult?.logs && (
                  <details className="mt-2 text-xs">
                    <summary className="text-muted-foreground cursor-pointer">stdout ({testResult.logs.length} chars)</summary>
                    <pre className="mt-1 rounded-md bg-background border border-border p-2 font-mono text-[11px] overflow-auto max-h-32 whitespace-pre-wrap">
                      {testResult.logs}
                    </pre>
                  </details>
                )}
              </div>
            </div>
          </div>
          )}
        </div>

        {/* Right: input_schema editor */}
        {showSettings && (
          <div className="flex flex-col gap-3 overflow-y-auto border-l border-border pl-6">
            <div className="flex items-center justify-between">
              <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Input Schema</p>
              {!isSystem && (
                <button
                  onClick={() => formatJsonText(schemaText, setSchemaText, setSchemaError)}
                  className="flex items-center gap-1 text-[10px] text-muted-foreground hover:text-foreground transition-colors"
                  title="Pretty-print JSON"
                >
                  <Sparkles className="h-3 w-3" />
                  Format
                </button>
              )}
            </div>
            <p className="text-[11px] text-muted-foreground">
              JSON Schema describing the inputs an agent must provide. Leave empty if the tool takes no input.
            </p>
            <div className="flex-1 min-h-[260px] rounded-md border border-border bg-surface overflow-hidden">
              <CodeMirror
                value={schemaText}
                height="100%"
                theme={isLight ? 'light' : dracula}
                onChange={(v) => { setSchemaText(v); setSchemaError(null) }}
                editable={!isSystem}
                readOnly={isSystem}
                extensions={[jsonLang()]}
                basicSetup={{
                  lineNumbers: true,
                  foldGutter: true,
                  bracketMatching: true,
                  closeBrackets: !isSystem,
                  autocompletion: !isSystem,
                  highlightActiveLine: !isSystem,
                  indentOnInput: !isSystem,
                }}
                placeholder={'{\n  "type": "object",\n  "properties": {\n    "query": { "type": "string" }\n  },\n  "required": ["query"]\n}'}
                style={{ height: '100%', fontSize: '12px' }}
              />
            </div>
            {schemaError && <p className="text-xs text-destructive">{schemaError}</p>}
          </div>
        )}
      </div>
    </div>
  )
}
