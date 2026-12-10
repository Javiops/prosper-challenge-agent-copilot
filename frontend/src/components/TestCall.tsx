import { useCallback, useEffect, useRef, useState } from 'react'
import { PipecatClient } from '@pipecat-ai/client-js'
import { SmallWebRTCTransport } from '@pipecat-ai/small-webrtc-transport'
import type { AgentConfig, Turn } from '../types'
import { Spinner } from './Busy'

export type CallState = 'idle' | 'connecting' | 'live' | 'ended' | 'error'

/** Places a browser test call against the agent currently in the editor (even unsaved). */
export function useTestCall(onEnded: () => void) {
  const [state, setState] = useState<CallState>('idle')
  const [error, setError] = useState<string | null>(null)
  const [turns, setTurns] = useState<Turn[]>([])
  const [node, setNode] = useState<string | null>(null)
  const [visited, setVisited] = useState<string[]>([])
  const [latency, setLatency] = useState<number | null>(null)
  const [botSpeaking, setBotSpeaking] = useState(false)
  const [userSpeaking, setUserSpeaking] = useState(false)
  const client = useRef<PipecatClient | null>(null)
  const audio = useRef<HTMLAudioElement | null>(null)
  const nodeRef = useRef<string | null>(null)
  const seen = useRef<Set<string>>(new Set())

  const pushAgentText = useCallback((text: string) => {
    setTurns((t) => {
      const last = t[t.length - 1]
      if (last && last.role === 'agent' && last.node === nodeRef.current) {
        // The bot reports the same text more than once (when it is generated and
        // as it is spoken): only append what we don't have yet.
        if (last.text.includes(text)) return t
        return [...t.slice(0, -1), { ...last, text: `${last.text} ${text}`.trim() }]
      }
      return [...t, { role: 'agent', text, node: nodeRef.current }]
    })
  }, [])

  const start = useCallback(async (agentId: string, config: AgentConfig) => {
    seen.current = new Set()
    setError(null); setTurns([]); setVisited([]); setNode(null); setLatency(null); nodeRef.current = null
    setState('connecting')
    const pc = new PipecatClient({
      transport: new SmallWebRTCTransport(),
      enableMic: true,
      enableCam: false,
      callbacks: {
        onBotReady: () => setState('live'),
        onDisconnected: () => { setState((s) => (s === 'error' ? s : 'ended')); setBotSpeaking(false); setUserSpeaking(false); setTimeout(onEnded, 1500) },
        onError: (m) => { setError(String((m as { data?: { message?: string } }).data?.message ?? 'Call error')); },
        onTrackStarted: (track, participant) => {
          if (track.kind === 'audio' && !participant?.local) {
            if (!audio.current) { audio.current = new Audio(); audio.current.autoplay = true }
            audio.current.srcObject = new MediaStream([track])
          }
        },
        onUserTranscript: (d) => {
          if (!d.final || !d.text.trim()) return
          setTurns((t) => {
            const last = t[t.length - 1]
            if (last && last.role === 'caller') return [...t.slice(0, -1), { ...last, text: `${last.text} ${d.text}`.trim() }]
            return [...t, { role: 'caller', text: d.text }]
          })
        },
        onBotOutput: (d) => {
          const type = (d.output_type ?? '') as string
          if (type === 'word' || !d.text?.trim()) return
          const key = `${d.segment_id ?? ''}|${d.text.trim()}`
          if (seen.current.has(key)) return
          seen.current.add(key)
          pushAgentText(d.text.trim())
        },
        onServerMessage: (m: { type?: string; node?: string; seconds?: number }) => {
          if (m?.type === 'latency' && typeof m.seconds === 'number') setLatency(m.seconds)
          if (m?.type === 'node_changed' && m.node) {
            nodeRef.current = m.node
            setNode(m.node)
            setVisited((v) => (v.includes(m.node!) ? v : [...v, m.node!]))
          }
        },
        onBotStartedSpeaking: () => setBotSpeaking(true),
        onBotStoppedSpeaking: () => setBotSpeaking(false),
        onUserStartedSpeaking: () => setUserSpeaking(true),
        onUserStoppedSpeaking: () => setUserSpeaking(false),
      },
    })
    client.current = pc
    try {
      await pc.connect({ webrtcRequestParams: { endpoint: '/api/offer', requestData: { agent_id: agentId, config } } } as never)
    } catch (e) {
      setState('error')
      setError(e instanceof Error ? e.message : String(e))
    }
  }, [onEnded, pushAgentText])

  const stop = useCallback(async () => {
    try { await client.current?.disconnect() } catch { /* already closed */ }
    client.current = null
    setState('ended')
  }, [])

  useEffect(() => () => { client.current?.disconnect() }, [])

  return { state, error, turns, node, visited, latency, botSpeaking, userSpeaking, start, stop }
}

export function CallPanel({ call, onClose }: { call: ReturnType<typeof useTestCall>; onClose: () => void }) {
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => { end.current?.scrollIntoView({ behavior: 'smooth' }) }, [call.turns])
  const live = call.state === 'live' || call.state === 'connecting'
  return (
    <div className="call-panel">
      <div className="call-head">
        <span className={`dot dot-${call.state}`} />
        <strong>Test call</strong>
        <span className="muted">
          {call.state === 'connecting' && <><Spinner /> connecting… allow the microphone</>}
          {call.state === 'live' && (call.botSpeaking ? 'agent speaking' : call.userSpeaking ? 'listening to you' : 'live')}
          {call.state === 'ended' && 'ended · saved to Calls'}
          {call.state === 'error' && 'failed'}
        </span>
        {call.node && <span className="pill">node: {call.node}</span>}
        {call.latency !== null && <span className="muted small" title="Time from when you stopped speaking to when the agent started">reply in {call.latency}s</span>}
        <span className="spacer" />
        {live ? <button className="btn btn-danger btn-sm" onClick={call.stop}>Hang up</button>
          : <button className="btn btn-sm" onClick={onClose}>Close</button>}
      </div>
      {call.error && <div className="error-box">{call.error}</div>}
      <div className="call-transcript">
        {call.turns.length === 0 && live && <div className="muted small">Say hello once the agent greets you.</div>}
        {call.turns.map((t, i) => (
          <div key={i} className={`bubble bubble-${t.role}`}>
            {t.role === 'agent' && t.node && <span className="bubble-node">{t.node}</span>}
            {t.text}
          </div>
        ))}
        {call.state === 'live' && !call.botSpeaking && !call.userSpeaking && call.turns[call.turns.length - 1]?.role === 'caller' && (
          <div className="bubble bubble-agent bubble-wait"><Spinner /> thinking…</div>
        )}
        <div ref={end} />
      </div>
    </div>
  )
}
