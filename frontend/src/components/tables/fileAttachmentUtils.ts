export const FILE_SIZE_LIMIT_BYTES = 5 * 1024 * 1024
export const FILE_SIZE_LIMIT_LABEL = '5 MB'

// SVG-column uploads accept larger files because the original raster gets
// embedded as base64 inside the SVG (~33% expansion), and users often want
// to mark up high-resolution field photos. The backend's own request-size
// limit (set in the recent bicep deploy) is well above this; keep the
// frontend cap as a soft sanity check, not a hard ceiling.
export const SVG_UPLOAD_LIMIT_BYTES = 50 * 1024 * 1024
export const SVG_UPLOAD_LIMIT_LABEL = '50 MB'

// ── Blob-storage references ─────────────────────────────────────────────────
//
// When a column uses blob storage, the cell holds an opaque reference instead
// of the file bytes: `pikeblob:{id}?name={filename}&ct={contentType}`. The
// name/ct hints let us pick the icon/label/preview-type WITHOUT a network round
// trip; the actual displayable URL is resolved lazily (see useFileUrl). Every
// embedded representation (data:, raw <svg>, http) is unaffected.
export const BLOB_REF_PREFIX = 'pikeblob:'

export function isBlobRef(value: unknown): boolean {
  return typeof value === 'string' && value.startsWith(BLOB_REF_PREFIX)
}

export function parseBlobRef(value: string): { id: string; filename?: string; contentType?: string } | null {
  if (!isBlobRef(value)) return null
  const rest = value.slice(BLOB_REF_PREFIX.length)
  const [id, query] = rest.split('?', 2)
  if (!id) return null
  const out: { id: string; filename?: string; contentType?: string } = { id }
  if (query) {
    const p = new URLSearchParams(query)
    const name = p.get('name')
    const ct = p.get('ct')
    if (name) out.filename = name
    if (ct) out.contentType = ct
  }
  return out
}

export function buildBlobRef(info: { id: string; filename?: string | null; contentType?: string | null }): string {
  const p = new URLSearchParams()
  if (info.filename) p.set('name', info.filename)
  if (info.contentType) p.set('ct', info.contentType)
  const q = p.toString()
  return `${BLOB_REF_PREFIX}${info.id}${q ? `?${q}` : ''}`
}

/** True when a blob ref points at an SVG (so the cell offers the markup editor). */
export function isBlobSvg(value: string): boolean {
  const parsed = parseBlobRef(value)
  if (!parsed) return false
  return parsed.contentType === 'image/svg+xml' || /\.svg(\?|$)/i.test(parsed.filename ?? '')
}

// ── Markup shapes (shared between editor + utils so they can be serialised) ─

export type Shape =
  | { type: 'pen'; points: Array<[number, number]>; color: string; width: number }
  | { type: 'arrow'; x1: number; y1: number; x2: number; y2: number; color: string; width: number }
  | { type: 'rect'; x: number; y: number; w: number; h: number; color: string; width: number }
  | { type: 'text'; x: number; y: number; text: string; color: string; size: number }
  | { type: 'star'; x: number; y: number; size: number; color: string }

/**
 * Sidecar payload carried inside a custom data URI so a previously-saved
 * image can be reopened with its individual markings still editable.
 *
 *   `original` — the un-marked source image (data URI or http URL).
 *   `shapes`   — markup applied on top.
 *   `rendered` — flat PNG with shapes baked in; what every non-editor consumer
 *                actually displays. Cached so renderers don't have to replay
 *                shapes against the original on every paint.
 */
export interface SidecarPayload {
  original: string
  /** SVG markup — the canonical persistence format for editor-drawn markings.
   *  Standard SVG so external tools (Python, AI vision models, design tools)
   *  can read/write it without knowing Pike's schema. Each shape element
   *  carries a `data-shape` attribute identifying its kind so the editor
   *  can round-trip them. */
  svg?: string
  /** Legacy shape array — written by versions of the editor before the SVG
   *  migration. Still read for backward compatibility; on next save the
   *  record is upgraded to `svg`. */
  shapes?: Shape[]
  rendered: string
}

const SIDECAR_MIME = 'application/x-pike-image+json'
const SIDECAR_PREFIX = `data:${SIDECAR_MIME};`

export function isSidecar(src: string): boolean {
  return typeof src === 'string' && src.startsWith(SIDECAR_PREFIX)
}

// Encode/decode JSON-as-data-URI using UTF-8 (text shapes may carry non-ASCII).
function utf8ToB64(s: string): string {
  const bytes = new TextEncoder().encode(s)
  let bin = ''
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i])
  return btoa(bin)
}
function b64ToUtf8(b64: string): string {
  const bin = atob(b64)
  const bytes = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
  return new TextDecoder().decode(bytes)
}

export function wrapSidecar(payload: SidecarPayload, name: string): string {
  const b64 = utf8ToB64(JSON.stringify(payload))
  return `${SIDECAR_PREFIX}name=${encodeURIComponent(name)};base64,${b64}`
}

export function unwrapSidecar(src: string): SidecarPayload | null {
  if (!isSidecar(src)) return null
  const commaIdx = src.indexOf('base64,')
  if (commaIdx === -1) return null
  const b64 = src.slice(commaIdx + 'base64,'.length)
  try {
    const payload = JSON.parse(b64ToUtf8(b64))
    if (typeof payload?.original !== 'string') return null
    if (typeof payload?.rendered !== 'string') return null
    // Either the new `svg` string OR the legacy `shapes` array must be
    // present — they're alternate encodings of the same markings.
    const hasSvg = typeof payload.svg === 'string'
    const hasShapes = Array.isArray(payload.shapes)
    if (!hasSvg && !hasShapes) return null
    return payload as SidecarPayload
  } catch {
    return null
  }
}

// ── SVG ⇄ shapes converters ─────────────────────────────────────────────────
//
// Editor state is still a `Shape[]` array (simple to manipulate, undo, hit-
// test). Persistence is an SVG string. These helpers round-trip cleanly via
// a `data-shape` attribute on each element so editor-drawn shapes survive
// save / reopen / re-edit. Unknown SVG elements (e.g. a manual addition or
// an AI-emitted extra) are not editable but get baked into the cached
// `rendered` PNG, so non-editor consumers still see them.

function escapeXmlAttr(s: string): string {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;')
}

function escapeXmlText(s: string): string {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
}

/** Serialize the editor's shape array to a standalone SVG document string.
 *  `width` / `height` are the image's natural pixel dimensions and become
 *  the SVG viewBox so coords map 1:1 to image pixels. */
export function shapesToSvg(shapes: Shape[], width: number, height: number): string {
  const arrowColors = new Set<string>()
  const elements: string[] = []

  for (const s of shapes) {
    if (s.type === 'pen') {
      if (s.points.length < 2) continue
      const d = s.points
        .map(([x, y], i) => `${i === 0 ? 'M' : 'L'} ${x},${y}`)
        .join(' ')
      elements.push(
        `<path data-shape="pen" d="${d}" fill="none" stroke="${escapeXmlAttr(s.color)}" ` +
        `stroke-width="${s.width}" stroke-linecap="round" stroke-linejoin="round"/>`,
      )
    } else if (s.type === 'rect') {
      const x = Math.min(s.x, s.x + s.w)
      const y = Math.min(s.y, s.y + s.h)
      const w = Math.abs(s.w)
      const h = Math.abs(s.h)
      elements.push(
        `<rect data-shape="rect" x="${x}" y="${y}" width="${w}" height="${h}" ` +
        `fill="none" stroke="${escapeXmlAttr(s.color)}" stroke-width="${s.width}"/>`,
      )
    } else if (s.type === 'arrow') {
      arrowColors.add(s.color)
      const markerId = arrowMarkerId(s.color)
      elements.push(
        `<line data-shape="arrow" x1="${s.x1}" y1="${s.y1}" x2="${s.x2}" y2="${s.y2}" ` +
        `stroke="${escapeXmlAttr(s.color)}" stroke-width="${s.width}" ` +
        `marker-end="url(#${markerId})"/>`,
      )
    } else if (s.type === 'text') {
      // SVG <text> y is the baseline. Our model puts y at the visual top, so
      // shift by font-size when emitting (and reverse on parse).
      const baselineY = s.y + s.size
      elements.push(
        `<text data-shape="text" x="${s.x}" y="${baselineY}" font-family="sans-serif" ` +
        `font-size="${s.size}" fill="${escapeXmlAttr(s.color)}">${escapeXmlText(s.text)}</text>`,
      )
    } else if (s.type === 'star') {
      // 5-pointed filled star. Stored as a polygon with the computed points
      // PLUS data attributes (cx/cy/size) so the editor can round-trip the
      // shape parameters cleanly without re-deriving them from the points.
      const pts = starPoints(s.x, s.y, s.size, s.size * 0.4)
      const pointsAttr = pts.map(([x, y]) => `${x},${y}`).join(' ')
      elements.push(
        `<polygon data-shape="star" data-cx="${s.x}" data-cy="${s.y}" data-size="${s.size}" ` +
        `points="${pointsAttr}" fill="${escapeXmlAttr(s.color)}" ` +
        `stroke="${escapeXmlAttr(s.color)}" stroke-width="1" stroke-linejoin="round"/>`,
      )
    }
  }

  const markers = Array.from(arrowColors).map((color) => {
    const id = arrowMarkerId(color)
    return (
      `<marker id="${id}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" ` +
      `markerHeight="6" orient="auto-start-reverse">` +
      `<path d="M 0,0 L 10,5 L 0,10 z" fill="${escapeXmlAttr(color)}"/>` +
      `</marker>`
    )
  }).join('')

  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}">` +
    (markers ? `<defs>${markers}</defs>` : '') +
    elements.join('') +
    `</svg>`
  )
}

function arrowMarkerId(color: string): string {
  // Deterministic id per color so the same SVG re-serializes byte-identically.
  return `arrow-${color.replace(/[^0-9a-zA-Z]/g, '')}`
}

/** 10 points (5 outer / 5 inner alternating) of a 5-pointed star centered
 *  at (cx, cy) with the first point pointing straight up. Used for both the
 *  canvas draw path and the SVG `<polygon>` serialization, so editor render
 *  and exported markup line up pixel-for-pixel. */
export function starPoints(cx: number, cy: number, outerR: number, innerR: number): Array<[number, number]> {
  const pts: Array<[number, number]> = []
  const SPIKES = 5
  for (let i = 0; i < SPIKES * 2; i++) {
    const r = i % 2 === 0 ? outerR : innerR
    const angle = (i * Math.PI) / SPIKES - Math.PI / 2  // start at 12 o'clock
    pts.push([
      Math.round((cx + r * Math.cos(angle)) * 100) / 100,
      Math.round((cy + r * Math.sin(angle)) * 100) / 100,
    ])
  }
  return pts
}

/** Parse an SVG string back into the editor's shape array. Only elements
 *  with a `data-shape` attribute (i.e. produced by this editor) are
 *  recovered — anything else is silently dropped on the assumption that
 *  it's either a marker definition or a non-editable annotation.
 *
 *  Implementation note: we DELIBERATELY avoid CSS attribute selectors
 *  (`querySelectorAll('[data-shape]')`) here — those work inconsistently
 *  on documents parsed as `image/svg+xml` across browsers (Safari has
 *  historically returned empty results for `data-*` selectors on
 *  namespaced SVG nodes). Walking via `getElementsByTagName('*')` and
 *  reading the attribute manually is universally compatible. */
export function svgToShapes(svgStr: string): Shape[] {
  if (!svgStr || typeof DOMParser === 'undefined') return []

  // Try strict SVG mode first; fall back to lenient text/xml if the strict
  // parse produced a parsererror node. Real browsers emit `<parsererror>`
  // under different namespaces, so just match by local name.
  let doc: Document
  try {
    doc = new DOMParser().parseFromString(svgStr, 'image/svg+xml')
    if (doc.getElementsByTagName('parsererror').length > 0) {
      doc = new DOMParser().parseFromString(svgStr, 'text/xml')
    }
  } catch {
    return []
  }

  const shapes: Shape[] = []
  const all = doc.getElementsByTagName('*')
  for (let i = 0; i < all.length; i++) {
    const el = all[i]
    const type = el.getAttribute('data-shape')
    if (!type) continue

    const stroke = el.getAttribute('stroke') || ''
    const fill = el.getAttribute('fill') || ''
    const widthAttr = el.getAttribute('stroke-width')
    const width = widthAttr ? parseFloat(widthAttr) : 3

    if (type === 'pen') {
      const d = el.getAttribute('d') || ''
      const points: Array<[number, number]> = []
      // Match `M x,y` or `L x,y` (decimal / negative coords supported).
      const re = /[ML]\s*(-?\d+(?:\.\d+)?),\s*(-?\d+(?:\.\d+)?)/g
      let m: RegExpExecArray | null
      while ((m = re.exec(d)) !== null) {
        points.push([parseFloat(m[1]), parseFloat(m[2])])
      }
      if (points.length >= 2) {
        shapes.push({ type: 'pen', points, color: stroke || '#ef4444', width })
      }
    } else if (type === 'rect') {
      shapes.push({
        type: 'rect',
        x: parseFloat(el.getAttribute('x') || '0'),
        y: parseFloat(el.getAttribute('y') || '0'),
        w: parseFloat(el.getAttribute('width') || '0'),
        h: parseFloat(el.getAttribute('height') || '0'),
        color: stroke || '#ef4444',
        width,
      })
    } else if (type === 'arrow') {
      shapes.push({
        type: 'arrow',
        x1: parseFloat(el.getAttribute('x1') || '0'),
        y1: parseFloat(el.getAttribute('y1') || '0'),
        x2: parseFloat(el.getAttribute('x2') || '0'),
        y2: parseFloat(el.getAttribute('y2') || '0'),
        color: stroke || '#ef4444',
        width,
      })
    } else if (type === 'text') {
      const sizeAttr = el.getAttribute('font-size')
      const size = sizeAttr ? parseFloat(sizeAttr) : 16
      // SVG y was baseline = top + size; recover top.
      const baselineY = parseFloat(el.getAttribute('y') || '0')
      shapes.push({
        type: 'text',
        x: parseFloat(el.getAttribute('x') || '0'),
        y: baselineY - size,
        text: el.textContent || '',
        color: fill || '#ef4444',
        size,
      })
    } else if (type === 'star') {
      // Star shape parameters live on data attributes; the `points` attribute
      // is derived and not needed to reconstruct the shape.
      shapes.push({
        type: 'star',
        x: parseFloat(el.getAttribute('data-cx') || '0'),
        y: parseFloat(el.getAttribute('data-cy') || '0'),
        size: parseFloat(el.getAttribute('data-size') || '20'),
        color: fill || stroke || '#10b981',
      })
    }
  }

  return shapes
}

/**
 * Universal "give me something I can put in an <img src=> or <a href=>"
 * helper. For sidecar URIs, returns the rendered flat PNG; for everything
 * else, returns the value unchanged. Use this anywhere outside the markup
 * editor — the editor needs the raw sidecar to access shapes.
 */
export function getDisplayableSrc(src: string): string {
  if (!isSidecar(src)) return src
  const p = unwrapSidecar(src)
  return p?.rendered ?? src
}

export function isImageSrc(src: string): boolean {
  if (!src) return false
  if (isBlobRef(src)) {
    const p = parseBlobRef(src)
    return !!p && (
      (p.contentType?.startsWith('image/') ?? false) ||
      /\.(png|jpg|jpeg|gif|webp|svg|bmp)(\?|$)/i.test(p.filename ?? '')
    )
  }
  if (isSidecar(src)) return true
  if (/^data:image\//i.test(src)) return true
  // Raw `<svg>…</svg>` XML stored directly in a column counts as an image
  // for cell-rendering purposes (display surfaces wrap it via
  // svgValueToDisplayUri before passing to <img src=>).
  if (src.trimStart().startsWith('<svg')) return true
  return /\.(png|jpg|jpeg|gif|webp|svg|bmp)(\?|$)/i.test(src)
}

/** Detect a self-contained Pike SVG value (`data:image/svg+xml;…;base64,…`
 *  or a literal `<svg …>…</svg>` string). Used by the SVG-column cell to
 *  distinguish between "ready-to-render" and "needs conversion from a
 *  raw image upload". */
export function isStandaloneSvg(src: string): boolean {
  if (!src) return false
  if (/^data:image\/svg\+xml/i.test(src)) return true
  return src.trimStart().startsWith('<svg')
}

/** Convert an `svg`-column field value into something an `<img src=>` can
 *  render directly. Accepts either the raw `<svg>…</svg>` XML form (the
 *  canonical storage format — human-readable in the DB, no base64 outer
 *  layer) or a `data:image/svg+xml;…` URI (legacy / external imports).
 *
 *  For raw SVG, we URL-encode and wrap as `data:image/svg+xml;utf8,…`.
 *  Browsers render that inline, and because SVG bodies are mostly ASCII —
 *  base64-embedded raster bytes included — the encoded form ends up only
 *  a few percent bigger than the raw XML, vs the ~33% expansion the
 *  base64 form would add. Memory footprint is identical to passing the
 *  raw string directly. */
export function svgValueToDisplayUri(value: string): string {
  if (!value) return ''
  if (/^data:image\/svg\+xml/i.test(value)) return value
  if (value.trimStart().startsWith('<svg')) {
    return `data:image/svg+xml;utf8,${encodeURIComponent(value)}`
  }
  return value
}

/** Build a self-contained SVG document that wraps a raster image plus
 *  editor markings into one file. Stored as the value of an `svg` column
 *  (`data:image/svg+xml;name=…;base64,…`). The original raster is embedded
 *  as a base64 `<image>` element so the SVG can be rendered anywhere
 *  without external assets — drop into a browser, Inkscape, Figma, or
 *  any image library and it just works. */
export function wrapAsStandaloneSvg(
  originalDataUri: string,
  shapes: Shape[],
  width: number,
  height: number,
): string {
  const shapesSvg = shapesToSvgBody(shapes)
  const arrowMarkers = collectArrowMarkers(shapes)
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" ` +
    `width="${width}" height="${height}">` +
    (arrowMarkers ? `<defs>${arrowMarkers}</defs>` : '') +
    `<image href="${escapeXmlAttr(originalDataUri)}" x="0" y="0" ` +
    `width="${width}" height="${height}" preserveAspectRatio="none" ` +
    `data-original="true"/>` +
    shapesSvg +
    `</svg>`
  )
}

/** Encode an SVG document string into a `data:image/svg+xml;name=…;base64,…`
 *  URI suitable for storing in an `svg` column. */
export function svgToDataUri(svg: string, name: string): string {
  const bytes = new TextEncoder().encode(svg)
  let bin = ''
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i])
  const finalName = name.match(/\.svg$/i) ? name : `${name.replace(/\.[^.]+$/, '')}.svg`
  return `data:image/svg+xml;name=${encodeURIComponent(finalName)};base64,${btoa(bin)}`
}

/** Extract the original `<image>` data URI from a Pike standalone-SVG
 *  value. Returns null if there's no embedded image (e.g. SVG with only
 *  vector markings — uncommon for an svg-column value). */
export function extractOriginalFromSvg(svgStr: string): string | null {
  if (!svgStr || typeof DOMParser === 'undefined') return null
  let doc: Document
  try {
    doc = new DOMParser().parseFromString(unwrapSvgDataUri(svgStr), 'image/svg+xml')
    if (doc.getElementsByTagName('parsererror').length > 0) return null
  } catch {
    return null
  }
  const images = doc.getElementsByTagName('image')
  for (let i = 0; i < images.length; i++) {
    const el = images[i]
    // Prefer the element flagged `data-original` (the editor always sets it);
    // fall back to the first <image> if not flagged.
    const href = el.getAttribute('href') || el.getAttribute('xlink:href') || ''
    if (el.getAttribute('data-original') === 'true') return href || null
  }
  if (images.length > 0) {
    return (
      images[0].getAttribute('href') ||
      images[0].getAttribute('xlink:href') ||
      null
    )
  }
  return null
}

/** Unwrap an `svg`-column value into its raw `<svg>…</svg>` string.
 *  Accepts either the base64 data URI form or a literal SVG document. */
export function unwrapSvgDataUri(value: string): string {
  if (/^data:image\/svg\+xml/i.test(value)) {
    const idx = value.indexOf('base64,')
    if (idx === -1) {
      // Inline-encoded (rare): `data:image/svg+xml,<urlencoded>`
      const comma = value.indexOf(',')
      return comma >= 0 ? decodeURIComponent(value.slice(comma + 1)) : ''
    }
    const b64 = value.slice(idx + 'base64,'.length)
    try {
      const bin = atob(b64)
      const bytes = new Uint8Array(bin.length)
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
      return new TextDecoder().decode(bytes)
    } catch {
      return ''
    }
  }
  return value
}

// Body-only SVG (no <svg> root, no <defs>) — shared between the standalone
// SVG writer and the legacy sidecar-format `shapesToSvg`. Refactored out so
// both wrappers serialize shape elements byte-identically.
function shapesToSvgBody(shapes: Shape[]): string {
  const out: string[] = []
  for (const s of shapes) {
    if (s.type === 'pen') {
      if (s.points.length < 2) continue
      const d = s.points.map(([x, y], i) => `${i === 0 ? 'M' : 'L'} ${x},${y}`).join(' ')
      out.push(
        `<path data-shape="pen" d="${d}" fill="none" stroke="${escapeXmlAttr(s.color)}" ` +
        `stroke-width="${s.width}" stroke-linecap="round" stroke-linejoin="round"/>`,
      )
    } else if (s.type === 'rect') {
      const x = Math.min(s.x, s.x + s.w)
      const y = Math.min(s.y, s.y + s.h)
      const w = Math.abs(s.w)
      const h = Math.abs(s.h)
      out.push(
        `<rect data-shape="rect" x="${x}" y="${y}" width="${w}" height="${h}" ` +
        `fill="none" stroke="${escapeXmlAttr(s.color)}" stroke-width="${s.width}"/>`,
      )
    } else if (s.type === 'arrow') {
      const markerId = arrowMarkerId(s.color)
      out.push(
        `<line data-shape="arrow" x1="${s.x1}" y1="${s.y1}" x2="${s.x2}" y2="${s.y2}" ` +
        `stroke="${escapeXmlAttr(s.color)}" stroke-width="${s.width}" ` +
        `marker-end="url(#${markerId})"/>`,
      )
    } else if (s.type === 'text') {
      const baselineY = s.y + s.size
      out.push(
        `<text data-shape="text" x="${s.x}" y="${baselineY}" font-family="sans-serif" ` +
        `font-size="${s.size}" fill="${escapeXmlAttr(s.color)}">${escapeXmlText(s.text)}</text>`,
      )
    } else if (s.type === 'star') {
      const pts = starPoints(s.x, s.y, s.size, s.size * 0.4)
      const pointsAttr = pts.map(([x, y]) => `${x},${y}`).join(' ')
      out.push(
        `<polygon data-shape="star" data-cx="${s.x}" data-cy="${s.y}" data-size="${s.size}" ` +
        `points="${pointsAttr}" fill="${escapeXmlAttr(s.color)}" ` +
        `stroke="${escapeXmlAttr(s.color)}" stroke-width="1" stroke-linejoin="round"/>`,
      )
    }
  }
  return out.join('')
}

/** Load a data URI / URL as an Image to measure its natural width/height.
 *  Used by the SVG-column upload path so the wrapper SVG carries a
 *  pixel-accurate viewBox. */
export function measureImage(src: string): Promise<{ width: number; height: number }> {
  return new Promise((resolve, reject) => {
    const img = new Image()
    img.crossOrigin = 'anonymous'
    img.onload = () => resolve({ width: img.naturalWidth, height: img.naturalHeight })
    img.onerror = () => reject(new Error('image load failed'))
    img.src = src
  })
}

/** Convert any image data URI (jpg/png/webp/...) to a standalone Pike SVG
 *  value with no markings. Used when a user uploads a raster file to an
 *  `svg` column so the stored value is consistently a raw `<svg>…</svg>`
 *  document regardless of the source format. `fileName` is kept around in
 *  the function signature for symmetry, but the SVG body doesn't embed it
 *  — the field value IS the SVG document. */
export async function rasterToStandaloneSvg(
  rasterDataUri: string,
  _fileName: string,
): Promise<string> {
  const { width, height } = await measureImage(rasterDataUri)
  return wrapAsStandaloneSvg(rasterDataUri, [], width || 1, height || 1)
}

function collectArrowMarkers(shapes: Shape[]): string {
  const colors = new Set<string>()
  for (const s of shapes) {
    if (s.type === 'arrow') colors.add(s.color)
  }
  return Array.from(colors).map((color) => {
    const id = arrowMarkerId(color)
    return (
      `<marker id="${id}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" ` +
      `markerHeight="6" orient="auto-start-reverse">` +
      `<path d="M 0,0 L 10,5 L 0,10 z" fill="${escapeXmlAttr(color)}"/>` +
      `</marker>`
    )
  }).join('')
}

export function isPdfSrc(src: string): boolean {
  if (!src) return false
  if (isBlobRef(src)) {
    const p = parseBlobRef(src)
    return !!p && (p.contentType === 'application/pdf' || /\.pdf(\?|$)/i.test(p.filename ?? ''))
  }
  if (/^data:application\/pdf/i.test(src)) return true
  return /\.pdf(\?|$)/i.test(src)
}

// OOXML Word documents only (.docx) — legacy binary .doc is excluded because
// the client-side renderer (docx-preview) can't parse it.
const DOCX_CONTENT_TYPE =
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document'

export function isDocxSrc(src: string): boolean {
  if (!src) return false
  if (isBlobRef(src)) {
    const p = parseBlobRef(src)
    return !!p && (p.contentType === DOCX_CONTENT_TYPE || /\.docx(\?|$)/i.test(p.filename ?? ''))
  }
  if (/^data:application\/vnd\.openxmlformats-officedocument\.wordprocessingml/i.test(src)) return true
  return /\.docx(\?|$)/i.test(src)
}

/** Allow-list the schemes a download/open anchor may point at. Cell values
 *  are arbitrary user-writable strings, so an unfiltered `href={value}` is a
 *  stored-XSS vector — a value like `javascript:…().png` passes the
 *  extension-based type sniffs and would execute when clicked. Returns
 *  undefined (anchor renders inert) for anything but http(s)/data/blob. */
export function safeDownloadHref(src: string): string | undefined {
  return /^(https?:|data:|blob:)/i.test(src) ? src : undefined
}

export function embedFilename(rawDataUri: string, name: string): string {
  if (!rawDataUri.startsWith('data:')) return rawDataUri
  if (rawDataUri.includes(';name=')) return rawDataUri
  return rawDataUri.replace('base64,', `name=${encodeURIComponent(name)};base64,`)
}

export function extractFilename(src: string, fallback = 'file'): string {
  if (!src) return fallback
  if (isBlobRef(src)) {
    return parseBlobRef(src)?.filename ?? fallback
  }
  if (src.startsWith('data:')) {
    const m = src.match(/name=([^;]+)/)
    return m ? decodeURIComponent(m[1]) : 'attachment'
  }
  if (src.startsWith('http://') || src.startsWith('https://')) {
    return src.split('/').pop()?.split('?')[0] ?? fallback
  }
  // Raw SVG XML stored directly in the column — the field value itself is
  // the SVG document. No filename is embedded, so fall back to a generic
  // name; users can still rename via the browser save-as dialog.
  if (src.trimStart().startsWith('<svg')) return 'image.svg'
  return src || fallback
}
