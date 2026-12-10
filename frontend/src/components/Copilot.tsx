import { Busy } from './Busy'
import { useEffect, useRef, useState } from 'react'
import type { Proposal, TestRun } from '../types'
import { RunSummary } from './Tests'

export type ChatMsg = { role: 'user' | 'assistant'; content: string; proposal?: Proposal; error?: boolean }

type Props = {
  messages: ChatMsg[]
  busy: string | null
  hasAgentNodes: boolean
  hasGuidelines: boolean
  openIssues: number
  proposal: Proposal | null
  proposalRun: TestRun | null
  onSend: (text: string) => void
  onAccept: () => void
  onReject: () => void
  onRunTests: () => void
  onAutopilot: () => void
  onGoToCalls: () => void
  picked: Record<string, boolean>
  onPick: (name: string, on: boolean) => void
}

const SUGGESTIONS = [
  'Build the agent from the guidelines',
  'What does the guidelines ask for that this agent doesn\'t cover yet?',
  'Add a transfer to the front desk when the caller asks for a person',
  'Make the agent continue in Spanish if the caller speaks Spanish',
]

export default function Copilot(p: Props) {
  const [text, setText] = useState('')
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => { end.current?.scrollIntoView({ behavior: 'smooth' }) }, [p.messages, p.busy])
  const send = (t: string) => { if (t.trim() && !p.busy) { p.onSend(t.trim()); setText('') } }

  return (
    <div className="copilot">
      <div className="chat">
        {p.messages.length === 0 && (
          <div className="chat-empty">
            <h3>Agent Copilot</h3>
            <p>Describe what the agent should do, paste the client's guidelines, or ask for a change. I propose a change set you review on the canvas, then I verify it with simulated calls before it ships.</p>
            {p.openIssues > 0 && <button className="btn btn-sm" onClick={p.onGoToCalls}>⚠ {p.openIssues} open issues from calls: review them</button>}
            <div className="chips">
              {SUGGESTIONS.filter((_, i) => i > 0 || p.hasGuidelines).map((s) => <button key={s} className="chip" onClick={() => send(s)}>{s}</button>)}
            </div>
          </div>
        )}
        {p.messages.map((m, i) => (
          <div key={i} className={`msg msg-${m.role} ${m.error ? 'msg-error' : ''}`}>
            <div className="msg-text">{m.content}</div>
            {m.proposal && <ProposalCard proposal={m.proposal} active={p.proposal === m.proposal} picked={p.picked} onPick={p.onPick} run={p.proposal === m.proposal ? p.proposalRun : null}
              busy={p.busy} onAccept={p.onAccept} onReject={p.onReject} onRunTests={p.onRunTests} onAutopilot={p.onAutopilot} />}
          </div>
        ))}
        {p.busy && <div className="msg msg-assistant"><Busy text={p.busy} className="msg-text" /></div>}
        <div ref={end} />
      </div>
      <form className="chat-input" onSubmit={(e) => { e.preventDefault(); send(text) }}>
        <textarea rows={3} value={text} placeholder={p.hasAgentNodes ? 'Ask for a change, e.g. "collect date of birth before booking"…' : 'Describe the agent or paste guidelines…'}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(text) } }} />
        <button className="btn btn-primary" disabled={!!p.busy || !text.trim()}>Send</button>
      </form>
    </div>
  )
}

const ADMISSION_LABEL: Record<string, string> = {
  admit: 'catches the bug', not_fixed_yet: 'valid, not fixed yet', too_strict: 'graph check too strict',
  no_repro: "doesn't reproduce", error: 'could not validate',
}

function NewTests({ proposal, run, picked, onPick, active }: {
  proposal: Proposal; run: TestRun | null; picked: Record<string, boolean>; onPick: (name: string, on: boolean) => void; active: boolean
}) {
  const verdict = (name: string) => run?.results.find((r) => r.candidate && r.name === name)?.admission
  return (
    <div className="new-tests small">
      <strong>New tests with this change</strong>
      <span className="muted"> · expected results come from the requirement catalog; a test is added only if it fails on the current version and passes with the change{!run && ' (Verify to check)'}</span>
      <ul>
        {proposal.scenarios.map((s) => {
          const v = verdict(s.name)
          return (
            <li key={s.name}>
              <label>
                <input type="checkbox" disabled={!active} checked={picked[s.name] !== false} onChange={(e) => onPick(s.name, e.target.checked)} />{' '}
                <strong>{s.name}</strong>
                {v && <span className={`pill ${v.status === 'admit' ? 'pill-added' : v.status === 'no_repro' || v.status === 'error' ? 'pill-removed' : 'pill-changed'}`} title={v.reason}>{ADMISSION_LABEL[v.status]}</span>}
              </label>
              <ul className="assertions">
                {(s.assertions?.length ? s.assertions : [s.expected ?? '']).map((a, i) => <li key={i}>{s.requirements?.[i] && <span className="pill mono">{s.requirements[i]}</span>} {a}</li>)}
                {(s.graph?.reach ?? []).map((n) => <li key={`r${n}`} className="mono">reaches {n}</li>)}
                {(s.graph?.avoid ?? []).map((n) => <li key={`a${n}`} className="mono">never enters {n}{v?.status === 'too_strict' ? ' (will be dropped)' : ''}</li>)}
                {(s.graph?.call ?? []).map((n) => <li key={`c${n}`} className="mono">calls {n}</li>)}
              </ul>
              {v && v.status !== 'admit' && <div className="muted">{v.reason}</div>}
            </li>
          )
        })}
      </ul>
    </div>
  )
}

function ProposalCard({ proposal, active, run, busy, onAccept, onReject, onRunTests, onAutopilot, picked, onPick }: {
  proposal: Proposal; active: boolean; run: TestRun | null; busy: string | null
  onAccept: () => void; onReject: () => void; onRunTests: () => void; onAutopilot: () => void
  picked: Record<string, boolean>; onPick: (name: string, on: boolean) => void
}) {
  const allPass = !!run && run.results.every((r) => r.passed)
  if (!proposal.agent || !proposal.diff) {
    return proposal.open_questions.length ? <OpenQuestions items={proposal.open_questions} /> : null
  }
  const d = proposal.diff
  const errors = proposal.lint.filter((l) => l.level === 'error')
  return (
    <div className={`proposal ${active ? 'proposal-active' : 'proposal-closed'}`}>
      <div className="proposal-title">{proposal.summary ?? 'Proposed change'} <span className="muted">· {proposal.diff_summary}</span></div>
      {proposal.changes.length > 0 && <ul className="changes">{proposal.changes.map((c, i) => <li key={i}>{c}</li>)}</ul>}
      <div className="diff-tags">
        {d.nodes_added.map((n) => <span key={`a${n}`} className="pill pill-added">+ {n}</span>)}
        {Object.keys(d.nodes_changed).map((n) => <span key={`c${n}`} className="pill pill-changed">~ {n}</span>)}
        {d.nodes_removed.map((n) => <span key={`r${n}`} className="pill pill-removed">− {n}</span>)}
        {d.edges_added.filter((e) => !d.nodes_added.includes(e.node)).map((e) => <span key={`ea${e.node}${e.function}`} className="pill pill-added mono">+ {e.node}.{e.function} → {e.target}</span>)}
        {d.edges_removed.map((e) => <span key={`er${e.node}${e.function}`} className="pill pill-removed mono">− {e.node}.{e.function}</span>)}
        {d.agent.map((f) => <span key={f} className="pill pill-changed">~ agent.{f}</span>)}
      </div>
      {proposal.lint.length > 0 && <div className="small muted">{proposal.lint.length} lint note(s){errors.length ? `, ${errors.length} error(s)` : ''}</div>}
      {proposal.scenarios.length > 0 && <NewTests proposal={proposal} run={run} picked={picked} onPick={onPick} active={active} />}
      {proposal.open_questions.length > 0 && <OpenQuestions items={proposal.open_questions} />}
      {run && <RunSummary run={run} />}
      {active ? (
        <div className="proposal-actions">
          <button className="btn btn-primary btn-sm" disabled={!!busy || errors.length > 0} onClick={onAccept}>Accept as new version</button>
          <button className="btn btn-sm" disabled={!!busy} onClick={onRunTests}>{run ? 'Re-run tests' : 'Verify with simulated calls'}</button>
          {!allPass && <button className="btn btn-sm btn-auto" disabled={!!busy} onClick={onAutopilot}
            title="The Copilot simulates the whole suite, reads the failures and revises its own proposal, up to 3 rounds">⟳ Autopilot until tests pass</button>}
          <button className="btn btn-sm btn-ghost" disabled={!!busy} onClick={onReject}>Reject</button>
        </div>
      ) : <div className="small muted">Closed</div>}
    </div>
  )
}

function OpenQuestions({ items }: { items: string[] }) {
  return (
    <div className="open-q"><strong>Ask the client:</strong><ul>{items.map((q, i) => <li key={i}>{q}</li>)}</ul></div>
  )
}
