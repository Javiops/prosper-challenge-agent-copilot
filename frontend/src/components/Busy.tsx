import { useEffect, useState } from 'react'

/** Spinner + message + elapsed seconds, so long LLM waits never look frozen. */
export function Busy({ text, className = '' }: { text: string; className?: string }) {
  const [start] = useState(() => Date.now())
  const [now, setNow] = useState(start)
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t) }, [])
  const secs = Math.floor((now - start) / 1000)
  return (
    <div className={`busy ${className}`} role="status">
      <span className="spinner" />
      <span>{text}</span>
      {secs >= 2 && <span className="muted busy-secs">{secs}s</span>}
    </div>
  )
}

export function Spinner() { return <span className="spinner spinner-sm" /> }
