import { useCallback, useState } from 'react'
import { filesApi } from '@/api/files'
import {
  FILE_SIZE_LIMIT_BYTES, FILE_SIZE_LIMIT_LABEL,
  SVG_UPLOAD_LIMIT_BYTES, SVG_UPLOAD_LIMIT_LABEL,
  embedFilename, isStandaloneSvg, unwrapSvgDataUri, rasterToStandaloneSvg,
  buildBlobRef,
} from './fileAttachmentUtils'

export type AttachmentKind = 'file' | 'svg'

function readDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = (e) => resolve(e.target?.result as string)
    r.onerror = () => reject(new Error('Failed to read file.'))
    r.readAsDataURL(file)
  })
}

/** The canonical EMBEDDED cell value — identical to the pre-blob behavior:
 *  `file` columns store `data:...;name=...;base64,...`; `svg` columns store a
 *  raw `<svg>…</svg>` document. */
async function composeEmbedded(file: File, kind: AttachmentKind): Promise<string> {
  const raw = await readDataUrl(file)
  if (kind === 'svg') {
    if (isStandaloneSvg(raw) || file.type === 'image/svg+xml') return unwrapSvgDataUri(raw)
    return await rasterToStandaloneSvg(raw, file.name)
  }
  return embedFilename(raw, file.name)
}

/**
 * Produce the cell value for an uploaded file. In embedded mode this is the
 * inline data-URI / raw SVG (unchanged behavior). In blob mode the file is
 * uploaded and a `pikeblob:` reference is returned. For `svg` blob uploads we
 * compose the same canonical SVG document and upload IT (so the editor can
 * round-trip the raster + markup exactly as before).
 */
export async function uploadAttachment(
  file: File,
  kind: AttachmentKind,
  opts: { appId?: string; useBlob: boolean; onProgress?: (pct: number) => void },
): Promise<string> {
  const limit = kind === 'svg' ? SVG_UPLOAD_LIMIT_BYTES : FILE_SIZE_LIMIT_BYTES
  const label = kind === 'svg' ? SVG_UPLOAD_LIMIT_LABEL : FILE_SIZE_LIMIT_LABEL
  if (file.size > limit) throw new Error(`File too large (max ${label}).`)

  if (!opts.useBlob || !opts.appId) {
    return composeEmbedded(file, kind)
  }

  if (kind === 'svg') {
    const svg = await composeEmbedded(file, 'svg') // raw <svg> document
    const blob = new Blob([svg], { type: 'image/svg+xml' })
    const name = `${(file.name || 'image').replace(/\.[^.]+$/, '')}.svg`
    const resp = await filesApi.upload(opts.appId, blob, { filename: name, isSvg: true, onProgress: opts.onProgress })
    return buildBlobRef(resp)
  }
  const resp = await filesApi.upload(opts.appId, file, { onProgress: opts.onProgress })
  return buildBlobRef(resp)
}

/** Upload an already-composed SVG document (markup-editor save in blob mode). */
export async function uploadSvgText(appId: string, svgDoc: string, name: string): Promise<string> {
  const blob = new Blob([svgDoc], { type: 'image/svg+xml' })
  const fname = `${(name || 'image').replace(/\.[^.]+$/, '')}.svg`
  const resp = await filesApi.upload(appId, blob, { filename: fname, isSvg: true })
  return buildBlobRef(resp)
}

export function useFileUpload(appId: string | undefined) {
  const [uploading, setUploading] = useState(false)
  const [progress, setProgress] = useState(0)
  const [error, setError] = useState<string | null>(null)

  const upload = useCallback(
    async (file: File, kind: AttachmentKind, useBlob: boolean): Promise<string | null> => {
      setUploading(true); setProgress(0); setError(null)
      try {
        return await uploadAttachment(file, kind, { appId, useBlob, onProgress: setProgress })
      } catch (e) {
        setError((e as Error).message || 'Upload failed.')
        return null
      } finally {
        setUploading(false)
      }
    },
    [appId],
  )

  return { upload, uploading, progress, error }
}
