/** Read `manifest.json` out of a Pike export without a zip library.
 *
 *  The backend writes the manifest as the FIRST entry of the archive and with
 *  no compression (`ZIP_STORED` — see `backend/app/services/export_bundle.py`).
 *  That makes it readable from the head of the file: parse the local file
 *  header at offset 0, skip the name and extra fields, and the next `size`
 *  bytes are the JSON verbatim.
 *
 *  Why bother: a bundle can be hundreds of megabytes of records and files, but
 *  the import screen only needs the manifest. Without this the browser would
 *  either pull in an inflate implementation or upload the whole file just to
 *  find out what is in it — which is exactly what the old `/import/check` did.
 */

/** First four bytes of a ZIP local file header. */
const ZIP_MAGIC = [0x50, 0x4b, 0x03, 0x04]

/** Local file header is 30 bytes before the variable-length name/extra. */
const LFH_SIZE = 30

/** How much of the head to slice. The manifest of a large app is tens of KB;
 *  this is generous and still a single small read. */
const HEAD_BYTES = 4 * 1024 * 1024

export async function isZipFile(file: File): Promise<boolean> {
  const head = new Uint8Array(await file.slice(0, 4).arrayBuffer())
  return ZIP_MAGIC.every((b, i) => head[i] === b)
}

/** Read the manifest from a `.zip` export, or throw a message fit to show. */
export async function readZipManifest(file: File): Promise<Record<string, unknown>> {
  const head = new Uint8Array(await file.slice(0, HEAD_BYTES).arrayBuffer())
  if (head.length < LFH_SIZE || !ZIP_MAGIC.every((b, i) => head[i] === b)) {
    throw new Error('This file is not a Pike export bundle.')
  }
  const view = new DataView(head.buffer, head.byteOffset, head.byteLength)

  const flags = view.getUint16(6, true)
  const method = view.getUint16(8, true)
  const compressedSize = view.getUint32(18, true)
  const nameLen = view.getUint16(26, true)
  const extraLen = view.getUint16(28, true)
  const nameStart = LFH_SIZE
  const name = new TextDecoder().decode(head.subarray(nameStart, nameStart + nameLen))

  if (name !== 'manifest.json') {
    // Every bundle this app produces puts the manifest first. Anything else is
    // either not ours or was rewritten by another zip tool.
    throw new Error('This archive is not a Pike app export — manifest.json is not its first entry.')
  }
  if (method !== 0) {
    throw new Error('This export uses an unexpected compression format and cannot be previewed.')
  }
  // Bit 3 means the sizes live in a trailing data descriptor rather than the
  // header, so the length here is a zero we must not trust.
  if (flags & 0x08 || compressedSize === 0) {
    throw new Error('This export does not declare its manifest size and cannot be previewed.')
  }

  const dataStart = nameStart + nameLen + extraLen
  const dataEnd = dataStart + compressedSize
  const bytes =
    dataEnd <= head.length
      ? head.subarray(dataStart, dataEnd)
      : new Uint8Array(await file.slice(dataStart, dataEnd).arrayBuffer())

  try {
    return JSON.parse(new TextDecoder().decode(bytes)) as Record<string, unknown>
  } catch {
    throw new Error("This export's manifest is not valid JSON.")
  }
}

/** Read the manifest from either container: a v1.1 `.zip` or a v1.0 `.json`.
 *  Detection is by content, so a renamed download still works. */
export async function readBundleManifest(file: File): Promise<Record<string, unknown>> {
  if (await isZipFile(file)) return readZipManifest(file)
  const text = await file.text()
  try {
    const parsed = JSON.parse(text)
    if (!parsed || typeof parsed !== 'object') throw new Error('not an object')
    return parsed as Record<string, unknown>
  } catch {
    throw new Error('Could not read this file as a Pike export (.zip or .json).')
  }
}

/** Human-readable byte size for the export/import previews. */
export function formatBytes(bytes: number): string {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  const i = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)))
  const value = bytes / 1024 ** i
  return `${value >= 10 || i === 0 ? Math.round(value) : value.toFixed(1)} ${units[i]}`
}
