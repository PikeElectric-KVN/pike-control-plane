import { Paperclip } from 'lucide-react'
import { AttachmentImage } from '@/components/tables/AttachmentImage'
import { extractFilename, getDisplayableSrc, isBlobRef } from '@/components/tables/fileAttachmentUtils'
import { useAttachmentAppId } from '@/components/tables/AttachmentContext'
import { parseCommentBody } from './commentTokens'

/** Renders a stored comment body — see `commentTokens.ts` for the token forms. */

function Mention({ name }: { name: string }) {
  return <span className="rounded bg-primary/10 text-primary px-1 py-px font-medium">@{name}</span>
}

function Attachment({ name, src, image, appId }: { name: string; src: string; image: boolean; appId?: string }) {
  if (image) {
    return (
      <span className="block my-1">
        <AttachmentImage
          appId={appId}
          value={src}
          alt={name}
          className="max-h-40 rounded border border-border object-contain"
        />
      </span>
    )
  }
  // Non-images can't be previewed inline, and a blob ref isn't a URL the
  // browser can follow either, so it reads as a chip rather than a dead link.
  const href = isBlobRef(src) ? undefined : getDisplayableSrc(src)
  const label = name || extractFilename(src, 'file')
  const inner = (
    <>
      <Paperclip className="h-3 w-3 shrink-0" />
      <span className="truncate max-w-[180px]">{label}</span>
    </>
  )
  const cls = 'inline-flex items-center gap-1 rounded border border-border bg-muted/40 px-1.5 py-0.5 text-[11px] align-middle'
  return href
    ? <a href={href} target="_blank" rel="noreferrer" className={`${cls} hover:border-primary/50`}>{inner}</a>
    : <span className={cls}>{inner}</span>
}

export function CommentBodyText({ content, appId: appIdProp }: { content: string; appId?: string }) {
  // Blob attachments need the owning app to resolve; every surface that renders
  // comments sits inside the provider, so the prop is only an override.
  const ctxAppId = useAttachmentAppId()
  const appId = appIdProp ?? ctxAppId
  return (
    <>
      {parseCommentBody(content).map((seg, i) => {
        if (seg.kind === 'text') return <span key={i}>{seg.text}</span>
        if (seg.kind === 'mention') return <Mention key={i} name={seg.name} />
        return <Attachment key={i} name={seg.name} src={seg.src} image={seg.image} appId={appId} />
      })}
    </>
  )
}
