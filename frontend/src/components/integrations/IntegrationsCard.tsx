import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Key, Mail, Sparkles, Boxes, Trash2, Cloud } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useForm, useWatch } from 'react-hook-form'

type AiProvider = 'anthropic' | 'azure'

import {
  integrationsApi,
  orgIntegrationsApi,
  type IntegrationType,
  type IntegrationView,
  type UpsertIntegrationPayload,
} from '@/api/integrations'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'

export type IntegrationScope = 'app' | 'org'

interface IntegrationsCardProps {
  scope: IntegrationScope
  scopeId: string
}

const TYPE_META: Record<IntegrationType, { label: string; description: string; Icon: typeof Mail }> = {
  sendgrid: {
    label: 'SendGrid',
    description:
      'Sends transactional emails. Requires an API key plus the sender identity (email + name).',
    Icon: Mail,
  },
  anthropic: {
    label: 'AI Provider',
    description: 'Powers AI agents, AI Chat, and AI App Builder. Use Anthropic (Claude API key) or Azure AI Foundry.',
    Icon: Sparkles,
  },
  azure_openai: {
    label: 'Azure OpenAI (embeddings)',
    description: 'Generates embeddings for the Knowledge Base (RAG) via Azure AI Foundry. Requires an API key, endpoint, embedding deployment, and API version. Can also run Knowledge Base file extraction through Azure Document Intelligence.',
    Icon: Boxes,
  },
  azure_blob: {
    label: 'Azure Blob Storage',
    description: 'Stores file & SVG attachments in blob storage. Requires a connection string and a container name. Columns can then opt into blob storage.',
    Icon: Cloud,
  },
}

// Org scope only supports SendGrid (org-level invite emails).
// App scope supports both keys (workflow emails + AI features).
const ALLOWED_TYPES: Record<IntegrationScope, IntegrationType[]> = {
  app: ['sendgrid', 'anthropic', 'azure_openai', 'azure_blob'],
  org: ['sendgrid'],
}

const SCOPE_COPY: Record<IntegrationScope, { intro: string; sendgridUseCase: string }> = {
  app: {
    intro:
      "Each app uses its own third-party API keys for workflow emails and AI features. Keys are encrypted at rest and never shown again after they're set.",
    sendgridUseCase: 'Used for workflow emails and app-invitation emails sent from this app.',
  },
  org: {
    intro:
      "Org-level integrations power organization-wide flows like org-invitation emails. Keys are encrypted at rest and never shown again after they're set.",
    sendgridUseCase: 'Used for org-invitation emails sent to people you invite to this organization.',
  },
}

function queryKey(scope: IntegrationScope, scopeId: string) {
  return [scope === 'app' ? 'app-integrations' : 'org-integrations', scopeId] as const
}

function apiFor(scope: IntegrationScope) {
  return scope === 'app' ? integrationsApi : orgIntegrationsApi
}

export function IntegrationsCard({ scope, scopeId }: IntegrationsCardProps) {
  const [editing, setEditing] = useState<IntegrationType | null>(null)

  const api = apiFor(scope)
  const { data: integrations = [], isLoading } = useQuery({
    queryKey: queryKey(scope, scopeId),
    queryFn: () => api.list(scopeId),
    enabled: !!scopeId,
  })

  // Filter to types this scope actually supports (defensive — backend already does).
  const visible = integrations.filter((i) => ALLOWED_TYPES[scope].includes(i.integration_type))

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm flex items-center gap-2">
          <Key className="h-4 w-4 text-muted-foreground" />
          Integrations
        </CardTitle>
      </CardHeader>
      <CardContent>
        <p className="text-xs text-muted-foreground mb-4">{SCOPE_COPY[scope].intro}</p>

        {isLoading ? (
          <p className="text-xs text-muted-foreground italic">Loading…</p>
        ) : (
          <div className="space-y-2.5">
            {visible.map((integration) => (
              <IntegrationRow
                key={integration.integration_type}
                scope={scope}
                scopeId={scopeId}
                integration={integration}
                onConfigure={() => setEditing(integration.integration_type)}
              />
            ))}
          </div>
        )}
      </CardContent>

      {editing && (
        <ConfigureIntegrationModal
          scope={scope}
          scopeId={scopeId}
          type={editing}
          existing={integrations.find((i) => i.integration_type === editing) ?? null}
          onClose={() => setEditing(null)}
        />
      )}
    </Card>
  )
}

// ── IntegrationRow ──────────────────────────────────────────────────────────

interface IntegrationRowProps {
  scope: IntegrationScope
  scopeId: string
  integration: IntegrationView
  onConfigure: () => void
}

function IntegrationRow({ scope, scopeId, integration, onConfigure }: IntegrationRowProps) {
  const qc = useQueryClient()
  const meta = TYPE_META[integration.integration_type]
  const { Icon } = meta
  const api = apiFor(scope)

  const removeMutation = useMutation({
    mutationFn: () => api.remove(scopeId, integration.integration_type),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKey(scope, scopeId) }),
  })

  const senderEmail =
    integration.integration_type === 'sendgrid' && integration.metadata?.sender_email
      ? String(integration.metadata.sender_email)
      : null

  // Pick the right description (scope-specific for sendgrid, provider-aware for anthropic).
  let description = integration.integration_type === 'sendgrid' ? SCOPE_COPY[scope].sendgridUseCase : meta.description
  if (integration.integration_type === 'anthropic' && integration.configured) {
    const provider = integration.metadata?.provider
    description = String(provider ?? '').startsWith('azure')
      ? 'AI provider: Azure AI Foundry (deployment: ' + String(integration.metadata?.deployment ?? '—') + ')'
      : 'AI provider: Anthropic (Claude API)'
  }

  return (
    <div className="flex items-start gap-3 p-3 rounded-md border border-border bg-surface/40">
      <div className="h-8 w-8 rounded-md bg-accent/10 flex items-center justify-center shrink-0">
        <Icon className="h-4 w-4 text-accent" />
      </div>
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2">
          <span className="text-sm font-medium text-foreground">{meta.label}</span>
          {integration.configured ? (
            <span className="text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-500 font-medium">
              Configured
            </span>
          ) : (
            <span className="text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded bg-muted text-muted-foreground font-medium">
              Not configured
            </span>
          )}
        </div>
        <p className="text-xs text-muted-foreground mt-0.5">{description}</p>
        {senderEmail && (
          <p className="text-[11px] text-muted-foreground mt-1">
            Sends from <span className="font-mono">{senderEmail}</span>
          </p>
        )}
        {integration.configured && integration.updated_at && (
          <p className="text-[10px] text-muted-foreground/70 mt-1">
            Last updated {new Date(integration.updated_at).toLocaleString()}
          </p>
        )}
      </div>
      <div className="flex items-center gap-1.5 shrink-0">
        <Button size="sm" variant="outline" onClick={onConfigure}>
          {integration.configured ? 'Rotate' : 'Configure'}
        </Button>
        {integration.configured && (
          <Button
            size="icon-sm"
            variant="ghost"
            onClick={() => {
              if (window.confirm(`Remove the ${meta.label} integration?`)) {
                removeMutation.mutate()
              }
            }}
            disabled={removeMutation.isPending}
            aria-label={`Remove ${meta.label} integration`}
          >
            <Trash2 className="h-3.5 w-3.5 text-destructive" />
          </Button>
        )}
      </div>
    </div>
  )
}

// ── ConfigureIntegrationModal ───────────────────────────────────────────────

interface ConfigureIntegrationModalProps {
  scope: IntegrationScope
  scopeId: string
  type: IntegrationType
  existing: IntegrationView | null
  onClose: () => void
}

interface SendgridForm {
  value: string
  sender_email: string
  sender_name: string
}

interface AnthropicForm {
  value: string
}

interface AzureInferenceForm {
  value: string            // Azure API key
  endpoint: string         // https://my-resource.services.ai.azure.com
  deployment: string       // deployment name, sent as the `model` parameter
  api_version: string      // chat-completions route only; Claude ignores it
  deployment_fast: string  // optional cheaper deployment for short helper calls
  // Extra deployments on the same resource, comma-separated. Purely so the App
  // Builder's model picker has something to offer — Foundry has no API that
  // lists a resource's deployments.
  deployments: string
  family: 'claude' | 'openai'
}

interface AzureBlobForm {
  value: string      // connection string
  container: string
}

interface AzureOpenAIForm {
  value: string          // AZURE_OPENAI_API_KEY
  endpoint: string       // AZURE_OPENAI_ENDPOINT
  embedding_model: string // EMBEDDING_MODEL (deployment name)
  api_version: string    // AZURE_OPENAI_API_VERSION
  document_intelligence: boolean // opt KB file extraction into Azure Document Intelligence
}

function ConfigureIntegrationModal({
  scope,
  scopeId,
  type,
  existing,
  onClose,
}: ConfigureIntegrationModalProps) {
  const qc = useQueryClient()
  const meta = TYPE_META[type]
  const isRotate = !!existing?.configured
  const api = apiFor(scope)

  const sendgridForm = useForm<SendgridForm>({
    defaultValues: { value: '', sender_email: '', sender_name: '' },
  })
  const anthropicForm = useForm<AnthropicForm>({ defaultValues: { value: '' } })
  const azureForm = useForm<AzureBlobForm>({ defaultValues: { value: '', container: '' } })
  const azureOpenAIForm = useForm<AzureOpenAIForm>({
    defaultValues: { value: '', endpoint: '', embedding_model: '', api_version: '2023-05-15', document_intelligence: false },
  })
  const azureInferenceForm = useForm<AzureInferenceForm>({
    defaultValues: {
      value: '', endpoint: '', deployment: '', api_version: '2024-02-01',
      deployment_fast: '', deployments: '', family: 'claude',
    },
  })

  // Detect existing provider choice so the toggle defaults correctly on rotate
  const existingProvider: AiProvider =
    type === 'anthropic' && String(existing?.metadata?.provider ?? '').startsWith('azure')
      ? 'azure'
      : 'anthropic'
  const [aiProvider, setAiProvider] = useState<AiProvider>(existingProvider)
  // Drives which endpoint/deployment hints to show and whether an api-version
  // is even applicable — the Claude route has none.
  // `useWatch`, not `watch()` — the latter returns an unmemoizable function
  // and makes React Compiler skip this whole component.
  const isClaudeFamily =
    useWatch({ control: azureInferenceForm.control, name: 'family' }) === 'claude'

  // Pre-populate non-secret metadata from existing config so the user doesn't
  // have to retype it on rotate. The secret value field is always blank — we
  // never echo it back.
  useEffect(() => {
    if (type === 'sendgrid' && existing?.metadata) {
      sendgridForm.reset({
        value: '',
        sender_email: String(existing.metadata.sender_email ?? ''),
        sender_name: String(existing.metadata.sender_name ?? ''),
      })
    }
    if (type === 'azure_blob' && existing?.metadata) {
      azureForm.reset({ value: '', container: String(existing.metadata.container ?? '') })
    }
    if (type === 'azure_openai' && existing?.metadata) {
      azureOpenAIForm.reset({
        value: '',
        endpoint: String(existing.metadata.endpoint ?? ''),
        embedding_model: String(existing.metadata.embedding_model ?? ''),
        api_version: String(existing.metadata.api_version ?? '2023-05-15'),
        document_intelligence: Boolean(existing.metadata.document_intelligence),
      })
    }
    if (type === 'anthropic' && String(existing?.metadata?.provider ?? '').startsWith('azure')) {
      const deployment = String(existing?.metadata?.deployment ?? '')
      azureInferenceForm.reset({
        value: '',
        endpoint: String(existing?.metadata?.endpoint ?? ''),
        deployment,
        api_version: String(existing?.metadata?.api_version ?? '2024-02-01'),
        deployment_fast: String(existing?.metadata?.deployment_fast ?? ''),
        deployments: (Array.isArray(existing?.metadata?.deployments)
          ? existing.metadata.deployments as string[]
          : []).join(', '),
        // Integrations saved before the Claude route existed only recorded
        // 'azure'; the backend infers those from the deployment name, so mirror
        // that inference here rather than showing the wrong family.
        family: existing?.metadata?.provider === 'azure_anthropic'
          || (existing?.metadata?.provider === 'azure' && deployment.toLowerCase().startsWith('claude'))
          ? 'claude'
          : 'openai',
      })
    }
  }, [type, existing, sendgridForm, azureForm, azureOpenAIForm, azureInferenceForm])

  const upsertMutation = useMutation({
    mutationFn: (body: UpsertIntegrationPayload) => api.upsert(scopeId, type, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: queryKey(scope, scopeId) })
      onClose()
    },
  })

  const onSubmitSendgrid = sendgridForm.handleSubmit((data) => {
    upsertMutation.mutate({
      value: data.value,
      metadata: { sender_email: data.sender_email, sender_name: data.sender_name },
    })
  })

  const onSubmitAnthropic = anthropicForm.handleSubmit((data) => {
    upsertMutation.mutate({ value: data.value, metadata: { provider: 'anthropic' } })
  })

  const onSubmitAzureInference = azureInferenceForm.handleSubmit((data) => {
    const extraDeployments = data.deployments
      .split(',')
      .map((d) => d.trim())
      .filter(Boolean)
    upsertMutation.mutate({
      value: data.value,
      metadata: {
        provider: data.family === 'claude' ? 'azure_anthropic' : 'azure',
        endpoint: data.endpoint.trim(),
        deployment: data.deployment.trim(),
        // Only the chat-completions route takes an api-version; Claude carries
        // its version in a header the SDK sets.
        ...(data.family === 'claude' ? {} : { api_version: data.api_version.trim() }),
        // Omitted entirely when blank so the backend falls back to `deployment`.
        ...(data.deployment_fast.trim() ? { deployment_fast: data.deployment_fast.trim() } : {}),
        // Same omit-when-blank contract: an absent key leaves the picker with
        // just the two deployments above.
        ...(extraDeployments.length ? { deployments: extraDeployments } : {}),
      },
    })
  })

  const onSubmitAzure = azureForm.handleSubmit((data) => {
    upsertMutation.mutate({ value: data.value, metadata: { container: data.container } })
  })

  const onSubmitAzureOpenAI = azureOpenAIForm.handleSubmit((data) => {
    const diEndpoint = existing?.metadata?.document_intelligence_endpoint
    upsertMutation.mutate({
      value: data.value,
      metadata: {
        endpoint: data.endpoint.trim(),
        embedding_model: data.embedding_model.trim(),
        api_version: data.api_version.trim(),
        document_intelligence: data.document_intelligence,
        ...(diEndpoint ? { document_intelligence_endpoint: String(diEndpoint) } : {}),
      },
    })
  })

  const errMessage = (upsertMutation.error as Error | undefined)?.message ?? null
  const description =
    type === 'sendgrid' ? SCOPE_COPY[scope].sendgridUseCase : meta.description

  return (
    <Modal
      open
      onClose={onClose}
      title={`${isRotate ? 'Rotate' : 'Configure'} ${meta.label}`}
      description={description}
      size="md"
    >
      {type === 'sendgrid' ? (
        <form onSubmit={onSubmitSendgrid} className="space-y-4">
          <Input
            label="API key"
            type="password"
            placeholder={isRotate ? 'Paste new key (existing one will be replaced)' : 'SG.…'}
            autoComplete="off"
            required
            {...sendgridForm.register('value', { required: true, minLength: 1 })}
          />
          <Input
            label="Sender email"
            type="email"
            placeholder="ops@yourdomain.com"
            required
            hint="Must be a verified sender in your SendGrid account."
            {...sendgridForm.register('sender_email', { required: true })}
          />
          <Input
            label="Sender name"
            placeholder="Your Team"
            required
            {...sendgridForm.register('sender_name', { required: true })}
          />
          {errMessage && <p className="text-xs text-destructive">{errMessage}</p>}
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" isLoading={upsertMutation.isPending}>
              {isRotate ? 'Rotate key' : 'Save'}
            </Button>
          </div>
        </form>
      ) : type === 'azure_blob' ? (
        <form onSubmit={onSubmitAzure} className="space-y-4">
          <Input
            label="Connection string"
            type="password"
            placeholder={isRotate ? 'Paste new connection string (existing one will be replaced)' : 'DefaultEndpointsProtocol=https;AccountName=…;AccountKey=…'}
            autoComplete="off"
            required
            hint="Found under Storage account → Access keys. An AccountKey is needed to mint short-lived display URLs."
            {...azureForm.register('value', { required: true, minLength: 1 })}
          />
          <Input
            label="Container name"
            placeholder="attachments"
            required
            hint="The blob container files are uploaded to (must already exist)."
            {...azureForm.register('container', { required: true })}
          />
          {errMessage && <p className="text-xs text-destructive">{errMessage}</p>}
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" isLoading={upsertMutation.isPending}>
              {isRotate ? 'Save changes' : 'Save'}
            </Button>
          </div>
        </form>
      ) : type === 'azure_openai' ? (
        <form onSubmit={onSubmitAzureOpenAI} className="space-y-4">
          <Input
            label="API key (AZURE_OPENAI_API_KEY)"
            type="password"
            placeholder={isRotate ? 'Paste new key (existing one will be replaced)' : 'Your Azure OpenAI key'}
            autoComplete="off"
            required
            {...azureOpenAIForm.register('value', { required: true, minLength: 1 })}
          />
          <Input
            label="Endpoint (AZURE_OPENAI_ENDPOINT)"
            placeholder="https://my-resource.openai.azure.com"
            required
            hint="Your Azure AI Foundry / Azure OpenAI resource endpoint (no trailing path)."
            {...azureOpenAIForm.register('endpoint', { required: true })}
          />
          <Input
            label="Embedding model (EMBEDDING_MODEL)"
            placeholder="Your Azure embeddings deployment name"
            required
            hint="The name of your embeddings deployment in Azure (must return 1536-dim vectors)."
            {...azureOpenAIForm.register('embedding_model', { required: true })}
          />
          <Input
            label="API version (AZURE_OPENAI_API_VERSION)"
            placeholder="2023-05-15"
            required
            {...azureOpenAIForm.register('api_version', { required: true })}
          />
          <label className="flex items-start gap-2 text-sm text-foreground cursor-pointer">
            <input
              type="checkbox"
              className="h-4 w-4 rounded accent-primary mt-0.5 shrink-0"
              {...azureOpenAIForm.register('document_intelligence')}
            />
            <span>
              Use Azure Document Intelligence for Knowledge Base file extraction
              <span className="block text-xs text-muted-foreground mt-0.5">
                Extracts text from PDFs (incl. scans), images, and Office docs on this same
                resource. Unsupported types (CSV, TXT, MD) keep the built-in parsers.
              </span>
            </span>
          </label>
          {errMessage && <p className="text-xs text-destructive">{errMessage}</p>}
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" isLoading={upsertMutation.isPending}>
              {isRotate ? 'Save changes' : 'Save'}
            </Button>
          </div>
        </form>
      ) : (
        <div className="space-y-4">
          {/* Provider toggle */}
          <div className="flex items-center gap-3 p-1 rounded-lg bg-surface border border-border">
            <button
              type="button"
              onClick={() => setAiProvider('anthropic')}
              className={`flex-1 py-1.5 rounded-md text-sm font-medium transition-colors ${
                aiProvider === 'anthropic'
                  ? 'bg-accent text-white'
                  : 'text-muted-foreground hover:text-foreground'
              }`}
            >
              Anthropic
            </button>
            <button
              type="button"
              onClick={() => setAiProvider('azure')}
              className={`flex-1 py-1.5 rounded-md text-sm font-medium transition-colors ${
                aiProvider === 'azure'
                  ? 'bg-accent text-white'
                  : 'text-muted-foreground hover:text-foreground'
              }`}
            >
              Azure AI Foundry
            </button>
          </div>

          {aiProvider === 'anthropic' ? (
            <form onSubmit={onSubmitAnthropic} className="space-y-4">
              <Input
                label="Anthropic API key"
                type="password"
                placeholder={isRotate ? 'Paste new key (existing one will be replaced)' : 'sk-ant-…'}
                autoComplete="off"
                required
                hint="Your Claude API key from console.anthropic.com."
                {...anthropicForm.register('value', { required: true, minLength: 1 })}
              />
              {errMessage && <p className="text-xs text-destructive">{errMessage}</p>}
              <div className="flex justify-end gap-2 pt-2">
                <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
                <Button type="submit" isLoading={upsertMutation.isPending}>
                  {isRotate ? 'Rotate key' : 'Save'}
                </Button>
              </div>
            </form>
          ) : (
            <form onSubmit={onSubmitAzureInference} className="space-y-4">
              <Input
                label="Azure API key"
                type="password"
                placeholder={isRotate ? 'Paste new key (existing one will be replaced)' : 'Your Azure AI Foundry API key'}
                autoComplete="off"
                required
                hint="Found in Azure AI Foundry → Project → Keys and Endpoint."
                {...azureInferenceForm.register('value', { required: true, minLength: 1 })}
              />
              {/* A Foundry resource serves Claude and OpenAI-family deployments
                  on different routes with different wire protocols, and both
                  answer a request on the wrong route with an identical 404. The
                  user knows which they deployed; nothing in the config reliably
                  reveals it, since deployment names are free-form. */}
              <div>
                <label className="block text-sm font-medium mb-1.5">Model family</label>
                <select
                  className="w-full h-9 rounded-md border border-input bg-background px-3 text-sm"
                  {...azureInferenceForm.register('family')}
                >
                  <option value="claude">Claude (Anthropic models in Foundry)</option>
                  <option value="openai">OpenAI, Llama, Mistral, Grok, Phi…</option>
                </select>
                <p className="mt-1 text-xs text-muted-foreground">
                  {isClaudeFamily
                    ? 'Calls {endpoint}/anthropic/v1/messages.'
                    : 'Calls {endpoint}/openai/deployments/{deployment}/chat/completions.'}
                </p>
              </div>
              <Input
                label="Endpoint"
                placeholder={isClaudeFamily
                  ? 'https://my-resource.services.ai.azure.com'
                  : 'https://my-resource.openai.azure.com'}
                required
                hint="Your Foundry resource endpoint, with no trailing path."
                {...azureInferenceForm.register('endpoint', { required: true })}
              />
              <Input
                label="Deployment name"
                placeholder={isClaudeFamily ? 'claude-opus-5' : 'gpt-4o'}
                required
                hint="The deployment name from Foundry → Build → Models, sent as the `model` parameter. Defaults to the model id unless you renamed it."
                {...azureInferenceForm.register('deployment', { required: true })}
              />
              {!isClaudeFamily && (
                <Input
                  label="API version"
                  placeholder="2024-02-01"
                  required
                  {...azureInferenceForm.register('api_version', { required: true })}
                />
              )}
              <Input
                label="Fast deployment (optional)"
                placeholder={isClaudeFamily ? 'claude-haiku-4-5' : 'gpt-4o-mini'}
                hint="A cheaper deployment for short helper calls — formulas, SQL, titles, voice fill. Falls back to the deployment above."
                {...azureInferenceForm.register('deployment_fast')}
              />
              <Input
                label="Other deployments (optional)"
                placeholder={isClaudeFamily
                  ? 'claude-sonnet-5, claude-haiku-4-5'
                  : 'gpt-4o-mini, gpt-4.1'}
                hint="Comma-separated. These appear in the App Builder's model picker alongside the two above — Foundry offers no way to list a resource's deployments, so they have to be named here."
                {...azureInferenceForm.register('deployments')}
              />
              {errMessage && <p className="text-xs text-destructive">{errMessage}</p>}
              <div className="flex justify-end gap-2 pt-2">
                <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
                <Button type="submit" isLoading={upsertMutation.isPending}>
                  {isRotate ? 'Save changes' : 'Save'}
                </Button>
              </div>
            </form>
          )}
        </div>
      )}
    </Modal>
  )
}
