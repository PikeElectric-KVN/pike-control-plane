import { apiClient } from './client'

export type IntegrationType = 'sendgrid' | 'anthropic' | 'azure_openai' | 'azure_blob'

export interface IntegrationView {
  integration_type: IntegrationType
  configured: boolean
  metadata: Record<string, unknown> | null
  created_at: string | null
  updated_at: string | null
}

export interface SendgridMetadata {
  sender_email: string
  sender_name: string
}

export interface AzureOpenAIMetadata {
  endpoint: string
  embedding_model: string
  api_version: string
  document_intelligence?: boolean
  document_intelligence_endpoint?: string
}

/** The `anthropic` integration when it points at Azure AI Foundry. `provider`
 *  picks the route: 'azure_anthropic' is the Claude Messages API, 'azure' the
 *  OpenAI chat-completions one (the only flavour that takes an api_version). */
export interface AzureInferenceMetadata {
  provider: 'azure' | 'azure_anthropic'
  endpoint: string
  deployment: string
  api_version?: string
  deployment_fast?: string
  /** Extra deployment names, offered in the App Builder's model picker. */
  deployments?: string[]
}

export interface UpsertIntegrationPayload {
  value: string
  metadata?:
    | SendgridMetadata
    | AzureOpenAIMetadata
    | AzureInferenceMetadata
    | Record<string, string>
}

// Per-app keys: SendGrid (workflow emails + app invites) + Anthropic (AI features)
export const integrationsApi = {
  list: (appId: string): Promise<IntegrationView[]> =>
    apiClient.get(`/apps/${appId}/integrations`).then((r) => r.data),

  get: (appId: string, type: IntegrationType): Promise<IntegrationView> =>
    apiClient.get(`/apps/${appId}/integrations/${type}`).then((r) => r.data),

  upsert: (appId: string, type: IntegrationType, body: UpsertIntegrationPayload): Promise<IntegrationView> =>
    apiClient.put(`/apps/${appId}/integrations/${type}`, body).then((r) => r.data),

  remove: (appId: string, type: IntegrationType): Promise<void> =>
    apiClient.delete(`/apps/${appId}/integrations/${type}`).then(() => {}),
}

// Per-org keys: SendGrid only (used for org-level invitation emails)
export const orgIntegrationsApi = {
  list: (orgId: string): Promise<IntegrationView[]> =>
    apiClient.get(`/orgs/${orgId}/integrations`).then((r) => r.data),

  get: (orgId: string, type: IntegrationType): Promise<IntegrationView> =>
    apiClient.get(`/orgs/${orgId}/integrations/${type}`).then((r) => r.data),

  upsert: (orgId: string, type: IntegrationType, body: UpsertIntegrationPayload): Promise<IntegrationView> =>
    apiClient.put(`/orgs/${orgId}/integrations/${type}`, body).then((r) => r.data),

  remove: (orgId: string, type: IntegrationType): Promise<void> =>
    apiClient.delete(`/orgs/${orgId}/integrations/${type}`).then(() => {}),
}
