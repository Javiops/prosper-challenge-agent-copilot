import { Busy } from './Busy'
import { useState } from 'react'
import type { Scenario, ScenarioResult, TestRun, Turn } from '../types'

export function Transcript({ turns }: { turns: Turn[] }) {
  return (
    <div className="transcript">
      {turns.map((t, i) => (
        <div key={i} className={`bubble bubble-${t.role}`}>
          {t.role === 'agent' && t.node && <span className="bubble-node">{t.node}</span>}
          {t.text}
        </div>
      ))}
    </div>
  )
}

export function RunSummary({ run }: { run: TestRun }) {
  const passed = run.results.filter((r) => r.passed).length
  const before = run.baseline?.filter((r) => r.passed).length
  const counted = (r: ScenarioResult) => r.checks.filter((c) => c.kind !== 'note')
  const checks = (rs: ScenarioResult[]) => rs.reduce((n, r) => n + counted(r).filter((c) => c.passed).length, 0) + '/' + rs.reduce((n, r) => n + counted(r).length, 0)
  const errors = [...new Set([...run.results, ...(run.baseline ?? [])].map((r) => r.error).filter(Boolean))]
  return (
    <div className="run-summary">
      {errors.length > 0 && <div className="error-box">Some simulations could not run, so their ✖ is not a real failure: {errors.slice(0, 2).join(' · ')}</div>}
      <strong>{passed}/{run.results.length} passing</strong>
      {before !== undefined && <span className="muted"> (current version: {before}/{run.baseline!.length})</span>}
      <div className="small">Checks met: <strong>{checks(run.results)}</strong>{run.baseline && <span className="muted"> (current version: {checks(run.baseline)})</span>}</div>
      {run.baseline && (run.trials ?? 1) === 1 && <div className="muted">One simulated call per scenario: LLM conversations vary, so re-run (or use 3 runs per scenario in Tests) before trusting a single flip.</div>}
      <ul>
        {run.results.map((r) => {
          const b = run.baseline?.find((x) => x.scenario_id === r.scenario_id && x.name === r.name)
          return (
            <li key={r.name} className={r.passed ? 'ok' : 'ko'}>
              {r.passed ? '✔' : '✖'} {r.name} <span className="muted small">{counted(r).filter((c) => c.passed).length}/{counted(r).length}{b && ` (was ${counted(b).filter((c) => c.passed).length}/${counted(b).length})`}</span>{(r.trials ?? 1) > 1 && <span className="muted"> · {r.wins}/{r.trials} runs</span>}
              {r.error && <span className="muted small"> · error</span>}
              {b && b.passed !== r.passed && <span className={`pill ${r.passed ? 'pill-added' : 'pill-removed'}`}>{r.passed ? 'now passes' : 'now fails'}</span>}
            </li>
          )
        })}
      </ul>
    </div>
  )
}

type Props = {
  trials: number
  onTrials: (n: number) => void
  scenarios: Scenario[]
  lastRun?: TestRun
  busy: string | null
  hasGuidelines: boolean
  onGenerate: () => void
  onRun: (ids?: string[]) => void
  onDelete: (id: string) => void
  onAdd: (s: { name: string; caller: string; expected: string }) => void
}

export default function Tests(p: Props) {
  const [open, setOpen] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [draft, setDraft] = useState({ name: '', caller: '', expected: '' })
  const result = (s: Scenario): ScenarioResult | undefined => p.lastRun?.results.find((r) => r.scenario_id === s.id)

  return (
    <div className="panel-body">
      <p className="muted small">Scenarios are tests: an LLM plays the caller against the agent graph (same runtime rules as a real call), and a judge checks the expected behaviour. Run them before shipping a change.</p>
      <div className="toolbar">
        <button className="btn btn-primary btn-sm" disabled={!!p.busy || !p.scenarios.length} onClick={() => p.onRun()}>Run all ({p.scenarios.length})</button>
        <button className="btn btn-sm" disabled={!!p.busy || !p.hasGuidelines} onClick={p.onGenerate} title={p.hasGuidelines ? '' : 'Add guidelines in Agent settings first'}>Generate from guidelines</button>
        <button className="btn btn-sm btn-ghost" onClick={() => setAdding((a) => !a)}>+ Write one</button>
        <label className="small muted trials" title="LLM conversations vary: with 3 runs a scenario passes on a majority (slower, steadier)">
          Runs per scenario
          <select value={p.trials} onChange={(e) => p.onTrials(Number(e.target.value))}>
            <option value={1}>1 (fast)</option><option value={3}>3 (reliable)</option>
          </select>
        </label>
      </div>
      {p.busy && <Busy text={p.busy} className="small" />}
      {p.lastRun && <div className="small muted">Last run on {p.lastRun.target}: {p.lastRun.results.filter((r) => r.passed).length}/{p.lastRun.results.length} passing</div>}
      {adding && (
        <form className="card" onSubmit={(e) => { e.preventDefault(); p.onAdd(draft); setDraft({ name: '', caller: '', expected: '' }); setAdding(false) }}>
          <input placeholder="Name" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} required />
          <textarea rows={3} placeholder="Caller: You are … (who they are, what they want, how they behave)" value={draft.caller} onChange={(e) => setDraft({ ...draft, caller: e.target.value })} required />
          <textarea rows={2} placeholder="Expected behaviour" value={draft.expected} onChange={(e) => setDraft({ ...draft, expected: e.target.value })} required />
          <button className="btn btn-sm btn-primary">Add scenario</button>
        </form>
      )}
      <ul className="scenario-list">
        {p.scenarios.map((s) => {
          const r = result(s)
          return (
            <li key={s.id} className="card">
              <div className="card-head" onClick={() => setOpen(open === s.id ? null : s.id)}>
                <span className={r ? (r.passed ? 'ok' : 'ko') : 'muted'}>{r ? (r.passed ? '✔' : '✖') : '○'}</span>
                <strong>{s.name}</strong>
                {r && (r.trials ?? 1) > 1 && <span className="muted small">{r.wins}/{r.trials}</span>}
                <span className="pill">{s.origin.startsWith('call:') ? 'from call' : s.origin}</span>
                <span className="spacer" />
                <button className="btn btn-sm btn-ghost" disabled={!!p.busy} onClick={(e) => { e.stopPropagation(); p.onRun([s.id]) }}>Run</button>
                <button className="btn btn-sm btn-ghost" onClick={(e) => { e.stopPropagation(); p.onDelete(s.id) }}>✕</button>
              </div>
              {open === s.id && (
                <div className="card-body">
                  <div className="small"><strong>Caller:</strong> {s.caller}</div>
                  <div className="small"><strong>Expected:</strong> {s.expected}</div>
                  {r && (
                    <>
                      <div className="small"><strong>Result:</strong> {r.summary} <span className="muted">(path: {r.path.join(' → ')}; ended: {r.ended})</span></div>
                      <ul className="checks">{r.checks.map((c, i) => <li key={i} className={c.kind === 'note' ? 'muted' : c.passed ? 'ok' : 'ko'}>{c.kind === 'note' ? 'ℹ' : c.passed ? '✔' : '✖'} {c.check}{c.kind === 'note' && ' (note, not graded)'}{c.note && <span className="muted"> · {c.note}</span>}</li>)}</ul>
                      <Transcript turns={r.transcript} />
                    </>
                  )}
                </div>
              )}
            </li>
          )
        })}
      </ul>
    </div>
  )
}
