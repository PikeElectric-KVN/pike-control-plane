import { useFileUrl } from './useFileUrl'
import { getDisplayableSrc, svgValueToDisplayUri, isBlobRef, isStandaloneSvg } from './fileAttachmentUtils'

/**
 * Renders an attachment thumbnail/preview from either an embedded cell value or
 * a blob reference. Resolves blob refs to a URL (with a spinner); embedded
 * values go straight through the existing display helpers. Used everywhere a
 * file/SVG cell shows an <img>.
 */
export function AttachmentImage({
  appId,
  value,
  alt,
  className,
}: {
  appId: string | undefined
  value: string
  alt?: string
  className?: string
}) {
  const isBlob = isBlobRef(value)
  const { url, isResolving } = useFileUrl(appId, value)

  // Embedded: use the existing transforms (raw <svg> → data URI, sidecar →
  // rendered PNG). Blob: the resolved URL points straight at the file.
  const src = isBlob
    ? url
    : isStandaloneSvg(value)
      ? svgValueToDisplayUri(value)
      : getDisplayableSrc(value)

  if (isBlob && isResolving) {
    return <div className={`animate-pulse bg-muted ${className ?? ''}`} aria-label="Loading image" />
  }
  if (!src) {
    return <div className={`bg-muted ${className ?? ''}`} aria-label="No image" />
  }
  return <img src={src} alt={alt ?? ''} className={className} />
}
