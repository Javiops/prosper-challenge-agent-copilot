import { useMemo, useState } from 'react'
import type { Call, Issue } from '../types'
import { Transcript } from './Tests'

type Props = {
  calls: Call[]
  busy: string | null
  onReview: (callIds?: string[], force?: boolean) => void
  onFix: (issueIds: string[]) => void
  onIssueStatus: (issueId: string, status: string) => void
  onFocusNode: (node: string) => void
}

const SEV = { high: 0, medium: 1, low: 2 }

export default function Calls(p: Props) {
  const [view, setView] = useState<'issues' | 'calls'>('issues')
  const [openCall, setOpenCall] = useState<string | null>(null)
  const [picked, setPicked] = useState<string[]>([])
  const unreviewed = p.calls.filter((c) => !c.review && c.transcript.length).length

  const issues = useMemo(() => p.calls.flatMap((c) => (c.review?.issues ?? []).map((i) => ({ issue: i, call: c })))
    .sort((a, b) => (a.issue.status === 'open' ? 0 : 1) - (b.issue.status === 'open' ? 0 : 1) || SEV[a.issue.severity] - SEV[b.issue.severity]), [p.calls])
  const open = issues.filter((x) => x.issue.status === 'open')

  // Group open issues by node: where the agent breaks most.
  const byNode = useMemo(() => {
    const m: Record<string, number> = {}
    open.forEach(({ issue }) => { const k = issue.node ?? '(graph)'; m[k] = (m[k] ?? 0) + 1 })
    return Object.entries(m).sort((a, b) => b[1] - a[1])
  }, [open])

  const toggle = (id: string) => setPicked((x) => (x.includes(id) ? x.filter((y) => y !== id) : [...x, id]))

  return (
    <div className="panel-body">
      <p className="muted small">Production calls (mocked) and your test calls. The Copilot reviews each one against the guidelines, flags issues with evidence and the node where they happened, and proposes a fix with a regression test.</p>
      <div className="toolbar">
        <button className="btn btn-primary btn-sm" disabled={!!p.busy || !unreviewed} onClick={() => p.onReview()}>
          {unreviewed ? `Detect issues in ${unreviewed} new call${unreviewed > 1 ? 's' : ''}` : 'All calls reviewed'}
        </button>
        <div className="seg">
          <button className={view === 'issues' ? 'on' : ''} onClick={() => setView('issues')}>Issues ({open.length})</button>
          <button className={view === 'calls' ? 'on' : ''} onClick={() => setView('calls')}>Calls ({p.calls.length})</button>
        </div>
      </div>
      {p.busy && <div className="thinking small">{p.busy}</div>}

      {view === 'issues' && (
        <>
          {byNode.length > 0 && (
            <div className="hotspots small">
              <strong>Hotspots:</strong> {byNode.map(([n, c]) => (
                <button key={n} className="chip" onClick={() => n !== '(graph)' && p.onFocusNode(n)}>{n} · {c}</button>
              ))}
            </div>
          )}
          {picked.length > 0 && (
            <div className="sticky-bar">
              <span>{picked.length} selected</span>
              <button className="btn btn-primary btn-sm" disabled={!!p.busy} onClick={() => { p.onFix(picked); setPicked([]) }}>Fix together with Copilot</button>
              <button className="btn btn-sm btn-ghost" onClick={() => setPicked([])}>Clear</button>
            </div>
          )}
          {issues.length === 0 && <div className="muted small">No issues yet. Run detection on the calls.</div>}
          <ul className="issue-list">
            {issues.map(({ issue, call }) => (
              <IssueCard key={issue.id} issue={issue} call={call} picked={picked.includes(issue.id)} busy={p.busy}
                onPick={() => toggle(issue.id)} onFix={() => p.onFix([issue.id])} onStatus={(s) => p.onIssueStatus(issue.id, s)}
                onOpenCall={() => { setView('calls'); setOpenCall(call.id) }} onFocusNode={p.onFocusNode} />
            ))}
          </ul>
        </>
      )}

      {view === 'calls' && (
        <ul className="call-list">
          {p.calls.map((c) => {
            const n = c.review?.issues.filter((i) => i.status === 'open').length ?? 0
            return (
              <li key={c.id} className="card">
                <div className="card-head" onClick={() => setOpenCall(openCall === c.id ? null : c.id)}>
                  <span className={`pill ${c.source === 'test_call' ? 'pill-test' : ''}`}>{c.source === 'test_call' ? 'test call' : 'production'}</span>
                  <strong>{c.caller ?? c.id}</strong>
                  <span className="muted small">{c.version ? `v${c.version}` : 'draft'} · {new Date(c.created_at * 1000).toLocaleString()}</span>
                  <span className="spacer" />
                  {c.client_flag && <span className="pill pill-removed" title={c.client_flag}>client flag</span>}
                  {c.review ? (n ? <span className="badge badge-issue">⚠ {n}</span> : <span className="ok small">✔ clean</span>) : <span className="muted small">not reviewed</span>}
                </div>
                {openCall === c.id && (
                  <div className="card-body">
                    {c.client_flag && <div className="flag"><strong>Client report:</strong> {c.client_flag}</div>}
                    {c.review && <div className="small"><strong>Summary:</strong> {c.review.summary} <span className="pill">{c.review.outcome}</span></div>}
                    {c.review_error && <div className="error-box">{c.review_error}</div>}
                    {c.path && <div className="small muted">Path: {c.path.map((x) => x.node).join(' → ')}</div>}
                    <Transcript turns={c.transcript} />
                    <button className="btn btn-sm" disabled={!!p.busy} onClick={() => p.onReview([c.id], true)}>{c.review ? 'Re-review' : 'Review this call'}</button>
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

function IssueCard({ issue, call, picked, busy, onPick, onFix, onStatus, onOpenCall, onFocusNode }: {
  issue: Issue; call: Call; picked: boolean; busy: string | null
  onPick: () => void; onFix: () => void; onStatus: (s: string) => void; onOpenCall: () => void; onFocusNode: (n: string) => void
}) {
  const closed = issue.status !== 'open'
  return (
    <li className={`card issue sev-${issue.severity} ${closed ? 'issue-closed' : ''}`}>
      <div className="card-head">
        {!closed && <input type="checkbox" checked={picked} onChange={onPick} title="Select to fix several issues in one change" />}
        <span className={`sev sev-${issue.severity}`}>{issue.severity}</span>
        <strong>{issue.title}</strong>
      </div>
      <div className="card-body">
        <div className="small">
          <span className="pill">{issue.category.replace('_', ' ')}</span>
          {issue.node && <button className="chip" onClick={() => onFocusNode(issue.node!)}>node: {issue.node}</button>}
          <button className="link small" onClick={onOpenCall}>{call.caller ?? call.id}{call.client_flag ? ' (client flag)' : ''}</button>
        </div>
        {issue.evidence && <blockquote>{issue.evidence}</blockquote>}
        {issue.guideline && <div className="small"><strong>Guideline:</strong> {issue.guideline}</div>}
        <div className="small"><strong>Suggested fix:</strong> {issue.fix}</div>
        {closed ? (
          <div className="small muted">{issue.status === 'fixed' ? `Fixed in v${issue.fixed_in_version}` : 'Dismissed'} · <button className="link small" onClick={() => onStatus('open')}>reopen</button></div>
        ) : (
          <div className="proposal-actions">
            <button className="btn btn-primary btn-sm" disabled={!!busy} onClick={onFix}>Fix with Copilot</button>
            <button className="btn btn-sm btn-ghost" onClick={() => onStatus('dismissed')}>Dismiss</button>
          </div>
        )}
      </div>
    </li>
  )
}
