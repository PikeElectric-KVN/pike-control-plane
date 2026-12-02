/**
 * Files carried by a paste or a drop — a screenshot copied to the clipboard,
 * an image copied from a web page or another app, or files copied / dragged
 * from the file manager. Chat composers attach these exactly as if they had
 * been picked with the paperclip.
 *
 * Browsers name a pasted image `image.png` every time; those get a timestamped
 * name so two pasted screenshots can be told apart in the chat.
 */
import type React from 'react'

export function filesFromEvent(e: React.ClipboardEvent | React.DragEvent): File[] {
  const dt = 'clipboardData' in e ? e.clipboardData : e.dataTransfer
  if (!dt) return []
  let files = Array.from(dt.files ?? [])
  if (files.length === 0 && dt.items) {
    files = Array.from(dt.items)
      .filter((i) => i.kind === 'file')
      .map((i) => i.getAsFile())
      .filter((f): f is File => !!f)
  }
  return files.map(renamePasted)
}

function renamePasted(f: File): File {
  if (!/^image\.(png|jpe?g|gif|webp)$/i.test(f.name)) return f
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  const stamp = `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`
  const ext = f.name.split('.').pop()
  return new File([f], `pasted-image-${stamp}.${ext}`, { type: f.type, lastModified: f.lastModified })
}
