// Mirrors backend/app/schemas/document_template.py::DocumentTemplateResponse
export interface DocumentTemplate {
  id: string
  title: string
  filename: string | null
  ref: string // pikeblob:{attachment_id} — what generate_document stores as template_ref
  attachment_id: string
  created_at: string
}
