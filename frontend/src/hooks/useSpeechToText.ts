import { useCallback, useEffect, useRef, useState } from 'react'

/** Shared Web Speech API integration for chat composers.
 *
 * Why a hook: three different chat surfaces (AgentChatWidget, AIChatPage,
 * AgentBuilderPage) all need the same dictate-into-textarea behavior. Living
 * in one place keeps the start/stop lifecycle, interim-vs-final transcript
 * handling, and onError reporting consistent.
 *
 * Behavior:
 *  - `start()` snapshots the current textarea value as the "base", then
 *    appends interim transcripts live to it via `onText` for feedback.
 *  - Final transcripts get committed into the base so they survive the
 *    next interim flush (otherwise live edits would overwrite committed
 *    words).
 *  - `supported` is false on Firefox and any browser that doesn't expose
 *    SpeechRecognition — caller should hide the mic button in that case.
 */
export interface UseSpeechToTextOptions {
  /** Called every time the merged (base + interim) text changes. */
  onText: (text: string) => void
  /** Called once with a human-readable message on error (mic denied, etc). */
  onError?: (message: string) => void
}

export interface UseSpeechToText {
  /** Whether the browser exposes SpeechRecognition at all. */
  supported: boolean
  /** Whether we're currently listening for speech. */
  isRecording: boolean
  /** Begin recognition. `currentText` is the textarea value at start. */
  start: (currentText: string) => void
  /** Stop recognition. Safe to call even if not running. */
  stop: () => void
}

export function useSpeechToText({ onText, onError }: UseSpeechToTextOptions): UseSpeechToText {
  const recognitionRef = useRef<any>(null)
  const baseRef = useRef<string>('')
  const [isRecording, setIsRecording] = useState(false)

  // Keep the callbacks in refs so the SpeechRecognition handlers always see
  // the latest versions without us having to recreate the recognition object.
  const onTextRef = useRef(onText)
  const onErrorRef = useRef(onError)
  useEffect(() => { onTextRef.current = onText }, [onText])
  useEffect(() => { onErrorRef.current = onError }, [onError])

  const supported =
    typeof window !== 'undefined' &&
    Boolean((window as any).SpeechRecognition || (window as any).webkitSpeechRecognition)

  const stop = useCallback(() => {
    recognitionRef.current?.stop()
  }, [])

  const start = useCallback((currentText: string) => {
    if (!supported || recognitionRef.current) return
    const Ctor = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition
    const recognition = new Ctor()
    recognition.lang = (typeof navigator !== 'undefined' && navigator.language) || 'en-US'
    recognition.continuous = true
    recognition.interimResults = true
    baseRef.current = currentText

    recognition.onresult = (event: any) => {
      let interim = ''
      let final = ''
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const r = event.results[i]
        if (r.isFinal) final += r[0].transcript
        else interim += r[0].transcript
      }
      if (final) {
        baseRef.current = `${baseRef.current} ${final}`.replace(/\s+/g, ' ').trim()
      }
      const merged = interim
        ? `${baseRef.current} ${interim}`.replace(/\s+/g, ' ').trim()
        : baseRef.current
      onTextRef.current(merged)
    }
    recognition.onerror = (event: any) => {
      setIsRecording(false)
      if (event?.error === 'not-allowed' || event?.error === 'service-not-allowed') {
        onErrorRef.current?.(
          'Microphone permission was denied. Enable it in your browser settings to dictate messages.',
        )
      }
    }
    recognition.onend = () => {
      setIsRecording(false)
      recognitionRef.current = null
    }
    recognitionRef.current = recognition
    setIsRecording(true)
    try {
      recognition.start()
    } catch {
      // start() throws if a recognition is already running — treat as a no-op stop.
      recognition.stop()
      setIsRecording(false)
      recognitionRef.current = null
    }
  }, [supported])

  // Best-effort cleanup so the mic LED doesn't stay on after navigation.
  useEffect(() => {
    return () => {
      recognitionRef.current?.stop()
    }
  }, [])

  return { supported, isRecording, start, stop }
}
