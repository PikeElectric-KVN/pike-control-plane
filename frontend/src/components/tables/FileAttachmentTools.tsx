import { useEffect, useRef, useState, useCallback } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import {
  X, Pencil, MousePointer, MousePointer2, Square, ArrowUpRight, Type as TypeIcon, Undo2, Download,
  ZoomIn, ZoomOut, Maximize2, Trash2, Hand, Star, Paperclip, Upload,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/utils/cn'
import {
  FILE_SIZE_LIMIT_BYTES,
  SVG_UPLOAD_LIMIT_BYTES,
  SVG_UPLOAD_LIMIT_LABEL,
  embedFilename,
  extractFilename,
  isImageSrc,
  isPdfSrc,
  isDocxSrc,
  getDisplayableSrc,
  safeDownloadHref,
  isSidecar,
  unwrapSidecar,
  wrapSidecar,
  shapesToSvg,
  svgToShapes,
  starPoints,
  isStandaloneSvg,
  wrapAsStandaloneSvg,
  svgValueToDisplayUri,
  extractOriginalFromSvg,
  unwrapSvgDataUri,
  rasterToStandaloneSvg,
  isBlobRef,
  isBlobSvg,
  parseBlobRef,
  type Shape,
} from './fileAttachmentUtils'
import { useAttachmentAppId } from './AttachmentContext'
import { AttachmentImage } from './AttachmentImage'
import { DocxPreview } from './DocxPreview'
import { useFileUrl, fetchBlobText } from './useFileUrl'
import { filesApi } from '@/api/files'
import { uploadAttachment, uploadSvgText } from './useFileUpload'

// Convert the raw SVG string from a sidecar into a downloadable data URI.
// UTF-8-safe so non-ASCII text shapes encode correctly. `image/svg+xml` so
// the resulting file opens in browsers, Inkscape, Figma, etc. directly.
function buildSvgDownloadHref(svg: string): string {
  return _toDataUri(svg, 'image/svg+xml')
}

// Build a downloadable data URI containing the literal field value — every
// byte stored on the record's column, no transformation. Useful for backups,
// pasting back into another record, or inspecting the sidecar JSON wrapper
// in a text editor. Served as text/plain so browsers won't try to interpret
// the (often very long) data URI string.
function buildRawDownloadHref(raw: string): string {
  return _toDataUri(raw, 'text/plain;charset=utf-8')
}

function _toDataUri(text: string, mime: string): string {
  const bytes = new TextEncoder().encode(text)
  let bin = ''
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i])
  return `data:${mime};base64,${btoa(bin)}`
}

// ── File Preview Modal ────────────────────────────────────────────────────────

interface FilePreviewModalProps {
  open: boolean
  src: string
  fileName?: string
  appId?: string
  onClose: () => void
  /** Authenticated same-origin byte source for renderers that must fetch()
   *  the file (docx). Callers whose src is a cross-origin SAS URL (e.g. the
   *  KB page) supply this; blob refs default to the attachment content proxy. */
  fetchBytes?: () => Promise<Blob>
}

export function FilePreviewModal({ open, src, fileName, appId, onClose, fetchBytes }: FilePreviewModalProps) {
  const name = fileName ?? extractFilename(src)
  const isBlob = isBlobRef(src)
  const blobResolved = useFileUrl(appId, src)
  // Sidecar URIs are JSON wrappers — they aren't displayable directly, so
  // unwrap to the cached rendered PNG for every img/iframe/anchor usage.
  // For SVG-column values, prefer the on-the-fly display URI so raw
  // `<svg>…</svg>` XML renders as an inline image. Blob refs resolve to a
  // signed URL. `getDisplayableSrc` covers everything else (legacy sidecars).
  const displaySrc = isBlob
    ? blobResolved.url
    : isStandaloneSvg(src)
      ? svgValueToDisplayUri(src)
      : getDisplayableSrc(src)
  const isImage = isBlob ? isImageSrc(src) : (isImageSrc(displaySrc) || isImageSrc(src))
  const isPdf = isBlob ? isPdfSrc(src) : isPdfSrc(displaySrc)
  const isDocx = isBlob ? isDocxSrc(src) : isDocxSrc(displaySrc)
  const isHttp = displaySrc.startsWith('http://') || displaySrc.startsWith('https://')
  // Byte source for the docx renderer: caller-supplied fetcher, else the
  // same-origin attachment content proxy for blob refs. Without one the
  // renderer falls back to fetch(displaySrc), which only works same-origin
  // (data:/object URLs) — a cross-origin SAS URL would be CORS-blocked.
  const blobId = isBlob ? parseBlobRef(src)?.id : undefined
  const docxFetchBytes = fetchBytes ??
    (isDocx && appId && blobId ? () => filesApi.getContent(appId, blobId) : undefined)

  // ── Zoom controls (images only) ─────────────────────────────────────────
  // Same model as the markup editor: `zoom` is a multiplier on top of the
  // auto "fit to container" baseline (fitScale). `zoom = 1` means "fit to
  // container"; >1 zooms in; <1 zooms further out. Floor at 5% so very
  // large field photos can still be made small enough to take in at once.
  const [zoom, setZoom] = useState(1)
  const [imgNatural, setImgNatural] = useState({ w: 0, h: 0 })
  const [containerSize, setContainerSize] = useState({ w: 0, h: 0 })
  // State-based ref so dependent effects (ResizeObserver, wheel listener)
  // re-run the moment the DOM element actually attaches — a plain useRef
  // here was racing the Radix Portal mount and the wheel listener was
  // sometimes attached to a null element (i.e. not at all).
  const [containerEl, setContainerEl] = useState<HTMLDivElement | null>(null)

  // Reset zoom when the src changes (otherwise reopening on a different
  // record would keep the last preview's zoom level).
  useEffect(() => { setZoom(1) }, [src])

  // Measure container so we know what "fit to container" means.
  useEffect(() => {
    if (!containerEl) return
    const update = () => {
      const r = containerEl.getBoundingClientRect()
      setContainerSize({ w: r.width, h: r.height })
    }
    update()
    const ro = new ResizeObserver(update)
    ro.observe(containerEl)
    return () => ro.disconnect()
  }, [containerEl])

  const fitScale = (() => {
    if (imgNatural.w === 0 || imgNatural.h === 0) return 1
    if (containerSize.w === 0 || containerSize.h === 0) return 1
    const padding = 32
    const availW = Math.max(1, containerSize.w - padding)
    const availH = Math.max(1, containerSize.h - padding)
    const s = Math.min(availW / imgNatural.w, availH / imgNatural.h)
    return Math.min(s, 1)  // never upscale tiny images by default
  })()
  const PREVIEW_ZOOM_MIN = 0.05
  const PREVIEW_ZOOM_MAX = 8
  const PREVIEW_ZOOM_STEP = 0.1
  const clampZoom = (z: number) =>
    Math.max(PREVIEW_ZOOM_MIN, Math.min(PREVIEW_ZOOM_MAX, z))
  const zoomIn = () => setZoom((z) => clampZoom(z + PREVIEW_ZOOM_STEP))
  const zoomOut = () => setZoom((z) => clampZoom(z - PREVIEW_ZOOM_STEP))
  const resetZoom = () => setZoom(1)
  const displayScale = fitScale * zoom
  const displayW = imgNatural.w * displayScale
  const displayH = imgNatural.h * displayScale

  // Ctrl/⌘+wheel zooms; plain wheel scrolls the container. React's synthetic
  // onWheel is registered passively, so attach a native non-passive handler
  // to actually preventDefault on the browser's page-zoom on Ctrl+wheel.
  useEffect(() => {
    if (!containerEl || !isImage) return
    const handler = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return
      e.preventDefault()
      const direction = e.deltaY > 0 ? -1 : 1
      setZoom((z) => clampZoom(z + direction * PREVIEW_ZOOM_STEP))
    }
    containerEl.addEventListener('wheel', handler, { passive: false })
    return () => containerEl.removeEventListener('wheel', handler)
  }, [containerEl, isImage])

  // ── Pan (drag-to-scroll) — always-on for the viewer ──────────────────────
  // When the image is bigger than the viewport (any non-trivial zoom level),
  // a click-and-drag anywhere on the image scrolls the container. This is
  // the "click-and-drag-to-pan" pattern every image viewer uses (Google
  // Photos, native Preview.app, Lightbox UIs). No tool to select — it's
  // just how the viewer works. Cursor flips grab → grabbing on press.
  const [panning, setPanning] = useState(false)
  useEffect(() => {
    if (!containerEl || !isImage) return
    let startX = 0, startY = 0, startScrollLeft = 0, startScrollTop = 0
    let active = false
    const onPointerDown = (e: PointerEvent) => {
      // Only respond to primary button; let scrollbar / button clicks pass.
      if (e.button !== 0) return
      const target = e.target as HTMLElement | null
      if (target && (target.tagName === 'BUTTON' || target.tagName === 'A')) return
      active = true
      startX = e.clientX
      startY = e.clientY
      startScrollLeft = containerEl.scrollLeft
      startScrollTop = containerEl.scrollTop
      setPanning(true)
      containerEl.setPointerCapture?.(e.pointerId)
    }
    const onPointerMove = (e: PointerEvent) => {
      if (!active) return
      containerEl.scrollLeft = startScrollLeft - (e.clientX - startX)
      containerEl.scrollTop = startScrollTop - (e.clientY - startY)
    }
    const onPointerUp = () => {
      if (!active) return
      active = false
      setPanning(false)
    }
    containerEl.addEventListener('pointerdown', onPointerDown)
    containerEl.addEventListener('pointermove', onPointerMove)
    containerEl.addEventListener('pointerup', onPointerUp)
    containerEl.addEventListener('pointercancel', onPointerUp)
    return () => {
      containerEl.removeEventListener('pointerdown', onPointerDown)
      containerEl.removeEventListener('pointermove', onPointerMove)
      containerEl.removeEventListener('pointerup', onPointerUp)
      containerEl.removeEventListener('pointercancel', onPointerUp)
    }
  }, [containerEl, isImage])

  // If this is a sidecar image, expose a second download for the raw SVG
  // markings — exactly as they're stored on the record. Lets users round-
  // trip the markings through external SVG tools (Inkscape, Figma, etc.)
  // for further edits without losing the vector data to a rasterised PNG.
  const sidecar = isSidecar(src) ? unwrapSidecar(src) : null
  const svgMarkings = sidecar?.svg ?? null
  const svgHref = svgMarkings ? buildSvgDownloadHref(svgMarkings) : null
  const svgName = name.replace(/\.[^.]+$/, '') + '.svg'

  // Raw download — the exact field value from the DB. Three shapes:
  //   - sidecar / plain data URI: the full data: string (mostly base64)
  //   - raw SVG (svg column, canonical form): the `<svg>…</svg>` XML
  //   - http(s) URL: skip (nothing to download for the value itself)
  // Served as text/plain so the browser saves it as a text file rather
  // than trying to render or otherwise interpret it.
  const isRawSvg = !!src && src.trimStart().startsWith('<svg')
  const rawAvailable = !!src && (src.startsWith('data:') || isRawSvg)
  const rawHref = rawAvailable ? buildRawDownloadHref(src) : null
  const rawName = name.replace(/\.[^.]+$/, '') + (isRawSvg ? '.svg.txt' : '.b64.txt')

  // Standalone-SVG values (the `svg` column) are themselves a single .svg
  // file — image + markings together. Field value may be raw `<svg>…</svg>`
  // XML (canonical) or a `data:image/svg+xml;…` URI (legacy/external).
  // For display we always pass through `svgValueToDisplayUri` so `<img>` and
  // `<a href>` render correctly. For download we want the BROWSER to save
  // the decoded SVG with a `.svg` extension, which works for both forms.
  const isSvgValue = isStandaloneSvg(src)
  const svgFileName = isSvgValue
    ? (name.match(/\.svg$/i) ? name : name.replace(/\.[^.]+$/, '') + '.svg')
    : null

  return (
    <Dialog.Root open={open} onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm data-[state=open]:animate-fade-in" />
        <Dialog.Content
          aria-describedby={undefined}
          className="fixed left-1/2 top-1/2 z-50 w-[92vw] h-[88vh] -translate-x-1/2 -translate-y-1/2 rounded-lg border border-border bg-card shadow-xl flex flex-col"
        >
          <div className="flex items-center gap-2 p-3 border-b border-border shrink-0">
            <Dialog.Title className="text-sm font-medium text-foreground truncate flex-1" title={name}>{name}</Dialog.Title>
            {svgHref && (
              <a
                href={svgHref}
                download={svgName}
                className="flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground rounded px-1.5 py-1 hover:bg-muted/40"
                title="Download just the SVG markings — exactly as stored on the record. Re-importable for further edits."
              >
                <Download className="h-3.5 w-3.5" />
                SVG
              </a>
            )}
            {rawHref && (
              <a
                href={rawHref}
                download={rawName}
                className="flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground rounded px-1.5 py-1 hover:bg-muted/40"
                title="Download the raw field value as stored in the database (base64 data URI). Backup / restore friendly."
              >
                <Download className="h-3.5 w-3.5" />
                Raw
              </a>
            )}
            {/* Only shown where the preview itself lacks a download control:
                images/SVGs (plain <img>) and docx (custom renderer). PDFs use
                Chromium's built-in viewer, which has its own toolbar; other
                types get a download link in the fallback body below. */}
            {(isImage || isSvgValue || isDocx) && (
              <a
                href={safeDownloadHref(displaySrc)}
                download={
                  displaySrc.startsWith('data:')
                    ? (isSvgValue ? svgFileName ?? name : name)
                    : undefined
                }
                target={isHttp ? '_blank' : undefined}
                rel="noreferrer"
                className="flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground rounded px-1.5 py-1 hover:bg-muted/40"
                title={
                  isSvgValue
                    ? 'Download the SVG file (image + markings, one self-contained file)'
                    : isImage
                      ? 'Download the image (flat PNG with markings baked in)'
                      : 'Download the file'
                }
              >
                <Download className="h-3.5 w-3.5" />
                {isSvgValue ? 'SVG file' : isImage ? 'Image' : 'Download'}
              </a>
            )}
            {isImage && imgNatural.w > 0 && (
              <div className="flex items-center gap-0.5" title="Ctrl/Cmd + scroll to zoom">
                <button
                  onClick={zoomOut}
                  disabled={zoom <= PREVIEW_ZOOM_MIN}
                  className="p-1 rounded text-foreground hover:bg-muted/40 disabled:opacity-40 disabled:hover:bg-transparent"
                  title="Zoom out"
                >
                  <ZoomOut className="h-3.5 w-3.5" />
                </button>
                <button
                  onClick={resetZoom}
                  className="px-1.5 py-0.5 rounded text-[11px] text-foreground hover:bg-muted/40 min-w-[3rem] tabular-nums"
                  title="Reset to fit"
                >
                  {Math.round(displayScale * 100)}%
                </button>
                <button
                  onClick={zoomIn}
                  disabled={zoom >= PREVIEW_ZOOM_MAX}
                  className="p-1 rounded text-foreground hover:bg-muted/40 disabled:opacity-40 disabled:hover:bg-transparent"
                  title="Zoom in"
                >
                  <ZoomIn className="h-3.5 w-3.5" />
                </button>
                <button
                  onClick={resetZoom}
                  disabled={zoom === 1}
                  className="p-1 rounded text-foreground hover:bg-muted/40 disabled:opacity-40 disabled:hover:bg-transparent"
                  title="Fit to screen"
                >
                  <Maximize2 className="h-3.5 w-3.5" />
                </button>
              </div>
            )}
            <Button variant="ghost" size="icon-sm" onClick={onClose}>
              <X className="h-4 w-4" />
            </Button>
          </div>
          {/* Same two-layer scroll pattern as the editor: outer scrolls,
              inner centers when image fits, expands to image size when
              zoomed in so scrollbars reach all four edges. Drag anywhere
              on the image to pan when zoomed in (handler in the pan
              useEffect above). */}
          <div
            ref={setContainerEl}
            className={cn(
              'flex-1 overflow-auto bg-black/40 p-4',
              isImage && (panning ? 'cursor-grabbing' : 'cursor-grab'),
            )}
          >
            <div className="min-w-full min-h-full flex items-center justify-center">
              {isImage ? (
                <img
                  src={displaySrc}
                  alt={name}
                  draggable={false}
                  onLoad={(e) => {
                    const el = e.currentTarget
                    setImgNatural({ w: el.naturalWidth, h: el.naturalHeight })
                  }}
                  style={{
                    width: displayW > 0 ? `${displayW}px` : undefined,
                    height: displayH > 0 ? `${displayH}px` : undefined,
                    maxWidth: displayW > 0 ? 'none' : '100%',
                    maxHeight: displayH > 0 ? 'none' : '100%',
                    userSelect: 'none',
                  }}
                  className="bg-white shadow-lg select-none"
                />
              ) : isPdf ? (
                <iframe src={safeDownloadHref(displaySrc)} title={name} className="w-full h-full min-h-[80vh] bg-white" />
              ) : isDocx ? (
                <DocxPreview src={displaySrc} name={name} fetchBytes={docxFetchBytes} />
              ) : (
                <div className="text-center text-muted-foreground">
                  <p className="mb-3">Preview is not available for this file type.</p>
                  <a
                    href={safeDownloadHref(displaySrc)}
                    download={displaySrc.startsWith('data:') ? name : undefined}
                    target={isHttp ? '_blank' : undefined}
                    rel="noreferrer"
                    className="inline-flex items-center gap-1.5 text-primary hover:underline"
                  >
                    <Download className="h-4 w-4" /> Download {name}
                  </a>
                </div>
              )}
            </div>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

// ── Image Markup Editor ───────────────────────────────────────────────────────

type Tool = 'pen' | 'arrow' | 'rect' | 'text' | 'star' | 'select' | 'pan'

// Default green for the star tool — matches the green entry in COLORS so
// the palette swatch stays in sync when the tool auto-picks it.
const STAR_DEFAULT_COLOR = '#10b981'

interface ImageMarkupEditorProps {
  open: boolean
  src: string
  fileName?: string
  onSave: (newDataUri: string) => void
  onClose: () => void
  /** Output format on save:
   *  - 'sidecar' (default, legacy): `data:application/x-pike-image+json;…`
   *    with original + svg + rendered fields. Used by the `file` column.
   *  - 'svg': a self-contained `data:image/svg+xml;…` value with the image
   *    embedded as an `<image>` element and the markings as shape elements.
   *    The native format for the `svg` column. Browser-renderable directly.
   *  When undefined, the editor infers from `src` (svg in, svg out). */
  format?: 'sidecar' | 'svg'
}

const COLORS = ['#ef4444', '#f59e0b', '#10b981', '#3b82f6', '#8b5cf6', '#ffffff', '#000000']

// Pure draw of one shape onto an existing canvas context.
function drawShape(ctx: CanvasRenderingContext2D, s: Shape) {
  ctx.lineCap = 'round'
  ctx.lineJoin = 'round'
  if (s.type === 'pen') {
    if (s.points.length < 2) return
    ctx.strokeStyle = s.color
    ctx.lineWidth = s.width
    ctx.beginPath()
    ctx.moveTo(s.points[0][0], s.points[0][1])
    for (let i = 1; i < s.points.length; i++) ctx.lineTo(s.points[i][0], s.points[i][1])
    ctx.stroke()
  } else if (s.type === 'rect') {
    ctx.strokeStyle = s.color
    ctx.lineWidth = s.width
    ctx.strokeRect(s.x, s.y, s.w, s.h)
  } else if (s.type === 'arrow') {
    ctx.strokeStyle = s.color
    ctx.fillStyle = s.color
    ctx.lineWidth = s.width
    ctx.beginPath()
    ctx.moveTo(s.x1, s.y1)
    ctx.lineTo(s.x2, s.y2)
    ctx.stroke()
    const angle = Math.atan2(s.y2 - s.y1, s.x2 - s.x1)
    const head = Math.max(10, s.width * 4)
    ctx.beginPath()
    ctx.moveTo(s.x2, s.y2)
    ctx.lineTo(s.x2 - head * Math.cos(angle - Math.PI / 6), s.y2 - head * Math.sin(angle - Math.PI / 6))
    ctx.lineTo(s.x2 - head * Math.cos(angle + Math.PI / 6), s.y2 - head * Math.sin(angle + Math.PI / 6))
    ctx.closePath()
    ctx.fill()
  } else if (s.type === 'text') {
    ctx.fillStyle = s.color
    ctx.font = `${s.size}px sans-serif`
    ctx.textBaseline = 'top'
    ctx.fillText(s.text, s.x, s.y)
  } else if (s.type === 'star') {
    // Filled 5-pointed star centered at (x, y). Outer radius = size, inner
    // radius = 0.4 × size (golden-ratio-ish proportion for a balanced look).
    const pts = starPoints(s.x, s.y, s.size, s.size * 0.4)
    ctx.fillStyle = s.color
    ctx.strokeStyle = s.color
    ctx.lineWidth = 1
    ctx.beginPath()
    ctx.moveTo(pts[0][0], pts[0][1])
    for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1])
    ctx.closePath()
    ctx.fill()
    ctx.stroke()
  }
}

// ── Selection hit-testing ─────────────────────────────────────────────────────

function pointNearSegment(px: number, py: number, x1: number, y1: number, x2: number, y2: number, tol: number): boolean {
  const dx = x2 - x1
  const dy = y2 - y1
  const lenSq = dx * dx + dy * dy
  let cx: number, cy: number
  if (lenSq === 0) {
    cx = x1; cy = y1
  } else {
    const t = Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / lenSq))
    cx = x1 + t * dx
    cy = y1 + t * dy
  }
  const ddx = px - cx
  const ddy = py - cy
  return ddx * ddx + ddy * ddy <= tol * tol
}

/** Bounding box of a shape in canvas-pixel coords. `ctx` is used to measure
 *  text accurately; falls back to a rough estimate if absent. */
function shapeBBox(ctx: CanvasRenderingContext2D | null, s: Shape): { x: number; y: number; w: number; h: number } {
  if (s.type === 'pen') {
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
    for (const [x, y] of s.points) {
      if (x < minX) minX = x; if (x > maxX) maxX = x
      if (y < minY) minY = y; if (y > maxY) maxY = y
    }
    const pad = s.width
    return { x: minX - pad, y: minY - pad, w: (maxX - minX) + pad * 2, h: (maxY - minY) + pad * 2 }
  }
  if (s.type === 'arrow') {
    const minX = Math.min(s.x1, s.x2)
    const minY = Math.min(s.y1, s.y2)
    const maxX = Math.max(s.x1, s.x2)
    const maxY = Math.max(s.y1, s.y2)
    const pad = Math.max(s.width, 10)
    return { x: minX - pad, y: minY - pad, w: (maxX - minX) + pad * 2, h: (maxY - minY) + pad * 2 }
  }
  if (s.type === 'rect') {
    const x = Math.min(s.x, s.x + s.w)
    const y = Math.min(s.y, s.y + s.h)
    return { x, y, w: Math.abs(s.w), h: Math.abs(s.h) }
  }
  if (s.type === 'star') {
    // Square bounding box centered on (x, y) — `size` is the outer radius.
    return { x: s.x - s.size, y: s.y - s.size, w: s.size * 2, h: s.size * 2 }
  }
  // text
  let measured = s.text.length * s.size * 0.6
  if (ctx) {
    ctx.save()
    ctx.font = `${s.size}px sans-serif`
    measured = ctx.measureText(s.text).width
    ctx.restore()
  }
  return { x: s.x, y: s.y, w: measured, h: s.size }
}

function hitTestShape(ctx: CanvasRenderingContext2D | null, s: Shape, px: number, py: number): boolean {
  if (s.type === 'pen') {
    if (s.points.length < 2) return false
    const tol = Math.max(s.width / 2 + 6, 8)
    for (let i = 1; i < s.points.length; i++) {
      if (pointNearSegment(px, py, s.points[i - 1][0], s.points[i - 1][1], s.points[i][0], s.points[i][1], tol)) return true
    }
    return false
  }
  if (s.type === 'arrow') {
    return pointNearSegment(px, py, s.x1, s.y1, s.x2, s.y2, Math.max(s.width / 2 + 8, 10))
  }
  // rect + text: bbox hit
  const b = shapeBBox(ctx, s)
  const pad = 4
  return px >= b.x - pad && px <= b.x + b.w + pad && py >= b.y - pad && py <= b.y + b.h + pad
}

function drawSelection(ctx: CanvasRenderingContext2D, s: Shape) {
  const b = shapeBBox(ctx, s)
  const pad = 6
  ctx.save()
  ctx.strokeStyle = '#6366f1'
  ctx.lineWidth = 1.5
  ctx.setLineDash([6, 4])
  ctx.strokeRect(b.x - pad, b.y - pad, b.w + pad * 2, b.h + pad * 2)
  ctx.restore()
}

// Downscale annotated output if it would blow past the size cap.
function exportCanvas(canvas: HTMLCanvasElement, name: string): string {
  let dataUri = canvas.toDataURL('image/png')
  // Rough size estimate: base64 ≈ 4/3 of bytes. Aim well under cap to leave room.
  const approxBytes = (dataUri.length - dataUri.indexOf(',') - 1) * 0.75
  if (approxBytes > FILE_SIZE_LIMIT_BYTES) {
    const scale = Math.sqrt(FILE_SIZE_LIMIT_BYTES / approxBytes) * 0.9
    const w = Math.max(1, Math.floor(canvas.width * scale))
    const h = Math.max(1, Math.floor(canvas.height * scale))
    const off = document.createElement('canvas')
    off.width = w
    off.height = h
    const octx = off.getContext('2d')
    if (octx) {
      octx.drawImage(canvas, 0, 0, w, h)
      dataUri = off.toDataURL('image/png')
    }
  }
  return embedFilename(dataUri, name)
}

// 5% minimum so very large field photos can be zoomed out far enough to
// see the whole frame inside the modal — 25% (the previous floor) wasn't
// low enough for raster sources that already needed heavy down-scaling
// even at the auto "fit to container" baseline.
const ZOOM_MIN = 0.05
const ZOOM_MAX = 8
const ZOOM_STEP = 0.05

export function ImageMarkupEditor({ open, src, fileName, onSave, onClose, format }: ImageMarkupEditorProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const containerRef = useRef<HTMLDivElement>(null)
  const imgRef = useRef<HTMLImageElement | null>(null)
  const [shapes, setShapes] = useState<Shape[]>([])
  const [draft, setDraft] = useState<Shape | null>(null)
  const [tool, setTool] = useState<Tool>('pen')
  const [color, setColor] = useState<string>('#ef4444')
  const [width, setWidth] = useState<number>(3)
  const [ready, setReady] = useState(false)
  // Index into `shapes` for the currently-selected marking (select tool only).
  const [selectedIdx, setSelectedIdx] = useState<number | null>(null)
  // Whether the user is mid-pan (drives the grab/grabbing cursor swap).
  const [panning, setPanning] = useState(false)
  // Snapshot of pointer/scroll position at pan start. Refs (not state) so
  // pointer-move updates don't re-render the component.
  const panStartRef = useRef<{ clientX: number; clientY: number; scrollLeft: number; scrollTop: number } | null>(null)
  // Image natural size — mirrored into state so we can derive layout
  // dimensions in render without reading from a ref.
  const [imgSize, setImgSize] = useState({ w: 0, h: 0 })
  // Multiplier on top of the natural fit-to-container scale. 1 = fit.
  const [zoom, setZoom] = useState(1)
  const [containerSize, setContainerSize] = useState({ w: 0, h: 0 })
  const drawingRef = useRef(false)

  const name = fileName ?? extractFilename(src, 'image.png')

  // Decide which persistence format to emit on Save. Explicit `format` prop
  // wins; otherwise infer from the incoming value (svg in → svg out, sidecar
  // in → sidecar out, anything else defaults to sidecar for back-compat).
  const isSvgInput = isStandaloneSvg(src)
  const outputFormat: 'sidecar' | 'svg' = format ?? (isSvgInput ? 'svg' : 'sidecar')

  // If `src` is a sidecar (saved previously with markings), unwrap once so we
  // can load the *original* into the canvas and restore the shape list. This
  // is what makes individual markings removable across save/reopen.
  // If `src` is a standalone SVG (new format used by the `svg` column),
  // extract the embedded `<image>` data URI to use as the canvas source.
  const sidecar = isSidecar(src) ? unwrapSidecar(src) : null
  const svgInputDoc = isSvgInput ? unwrapSvgDataUri(src) : null
  const svgInputOriginal = svgInputDoc ? extractOriginalFromSvg(svgInputDoc) : null
  const imageSrc = svgInputOriginal ?? sidecar?.original ?? src

  // Load the source image once when the editor mounts/changes src. Component is
  // expected to be conditionally mounted by the parent, so we don't reset state
  // on `open` — fresh mount gives fresh state.
  useEffect(() => {
    const img = new Image()
    img.crossOrigin = 'anonymous'
    let cancelled = false
    img.onload = () => {
      if (cancelled) return
      imgRef.current = img
      // Canvas isn't in the DOM yet (ready toggles it on), so we can't size
      // it here directly. The `width`/`height` attributes on the <canvas>
      // element below pick up `imgSize` once it lands.
      setImgSize({ w: img.naturalWidth, h: img.naturalHeight })
      // Restore previously-saved shapes. Source-of-truth varies by format:
      //   - standalone SVG (svg column): parse shapes out of the SVG itself
      //   - sidecar with svg field: parse from sidecar.svg
      //   - sidecar legacy: read sidecar.shapes array directly
      if (svgInputDoc) {
        setShapes(svgToShapes(svgInputDoc))
      } else if (sidecar?.svg) {
        setShapes(svgToShapes(sidecar.svg))
      } else if (sidecar?.shapes && sidecar.shapes.length > 0) {
        setShapes(sidecar.shapes)
      }
      setReady(true)
    }
    img.src = imageSrc
    return () => { cancelled = true }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [imageSrc])

  // Track the canvas-area size so we can fit the image into it (and recompute
  // when the modal resizes).
  useEffect(() => {
    const el = containerRef.current
    if (!el) return
    const update = () => {
      const r = el.getBoundingClientRect()
      setContainerSize({ w: r.width, h: r.height })
    }
    update()
    const ro = new ResizeObserver(update)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  // Largest scale that fits the image into the container with some padding,
  // capped at 1 so we don't upscale tiny images by default.
  const fitScale = (() => {
    if (!ready || imgSize.w === 0 || imgSize.h === 0) return 1
    if (containerSize.w === 0 || containerSize.h === 0) return 1
    const padding = 32
    const availW = Math.max(1, containerSize.w - padding)
    const availH = Math.max(1, containerSize.h - padding)
    const s = Math.min(availW / imgSize.w, availH / imgSize.h)
    return Math.min(s, 1)
  })()
  const displayScale = fitScale * zoom
  const displayW = ready ? imgSize.w * displayScale : 0
  const displayH = ready ? imgSize.h * displayScale : 0

  const clampZoom = (z: number) => Math.max(ZOOM_MIN, Math.min(ZOOM_MAX, z))
  const zoomIn = () => setZoom((z) => clampZoom(z + ZOOM_STEP))
  const zoomOut = () => setZoom((z) => clampZoom(z - ZOOM_STEP))
  const resetZoom = () => setZoom(1)

  // Ctrl/Cmd + wheel zooms; plain wheel scrolls the container as normal.
  //
  // React's synthetic onWheel is registered as a passive listener, so any
  // preventDefault() inside it is silently ignored and the browser fires its
  // own page-zoom on Ctrl+wheel before our handler runs. Attach a native
  // non-passive listener instead so we can actually swallow the event.
  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas || !ready) return
    const handler = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return
      e.preventDefault()
      const direction = e.deltaY > 0 ? -1 : 1
      setZoom((z) => clampZoom(z + direction * ZOOM_STEP))
    }
    canvas.addEventListener('wheel', handler, { passive: false })
    return () => canvas.removeEventListener('wheel', handler)
  }, [ready])

  // Redraw the canvas any time shapes/draft/ready/selection change.
  const redraw = useCallback(() => {
    const canvas = canvasRef.current
    const img = imgRef.current
    if (!canvas || !img) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    ctx.clearRect(0, 0, canvas.width, canvas.height)
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
    const all = draft ? [...shapes, draft] : shapes
    for (const s of all) drawShape(ctx, s)
    if (selectedIdx != null && shapes[selectedIdx]) {
      drawSelection(ctx, shapes[selectedIdx])
    }
  }, [shapes, draft, selectedIdx])

  useEffect(() => {
    if (ready) redraw()
  }, [ready, redraw, imgSize.w, imgSize.h])

  // Clear selection whenever the user picks a non-select tool, so the
  // dashed overlay doesn't linger while drawing fresh markings. Wrapping the
  // setter avoids a setState-in-effect dance.
  const pickTool = (t: Tool) => {
    setTool(t)
    if (t !== 'select') setSelectedIdx(null)
    // Picking the star tool nudges the color to green — the typical use case
    // is dropping a green star to flag something on the image. Users can
    // still pick another color afterwards.
    if (t === 'star') setColor(STAR_DEFAULT_COLOR)
  }

  // Don't call `setShapes` inside a `setSelectedIdx` updater — React can
  // invoke updaters more than once (StrictMode double-invoke, concurrent
  // re-renders) and the second pass would filter the *already-shrunk*
  // shapes array again with the same index, silently deleting an extra
  // marking. Reading selectedIdx via the dependency array keeps the side
  // effect outside any updater and runs exactly once per click.
  const deleteSelected = useCallback(() => {
    if (selectedIdx == null) return
    setShapes((prev) => prev.filter((_, i) => i !== selectedIdx))
    setSelectedIdx(null)
  }, [selectedIdx])

  // Keyboard shortcuts:
  //   Delete / Backspace — remove the currently-selected marking
  //   Ctrl/⌘+Z           — undo (drop the most-recently-added shape)
  // Both skip when the user is typing in an input (e.g. the size slider
  // has focus) so the bindings don't fight native editing behaviour.
  useEffect(() => {
    if (!open) return
    const handler = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      const inEditable = target && (
        target.tagName === 'INPUT' ||
        target.tagName === 'TEXTAREA' ||
        target.isContentEditable
      )
      if (inEditable) return

      // Ctrl/⌘+Z → undo (no shift modifier; Ctrl+Shift+Z would be redo,
      // which we don't implement yet — left as a no-op rather than firing
      // the wrong action).
      if ((e.ctrlKey || e.metaKey) && (e.key === 'z' || e.key === 'Z') && !e.shiftKey) {
        if (shapes.length === 0) return
        e.preventDefault()
        undo()
        return
      }

      if (e.key === 'Delete' || e.key === 'Backspace') {
        if (selectedIdx == null) return
        e.preventDefault()
        deleteSelected()
      }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
    // `undo` is a stable identity (defined as a function declaration in
    // closure); include the state it reads so the handler always sees
    // the current snapshot.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, selectedIdx, deleteSelected, shapes.length])

  // Convert a pointer event to canvas-pixel coordinates (the canvas's pixel
  // grid may be larger than its CSS box).
  function getPos(e: React.PointerEvent<HTMLCanvasElement>): [number, number] {
    const canvas = canvasRef.current
    if (!canvas) return [0, 0]
    const rect = canvas.getBoundingClientRect()
    const x = (e.clientX - rect.left) * (canvas.width / rect.width)
    const y = (e.clientY - rect.top) * (canvas.height / rect.height)
    return [x, y]
  }

  function onPointerDown(e: React.PointerEvent<HTMLCanvasElement>) {
    if (!ready) return

    if (tool === 'pan') {
      const container = containerRef.current
      if (!container) return
      panStartRef.current = {
        clientX: e.clientX,
        clientY: e.clientY,
        scrollLeft: container.scrollLeft,
        scrollTop: container.scrollTop,
      }
      setPanning(true)
      e.currentTarget.setPointerCapture(e.pointerId)
      return
    }

    const [x, y] = getPos(e)

    if (tool === 'select') {
      // Iterate top-down so the most-recently-drawn shape on top of an
      // older one is selected first (matches the visible stacking).
      const ctx = canvasRef.current?.getContext('2d') ?? null
      let hitIdx: number | null = null
      for (let i = shapes.length - 1; i >= 0; i--) {
        if (hitTestShape(ctx, shapes[i], x, y)) { hitIdx = i; break }
      }
      setSelectedIdx(hitIdx)
      return
    }

    if (tool === 'text') {
      const text = window.prompt('Text:')
      if (text) {
        setShapes((prev) => [...prev, { type: 'text', x, y, text, color, size: Math.max(14, width * 6) }])
      }
      return
    }

    if (tool === 'star') {
      // Click-to-place — no drag. Size scales with the toolbar width slider
      // so the existing brush-size control doubles as a star-size control.
      const size = Math.max(12, width * 6)
      setShapes((prev) => [...prev, { type: 'star', x, y, size, color }])
      return
    }

    drawingRef.current = true
    e.currentTarget.setPointerCapture(e.pointerId)
    if (tool === 'pen') {
      setDraft({ type: 'pen', points: [[x, y]], color, width })
    } else if (tool === 'rect') {
      setDraft({ type: 'rect', x, y, w: 0, h: 0, color, width })
    } else if (tool === 'arrow') {
      setDraft({ type: 'arrow', x1: x, y1: y, x2: x, y2: y, color, width })
    }
  }

  function onPointerMove(e: React.PointerEvent<HTMLCanvasElement>) {
    // Pan: scroll the container by the pointer delta since pan start. We use
    // the snapshot taken on pointer down so the math doesn't drift across
    // many move events.
    if (tool === 'pan' && panStartRef.current) {
      const container = containerRef.current
      if (!container) return
      const dx = e.clientX - panStartRef.current.clientX
      const dy = e.clientY - panStartRef.current.clientY
      container.scrollLeft = panStartRef.current.scrollLeft - dx
      container.scrollTop = panStartRef.current.scrollTop - dy
      return
    }

    if (!drawingRef.current || !draft) return
    const [x, y] = getPos(e)
    if (draft.type === 'pen') {
      setDraft({ ...draft, points: [...draft.points, [x, y]] })
    } else if (draft.type === 'rect') {
      setDraft({ ...draft, w: x - draft.x, h: y - draft.y })
    } else if (draft.type === 'arrow') {
      setDraft({ ...draft, x2: x, y2: y })
    }
  }

  function onPointerUp() {
    if (tool === 'pan' && panStartRef.current) {
      panStartRef.current = null
      setPanning(false)
      return
    }

    if (!drawingRef.current || !draft) return
    drawingRef.current = false
    // Drop trivial drafts (a click without drag).
    const keep = (() => {
      if (draft.type === 'pen') return draft.points.length > 1
      if (draft.type === 'rect') return Math.abs(draft.w) > 2 && Math.abs(draft.h) > 2
      if (draft.type === 'arrow') return Math.hypot(draft.x2 - draft.x1, draft.y2 - draft.y1) > 4
      return true
    })()
    if (keep) setShapes((prev) => [...prev, draft])
    setDraft(null)
  }

  function undo() {
    // Drop the most-recently-added shape. Also clear any pending selection
    // so the dashed selection ring doesn't linger on a now-deleted index
    // (which would leave a confusing artifact even though the shape itself
    // is gone).
    setShapes((prev) => prev.slice(0, -1))
    setSelectedIdx(null)
  }

  function handleSave() {
    const canvas = canvasRef.current
    if (!canvas) return

    if (outputFormat === 'svg') {
      // SVG column — emit the raw `<svg>…</svg>` document directly. No
      // outer base64 wrapper: the field value IS the SVG document, which
      // is human-readable in the DB, ~33% smaller than the base64 form,
      // and drops directly into any SVG tool. Display surfaces wrap it
      // on the fly for `<img src=>` rendering via svgValueToDisplayUri().
      const svgDoc = wrapAsStandaloneSvg(imageSrc, shapes, imgSize.w, imgSize.h)
      onSave(svgDoc)
      return
    }

    // Sidecar (legacy `file` column) — keep the old format intact for
    // backward compatibility. Cleared markings revert to a plain data URI
    // so the file looks like an ordinary image again.
    const rendered = exportCanvas(canvas, name)
    if (shapes.length === 0) {
      onSave(rendered)
      return
    }
    const svg = shapesToSvg(shapes, imgSize.w, imgSize.h)
    const payload = { original: imageSrc, svg, rendered }
    onSave(wrapSidecar(payload, name))
  }

  return (
    <Dialog.Root open={open} onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm" />
        <Dialog.Content
          aria-describedby={undefined}
          className="fixed left-1/2 top-1/2 z-50 w-[94vw] h-[92vh] -translate-x-1/2 -translate-y-1/2 rounded-lg border border-border bg-card shadow-xl flex flex-col"
        >
          <div className="flex items-center gap-2 p-3 border-b border-border shrink-0">
            <Dialog.Title className="text-sm font-medium text-foreground truncate flex-1" title={name}>
              Edit image — {name}
            </Dialog.Title>
            <Button variant="ghost" size="icon-sm" onClick={onClose}>
              <X className="h-4 w-4" />
            </Button>
          </div>

          {/* Toolbar */}
          <div className="flex items-center gap-2 px-3 py-2 border-b border-border shrink-0 flex-wrap">
            <div className="flex items-center gap-1">
              <ToolButton active={tool === 'select'} onClick={() => pickTool('select')} icon={<MousePointer className="h-3.5 w-3.5" />} label="Select" />
              <ToolButton active={tool === 'pan'} onClick={() => pickTool('pan')} icon={<Hand className="h-3.5 w-3.5" />} label="Pan" />
              <ToolButton active={tool === 'pen'} onClick={() => pickTool('pen')} icon={<Pencil className="h-3.5 w-3.5" />} label="Pen" />
              <ToolButton active={tool === 'arrow'} onClick={() => pickTool('arrow')} icon={<ArrowUpRight className="h-3.5 w-3.5" />} label="Arrow" />
              <ToolButton active={tool === 'rect'} onClick={() => pickTool('rect')} icon={<Square className="h-3.5 w-3.5" />} label="Rectangle" />
              <ToolButton active={tool === 'text'} onClick={() => pickTool('text')} icon={<TypeIcon className="h-3.5 w-3.5" />} label="Text" />
              <ToolButton active={tool === 'star'} onClick={() => pickTool('star')} icon={<Star className="h-3.5 w-3.5" />} label="Star" />
            </div>

            <div className="w-px h-5 bg-border mx-1" />

            <div className="flex items-center gap-1">
              {COLORS.map((c) => (
                <button
                  key={c}
                  onClick={() => setColor(c)}
                  className={cn(
                    'h-5 w-5 rounded-full border-2 transition-transform',
                    color === c ? 'border-foreground scale-110' : 'border-border hover:scale-105',
                  )}
                  style={{ backgroundColor: c }}
                  title={c}
                />
              ))}
            </div>

            <div className="w-px h-5 bg-border mx-1" />

            <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
              Size
              <input
                type="range"
                min={1}
                max={12}
                value={width}
                onChange={(e) => setWidth(Number(e.target.value))}
                className="w-20"
              />
              <span className="w-4 text-right">{width}</span>
            </label>

            <div className="w-px h-5 bg-border mx-1" />

            <button
              onClick={undo}
              disabled={shapes.length === 0}
              className="flex items-center gap-1 text-xs text-foreground hover:bg-muted/40 disabled:opacity-40 disabled:hover:bg-transparent rounded px-2 py-1"
              title="Undo (Ctrl/⌘+Z)"
            >
              <Undo2 className="h-3.5 w-3.5" /> Undo
            </button>

            <button
              onClick={deleteSelected}
              disabled={selectedIdx == null}
              className="flex items-center gap-1 text-xs text-destructive hover:bg-destructive/10 disabled:opacity-40 disabled:hover:bg-transparent rounded px-2 py-1"
              title="Delete selected marking (Delete / Backspace)"
            >
              <Trash2 className="h-3.5 w-3.5" /> Delete
            </button>

            <div className="w-px h-5 bg-border mx-1" />

            {/* Zoom controls */}
            <div className="flex items-center gap-0.5" title="Ctrl/Cmd + scroll to zoom">
              <button
                onClick={zoomOut}
                disabled={!ready || zoom <= ZOOM_MIN}
                className="p-1 rounded text-foreground hover:bg-muted/40 disabled:opacity-40 disabled:hover:bg-transparent"
                title="Zoom out"
              >
                <ZoomOut className="h-3.5 w-3.5" />
              </button>
              <button
                onClick={resetZoom}
                disabled={!ready}
                className="px-1.5 py-0.5 rounded text-[11px] text-foreground hover:bg-muted/40 disabled:opacity-40 min-w-[3rem] tabular-nums"
                title="Reset to fit"
              >
                {Math.round(displayScale * 100)}%
              </button>
              <button
                onClick={zoomIn}
                disabled={!ready || zoom >= ZOOM_MAX}
                className="p-1 rounded text-foreground hover:bg-muted/40 disabled:opacity-40 disabled:hover:bg-transparent"
                title="Zoom in"
              >
                <ZoomIn className="h-3.5 w-3.5" />
              </button>
              <button
                onClick={resetZoom}
                disabled={!ready || zoom === 1}
                className="p-1 rounded text-foreground hover:bg-muted/40 disabled:opacity-40 disabled:hover:bg-transparent"
                title="Fit to screen"
              >
                <Maximize2 className="h-3.5 w-3.5" />
              </button>
            </div>

            <div className="ml-auto flex items-center gap-2">
              <Button variant="ghost" size="sm" onClick={onClose}>Cancel</Button>
              <Button size="sm" onClick={handleSave} disabled={!ready}>
                <MousePointer2 className="h-3.5 w-3.5 mr-1" />
                Save
              </Button>
            </div>
          </div>

          {/* Canvas area.
              Two-layer scroll container: the outer div scrolls, the inner
              wrapper centers the canvas. Centering goes on the INNER wrapper
              (not the outer scroll layer) so that when the canvas is bigger
              than the viewport the inner wrapper grows to match the canvas
              and the scrollbars reach all the way to the top/left. Putting
              `items-center justify-center` on the outer flex layer caused
              the overflowing top of the image to be clipped — the user
              could zoom in but couldn't scroll up to see the top edge. */}
          <div
            ref={containerRef}
            className="flex-1 overflow-auto bg-black/40 p-4"
          >
            <div className="min-w-full min-h-full flex items-center justify-center">
              {!ready ? (
                <p className="text-sm text-muted-foreground">Loading image…</p>
              ) : (
                <canvas
                  ref={canvasRef}
                  // Pixel-buffer size — matches the source image's natural
                  // resolution so the canvas renders sharp. Without these
                  // attributes the canvas falls back to its default 300×150
                  // buffer and the image looks low-res when CSS-scaled up.
                  width={imgSize.w || 300}
                  height={imgSize.h || 150}
                  onPointerDown={onPointerDown}
                  onPointerMove={onPointerMove}
                  onPointerUp={onPointerUp}
                  onPointerCancel={onPointerUp}
                  className={cn(
                    'bg-white shadow-lg touch-none',
                    tool === 'select' && 'cursor-pointer',
                    tool === 'pan' && (panning ? 'cursor-grabbing' : 'cursor-grab'),
                    tool !== 'select' && tool !== 'pan' && 'cursor-crosshair',
                  )}
                  style={{
                    width: displayW > 0 ? `${displayW}px` : undefined,
                    height: displayH > 0 ? `${displayH}px` : undefined,
                  }}
                />
              )}
            </div>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

function ToolButton({ active, onClick, icon, label }: { active: boolean; onClick: () => void; icon: React.ReactNode; label: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={label}
      className={cn(
        'flex items-center gap-1 text-xs rounded px-2 py-1 transition-colors',
        active ? 'bg-primary/15 text-primary' : 'text-foreground hover:bg-muted/40',
      )}
    >
      {icon}
      <span className="hidden sm:inline">{label}</span>
    </button>
  )
}

// ── SvgCell — shared widget for `svg` field type ─────────────────────────────
//
// Used by the raw Tables page, the DataGrid cell renderer, AND the Form
// FieldRenderer so all three surfaces give the same affordances on an
// `svg`-typed field: thumbnail preview, click-to-open lightbox, pencil to
// edit markings, replace, remove, upload (auto-wraps raster uploads into
// SVG so the stored value is always a self-contained `image/svg+xml`
// payload). Previously this was duplicated inside TablePage.tsx only,
// which is why the editor "didn't work" on forms and data grids — the
// branch simply wasn't there.

interface SvgCellProps {
  value: unknown
  onSave: (v: string) => void
  /** Inline = compact 5px-thumb + truncated filename (default, fits table cells).
   *  Block = larger preview suitable for forms — full filename, padding, more breathing room. */
  variant?: 'inline' | 'block'
  /** Column storage mode: "blob" uploads to Azure and stores a `pikeblob:` ref.
   *  Omitted / "embedded" keeps the legacy inline-SVG behavior. */
  storageMode?: 'blob' | 'embedded' | null
  /** Explicit app id; falls back to AttachmentAppProvider context when omitted. */
  appId?: string
}

export function SvgCell({ value, onSave, variant = 'inline', storageMode, appId: appIdProp }: SvgCellProps) {
  const ctxAppId = useAttachmentAppId()
  const appId = appIdProp ?? ctxAppId
  const useBlob = storageMode === 'blob' && !!appId
  const inputRef = useRef<HTMLInputElement>(null)
  const [previewOpen, setPreviewOpen] = useState(false)
  const [editOpen, setEditOpen] = useState(false)
  const [editSrc, setEditSrc] = useState<string | null>(null)  // SVG XML fed to the editor
  const [busy, setBusy] = useState(false)

  // Optimistic value — flips back to `null` once the parent's `value`
  // prop catches up with what we just saved. Prevents the brief flicker
  // where the cell shows the old image while the network round-trip is
  // in flight.
  const [optimistic, setOptimistic] = useState<string | null>(null)
  useEffect(() => {
    if (optimistic !== null && String(value ?? '') === optimistic) setOptimistic(null)
  }, [value, optimistic])

  const strVal = optimistic ?? (value ? String(value) : '')
  const displayName = extractFilename(strVal, 'image.svg')

  const handleNewValue = (v: string) => {
    setOptimistic(v)
    onSave(v)
  }

  const handleChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setBusy(true)
    try {
      // uploadAttachment composes the canonical SVG and, in blob mode, uploads
      // it and returns a `pikeblob:` ref; otherwise returns the inline SVG.
      const v = await uploadAttachment(file, 'svg', { appId, useBlob })
      handleNewValue(v)
    } catch (err) {
      alert((err as Error).message || 'Upload failed.')
    } finally {
      setBusy(false)
    }
  }

  // Open the markup editor — blob SVGs are fetched as text first so the editor
  // gets the raw <svg> XML it knows how to parse (raster + data-shape markup).
  const openEdit = async () => {
    if (isBlobRef(strVal)) {
      setBusy(true)
      try {
        setEditSrc(await fetchBlobText(appId!, strVal))
      } catch (err) {
        alert((err as Error).message || 'Failed to load image for editing.')
        setBusy(false)
        return
      }
      setBusy(false)
    } else {
      setEditSrc(strVal)
    }
    setEditOpen(true)
  }

  const handleEditorSave = async (v: string) => {
    setEditOpen(false)
    if (useBlob) {
      setBusy(true)
      try {
        handleNewValue(await uploadSvgText(appId!, v, displayName))
      } catch (err) {
        alert((err as Error).message || 'Save failed.')
      } finally {
        setBusy(false)
      }
    } else {
      handleNewValue(v)
    }
  }

  if (!strVal) {
    return (
      <div
        className={cn(
          'flex items-center gap-1 cursor-pointer select-none text-muted-foreground/50 hover:text-primary',
          variant === 'block' ? 'text-sm py-2' : 'text-xs',
        )}
        onClick={(e) => { e.stopPropagation(); inputRef.current?.click() }}
      >
        <Paperclip className={variant === 'block' ? 'h-4 w-4' : 'h-3 w-3'} />
        <span>Upload image</span>
        <input ref={inputRef} type="file" accept="image/*" className="sr-only" onChange={handleChange} />
      </div>
    )
  }

  const thumbSize = variant === 'block' ? 'h-12 w-12' : 'h-5 w-5'
  const nameMax = variant === 'block' ? 'max-w-[260px]' : 'max-w-[90px]'
  const iconSize = variant === 'block' ? 'h-4 w-4' : 'h-3 w-3'

  return (
    <div className={cn('flex items-center gap-1.5 w-full', variant === 'block' && 'gap-3')} onClick={(e) => e.stopPropagation()}>
      <button
        type="button"
        onClick={() => setPreviewOpen(true)}
        className={cn('shrink-0 rounded border border-border overflow-hidden hover:ring-1 hover:ring-primary', thumbSize)}
        title="Preview"
      >
        <AttachmentImage appId={appId} value={strVal} alt={displayName} className="h-full w-full object-cover" />
      </button>
      <button
        type="button"
        onClick={() => setPreviewOpen(true)}
        className={cn('text-primary hover:underline truncate text-left', nameMax, variant === 'block' ? 'text-sm' : 'text-xs')}
        title={displayName}
      >
        {displayName}
      </button>
      <button
        type="button"
        onClick={openEdit}
        disabled={busy}
        className="shrink-0 text-muted-foreground/40 hover:text-primary disabled:opacity-40"
        title="Edit markings"
      >
        <Pencil className={iconSize} />
      </button>
      <button
        type="button"
        onClick={() => handleNewValue('')}
        className="shrink-0 text-muted-foreground/40 hover:text-destructive"
        title="Remove"
      >
        <X className={iconSize} />
      </button>
      <button
        type="button"
        onClick={() => inputRef.current?.click()}
        className="shrink-0 text-muted-foreground/40 hover:text-primary"
        title="Replace image"
      >
        <Upload className={iconSize} />
      </button>
      <input ref={inputRef} type="file" accept="image/*" className="sr-only" onChange={handleChange} />
      {previewOpen && (
        <FilePreviewModal open={previewOpen} src={strVal} fileName={displayName} appId={appId} onClose={() => setPreviewOpen(false)} />
      )}
      {editOpen && editSrc !== null && (
        <ImageMarkupEditor
          open={editOpen}
          src={editSrc}
          fileName={displayName || 'image.svg'}
          format="svg"
          onSave={handleEditorSave}
          onClose={() => setEditOpen(false)}
        />
      )}
    </div>
  )
}

// ── FileCell ─────────────────────────────────────────────────────────────────
// Upload / preview / replace / remove widget for `file`-typed columns. Like
// SvgCell, this lived only inside TablePage, so the data grid (which had no
// `file` branch) never rendered an upload control. Shared here so the Table
// page, data grids, and the record drawer all use the same cell.
interface FileCellProps {
  value: unknown
  onSave: (v: string) => void
  /** "blob" uploads to Azure and stores a reference; omitted/"embedded" base64-embeds. */
  storageMode?: 'blob' | 'embedded' | null
  /** Explicit app id; falls back to AttachmentAppProvider context when omitted. */
  appId?: string
}

export function FileCell({ value, onSave, storageMode, appId: appIdProp }: FileCellProps) {
  const ctxAppId = useAttachmentAppId()
  const appId = appIdProp ?? ctxAppId
  const useBlob = storageMode === 'blob' && !!appId
  const inputRef = useRef<HTMLInputElement>(null)
  const [previewOpen, setPreviewOpen] = useState(false)
  const [busy, setBusy] = useState(false)

  // Optimistic local cache for the latest save so the cell reflects the new
  // file before React Query refetches the record. Cleared once value catches up.
  const [optimistic, setOptimistic] = useState<string | null>(null)
  useEffect(() => {
    if (optimistic !== null && String(value ?? '') === optimistic) setOptimistic(null)
  }, [value, optimistic])

  const strVal = optimistic ?? (value ? String(value) : '')
  const isDataUri = strVal.startsWith('data:')
  const isUrl = strVal.startsWith('http://') || strVal.startsWith('https://')
  const isBlob = isBlobRef(strVal)

  const displayName = extractFilename(strVal, '')
  const isImage = isImageSrc(strVal)
  const isViewable = isDataUri || isUrl || isBlob

  const handleNewValue = (v: string) => {
    setOptimistic(v)
    onSave(v)
  }

  const handleChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setBusy(true)
    try {
      handleNewValue(await uploadAttachment(file, 'file', { appId, useBlob }))
    } catch (err) {
      alert((err as Error).message || 'Upload failed.')
    } finally {
      setBusy(false)
    }
  }

  if (!strVal) {
    return (
      <div
        className="flex items-center gap-1 text-xs text-muted-foreground/50 hover:text-primary cursor-pointer select-none"
        onClick={(e) => { e.stopPropagation(); inputRef.current?.click() }}
      >
        <Paperclip className="h-3 w-3" />
        <span>Upload</span>
        <input ref={inputRef} type="file" className="sr-only" onChange={handleChange} />
      </div>
    )
  }

  return (
    <div className="flex items-center gap-1.5 w-full" onClick={(e) => e.stopPropagation()}>
      {isImage && isViewable ? (
        <button
          type="button"
          onClick={() => setPreviewOpen(true)}
          className="h-5 w-5 shrink-0 rounded border border-border overflow-hidden hover:ring-1 hover:ring-primary"
          title="Preview"
        >
          <AttachmentImage appId={appId} value={strVal} alt={displayName} className="h-full w-full object-cover" />
        </button>
      ) : (
        <Paperclip className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
      )}
      <button
        type="button"
        onClick={() => isViewable ? setPreviewOpen(true) : undefined}
        className="text-xs text-primary hover:underline truncate max-w-[90px] text-left"
        title={displayName || 'file'}
        disabled={!isViewable}
      >
        {displayName || 'file'}
      </button>
      <button
        onClick={() => handleNewValue('')}
        className={cn('shrink-0 text-muted-foreground/40 hover:text-destructive', !isImage && 'ml-auto')}
        title="Remove"
      >
        <X className="h-3 w-3" />
      </button>
      <button
        onClick={() => inputRef.current?.click()}
        disabled={busy}
        className="shrink-0 text-muted-foreground/40 hover:text-primary disabled:opacity-40"
        title="Replace file"
      >
        <Upload className="h-3 w-3" />
      </button>
      <input ref={inputRef} type="file" className="sr-only" onChange={handleChange} />
      {previewOpen && (
        <FilePreviewModal
          open={previewOpen}
          src={strVal}
          fileName={displayName || 'file'}
          appId={appId}
          onClose={() => setPreviewOpen(false)}
        />
      )}
    </div>
  )
}
