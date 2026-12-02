export interface KnowledgeBase {
  id: string
  app_id: string
  name: string
  description: string | null
  // 'templates' = the app's document-template bank (generate_document);
  // null = ordinary RAG knowledge base.
  purpose: string | null
  embedding_provider: string
  embedding_model: string
  embedding_dim: number
  document_count: number
  created_at: string
  updated_at: string
}

export type KbDocumentStatus = 'pending' | 'processing' | 'ready' | 'failed'

export interface KbDocument {
  id: string
  knowledge_base_id: string
  title: string
  source_type: 'text' | 'file'
  source_filename: string | null
  mime_type: string | null
  status: KbDocumentStatus
  error: string | null
  char_count: number
  chunk_count: number
  source_attachment_id: string | null
  chunking: 'auto' | 'external'
  created_at: string
  updated_at: string
}

export interface KbSearchResult {
  content: string
  score: number
  source_title: string
  document_id: string
  knowledge_base_id: string
  chunk_index: number
  // Docling chunk meta (headings, page provenance) for externally-chunked
  // docs; null for legacy char-chunked rows.
  metadata: Record<string, unknown> | null
}
