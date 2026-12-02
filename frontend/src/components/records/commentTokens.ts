/**
 * Comment bodies are plain text plus two tokens, both written by the composer
 * and never typed by hand:
 *
 *   @[Display Name](user-id)   a mention — the id travels with the text, so the
 *                              server never has to guess who was meant
 *   ![name](ref) / [name](ref) an attachment (image / file), where `ref` is a
 *                              `pikeblob:` reference or an embedded data URI
 *
 * Everything else is literal text, so a comment can't inject markup.
 */

const MENTION_RE = /@\[([^\]]*)\]\(([0-9a-fA-F-]{36})\)/
const ATTACHMENT_RE = /(!?)\[([^\]]*)\]\((pikeblob:[^)\s]+|data:[^)\s]+|https?:\/\/[^)\s]+)\)/
// One pass over the text needs both, so alternate them and keep the group
// offsets straight: 1-2 are the mention, 3-5 the attachment.
const TOKEN_RE = new RegExp(`${MENTION_RE.source}|${ATTACHMENT_RE.source}`, 'g')

export type CommentSegment =
  | { kind: 'text'; text: string }
  | { kind: 'mention'; name: string; userId: string }
  | { kind: 'attachment'; name: string; src: string; image: boolean }

export function mentionToken(name: string, userId: string): string {
  return `@[${name}](${userId})`
}

export function attachmentToken(name: string, ref: string, isImage: boolean): string {
  return `${isImage ? '!' : ''}[${name}](${ref})`
}

/** Split a stored comment body into renderable segments. */
export function parseCommentBody(content: string): CommentSegment[] {
  const out: CommentSegment[] = []
  let last = 0
  let m: RegExpExecArray | null
  TOKEN_RE.lastIndex = 0
  while ((m = TOKEN_RE.exec(content)) !== null) {
    if (m.index > last) out.push({ kind: 'text', text: content.slice(last, m.index) })
    if (m[2]) out.push({ kind: 'mention', name: m[1], userId: m[2] })
    else out.push({ kind: 'attachment', name: m[4], src: m[5], image: m[3] === '!' })
    last = m.index + m[0].length
  }
  if (last < content.length) out.push({ kind: 'text', text: content.slice(last) })
  return out
}

/** Plain-text form for previews (reply summaries, notifications). */
export function commentPlainText(content: string): string {
  return parseCommentBody(content)
    .map((s) => {
      if (s.kind === 'text') return s.text
      if (s.kind === 'mention') return `@${s.name}`
      return `[${s.name || (s.image ? 'image' : 'file')}]`
    })
    .join('')
}
