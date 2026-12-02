import { useCallback, useEffect, useRef, useState } from 'react'
import { useSpeechToText } from './useSpeechToText'
import { aiApi, type VoiceFieldMeta } from '@/api/ai'

/**
 * Voice-to-fill for forms. Composes the shared Web Speech API hook
 * (useSpeechToText) with the backend transcript→fields LLM endpoint:
 *
 *   start() → dictate → stop() → LLM maps the transcript to field values
 *   (by label) → values are coerced per field type → onApplyPatch(patch).
 *
 * Online-only: the LLM call needs the network and SpeechRecognition is
 * unavailable on Firefox — callers hide the mic when `supported` is false or
 * the device is offline.
 */

/** Field types the voice fill targets. Picker/relation/file/computed types are
 *  excluded — they need ids/uploads the user can't reliably dictate. */
export const FILLABLE_VOICE_TYPES = new Set<string>([
  'text', 'number', 'currency', 'date', 'datetime', 'boolean',
  'email', 'url', 'phone', 'rich_text', 'select', 'multi_select',
])

export interface UseVoiceFormFillOptions {
  appId: string
  /** Metadata for the currently visible, fillable fields. */
  fields: VoiceFieldMeta[]
  /** Called with the coerced field_id → value patch to merge into form state. */
  onApplyPatch: (patch: Record<string, string>) => void
}

export interface UseVoiceFormFill {
  supported: boolean
  isRecording: boolean
  isParsing: boolean
  error: string | null
  start: () => void
  stop: () => void
}

/** Client-side coercion of an LLM value before it lands in form state. Returns
 *  null to skip a value that doesn't fit the field type (defensive — the model
 *  is instructed to normalize, this is the backstop). */
function coerceValue(value: string, fieldType: string, options: string[]): string | null {
  const v = (value ?? '').trim()
  if (!v) return null
  switch (fieldType) {
    case 'boolean': {
      const lo = v.toLowerCase()
      if (['true', 'yes', '1', 'on'].includes(lo)) return 'true'
      if (['false', 'no', '0', 'off'].includes(lo)) return 'false'
      return null
    }
    case 'number':
    case 'currency': {
      const n = parseFloat(v.replace(/[^0-9.-]/g, ''))
      return isNaN(n) ? null : String(n)
    }
    case 'date':
      return /^\d{4}-\d{2}-\d{2}$/.test(v) ? v : null
    case 'datetime':
      return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(v) ? v.slice(0, 16) : null
    case 'select': {
      if (options.length === 0) return v
      const m = options.find((o) => o.toLowerCase() === v.toLowerCase())
      return m ?? null
    }
    case 'multi_select': {
      if (options.length === 0) return v
      const parts = v.split(',').map((s) => s.trim()).filter(Boolean)
      const valid = parts.filter((p) => options.some((o) => o.toLowerCase() === p.toLowerCase()))
      return valid.length ? valid.join(',') : null
    }
    default:
      return v
  }
}

export function useVoiceFormFill({ appId, fields, onApplyPatch }: UseVoiceFormFillOptions): UseVoiceFormFill {
  const transcriptRef = useRef('')
  const wasRecordingRef = useRef(false)
  const [isParsing, setIsParsing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Keep latest fields/callback in refs so the stop-edge effect (which runs off
  // the isRecording transition) always sees current values without re-binding.
  const fieldsRef = useRef(fields)
  const onApplyPatchRef = useRef(onApplyPatch)
  useEffect(() => { fieldsRef.current = fields }, [fields])
  useEffect(() => { onApplyPatchRef.current = onApplyPatch }, [onApplyPatch])

  const { supported, isRecording, start: startSpeech, stop: stopSpeech } = useSpeechToText({
    onText: (text) => { transcriptRef.current = text },
    onError: (msg) => setError(msg),
  })

  // On the isRecording true→false edge, send the accumulated transcript to the LLM.
  useEffect(() => {
    if (wasRecordingRef.current && !isRecording) {
      const transcript = transcriptRef.current.trim()
      transcriptRef.current = ''
      const fieldList = fieldsRef.current
      if (transcript && fieldList.length > 0) {
        setIsParsing(true)
        setError(null)
        aiApi
          .parseVoiceTranscript(appId, transcript, fieldList)
          .then((result) => {
            if (result.error) { setError(result.error); return }
            const coerced: Record<string, string> = {}
            for (const [fieldId, rawVal] of Object.entries(result.values ?? {})) {
              const meta = fieldList.find((f) => f.field_id === fieldId)
              if (!meta) continue
              const v = coerceValue(String(rawVal), meta.field_type, meta.options ?? [])
              if (v !== null) coerced[fieldId] = v
            }
            if (Object.keys(coerced).length > 0) onApplyPatchRef.current(coerced)
            else setError('No fields could be matched from what you said.')
          })
          .catch((err) => setError((err as Error)?.message ?? 'Voice fill failed. Please try again.'))
          .finally(() => setIsParsing(false))
      }
    }
    wasRecordingRef.current = isRecording
  }, [isRecording, appId])

  const start = useCallback(() => {
    setError(null)
    transcriptRef.current = ''
    startSpeech('')
  }, [startSpeech])

  const stop = useCallback(() => { stopSpeech() }, [stopSpeech])

  return { supported, isRecording, isParsing, error, start, stop }
}
