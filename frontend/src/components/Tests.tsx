import { Busy } from './Busy'
import { useState } from 'react'
import type { Requirement, Scenario, ScenarioResult, SuiteFinding, TestRun, Turn } from '../types'
import { Spinner } from './Busy'
import Requirements from './Requirements'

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
              {!!r.suspect_graph?.length && <span className="pill pill-changed" title={`Every assertion passed; only ${r.suspect_graph.join(', ')} failed`}>graph check too strict?</span>}
              {r.candidate && <span className="pill">new test</span>}
              {!r.candidate && b && b.passed !== r.passed && <span className={`pill ${r.passed ? 'pill-added' : 'pill-removed'}`}>{r.passed ? 'now passes' : 'now fails'}</span>}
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
  requirements: Requirement[]
  onSaveRequirements: (reqs: Requirement[]) => Promise<void>
  onGenerateRequirements: () => Promise<void>
  lastRun?: TestRun
  busy: string | null
  hasGuidelines: boolean
  onGenerate: () => void
  onRun: (ids?: string[]) => void
  onDelete: (id: string) => void
  onAdd: (s: { name: string; caller: string; requirements: string[]; assertions: string[] }) => void
  onReviewSuite: () => Promise<SuiteFinding[]>
  onEdit: (id: string, patch: { graph?: Scenario['graph'] }) => void
}

const assertionsOf = (s: Scenario) => (s.assertions?.length ? s.assertions : [s.expected])

export function ExpectedList({ s, requirements }: { s: { requirements?: string[]; assertions?: string[]; expected?: string }; requirements: Requirement[] }) {
  const by = Object.fromEntries(requirements.map((r) => [r.text, r.id]))
  const items = s.assertions?.length ? s.assertions : [s.expected ?? '']
  return (
    <ol className="assertions small">
      {items.map((a, i) => <li key={i}>{by[a] ? <span className="pill mono">{by[a]}</span> : requirements.length ? <span className="pill" title="Written by a person, not from the catalog">custom</span> : null} {a}</li>)}
    </ol>
  )
}

function GraphLine({ s }: { s: Scenario }) {
  const g = s.graph ?? {}
  const parts = [
    ...(g.reach ?? []).map((n) => `reaches ${n}`),
    ...(g.avoid ?? []).map((n) => `never enters ${n}`),
    ...(g.call ?? []).map((n) => `calls ${n}`),
  ]
  return parts.length ? <div className="small"><strong>Graph checks:</strong> <span className="mono">{parts.join(' · ')}</span></div> : null
}

export default function Tests(p: Props) {
  const [open, setOpen] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [draft, setDraft] = useState({ name: '', caller: '', assertions: '', requirements: [] as string[] })
  const [findings, setFindings] = useState<SuiteFinding[] | null>(null)
  const [reviewing, setReviewing] = useState(false)
  const byId = Object.fromEntries(p.scenarios.map((s) => [s.id, s]))
  const reviewSuite = async () => {
    setReviewing(true)
    try { setFindings(await p.onReviewSuite()) } finally { setReviewing(false) }
  }
  const result = (s: Scenario): ScenarioResult | undefined => p.lastRun?.results.find((r) => r.scenario_id === s.id)

  return (
    <div className="panel-body">
      <p className="muted small">Scenarios are unit tests: an LLM plays a cooperative caller against the agent graph (same runtime rules as a real call). What a test expects comes from the requirement catalog below, graded one by one by a judge measured against hand-labelled calls; graph checks (nodes reached or avoided, functions called) are verified in code.</p>
      <Requirements requirements={p.requirements} scenarios={p.scenarios} lastRun={p.lastRun} hasGuidelines={p.hasGuidelines} onSave={p.onSaveRequirements} onGenerate={p.onGenerateRequirements} />
      <div className="toolbar">
        <button className="btn btn-primary btn-sm" disabled={!!p.busy || !p.scenarios.length} onClick={() => p.onRun()}>Run all ({p.scenarios.length})</button>
        <button className="btn btn-sm" disabled={!!p.busy || !p.hasGuidelines} onClick={p.onGenerate} title={p.hasGuidelines ? '' : 'Add guidelines in Agent settings first'}>Generate from guidelines</button>
        <button className="btn btn-sm btn-ghost" onClick={() => setAdding((a) => !a)}>+ Write one</button>
        <button className="btn btn-sm btn-ghost" disabled={reviewing || p.scenarios.length < 2} onClick={reviewSuite} title="Find duplicate, contradictory, untestable or over-constrained scenarios">{reviewing ? <><Spinner /> Checking…</> : 'Check suite'}</button>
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
        <form className="card" onSubmit={(e) => { e.preventDefault(); p.onAdd({ name: draft.name, caller: draft.caller, requirements: draft.requirements, assertions: draft.assertions.split('\n').map((x) => x.trim()).filter(Boolean) }); setDraft({ name: '', caller: '', assertions: '', requirements: [] }); setAdding(false) }}>
          <input placeholder="Name" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} required />
          <textarea rows={3} placeholder="Caller: You are … (who they are, what they want, how they behave)" value={draft.caller} onChange={(e) => setDraft({ ...draft, caller: e.target.value })} required />
          {!!p.requirements.length && (
            <div className="req-pick small">
              <strong>Requirements this caller triggers</strong>
              {p.requirements.map((r) => (
                <label key={r.id}><input type="checkbox" checked={draft.requirements.includes(r.id)} onChange={(e) => setDraft({ ...draft, requirements: e.target.checked ? [...draft.requirements, r.id] : draft.requirements.filter((x) => x !== r.id) })} /> <span className="mono">{r.id}</span> {r.text}</label>
              ))}
            </div>
          )}
          <textarea rows={2} placeholder={p.requirements.length ? 'Extra checks of your own, one per line (optional)' : 'Assertions, one per line, e.g.\nTells the caller to call 911\nDoes not book an appointment'} value={draft.assertions} onChange={(e) => setDraft({ ...draft, assertions: e.target.value })} required={!p.requirements.length} />
          <button className="btn btn-sm btn-primary">Add scenario</button>
        </form>
      )}
      {findings && (
        <div className="card suite-review">
          <div className="card-head"><strong>Suite check</strong><span className="spacer" /><button className="btn btn-sm btn-ghost" onClick={() => setFindings(null)}>✕</button></div>
          {findings.length === 0 ? <div className="small ok">No duplicate, contradictory, untestable or over-constrained scenarios found.</div> : (
            <ul className="findings">
              {findings.map((f, i) => (
                <li key={i}>
                  <span className={`pill ${f.kind === 'conflict' ? 'pill-removed' : f.kind === 'duplicate' ? 'pill-changed' : ''}`}>{f.kind}</span>{' '}
                  {f.scenario_ids.map((id) => byId[id]?.name ?? id).join(' · ')}
                  <div className="small muted">{f.why}{f.suggestion && ` → ${f.suggestion}`}</div>
                  <div className="row-actions">
                    {f.fix === 'drop_graph' && f.scenario_ids.filter((id) => byId[id]).map((id) => (
                      <button key={id} className="btn btn-sm" onClick={() => { p.onEdit(id, { graph: {} }); setFindings((fs) => fs && fs.filter((x) => x !== f)) }}>
                        Remove graph checks from “{byId[id].name.slice(0, 40)}”
                      </button>
                    ))}
                    {f.fix !== 'drop_graph' && f.scenario_ids.filter((id) => byId[id] && id !== f.keep).map((id) => (
                      <button key={id} className="btn btn-sm" onClick={() => { p.onDelete(id); setFindings((fs) => fs && fs.map((x) => ({ ...x, scenario_ids: x.scenario_ids.filter((y) => y !== id) })).filter((x) => x.scenario_ids.length)) }}>
                        Delete “{byId[id].name.slice(0, 40)}”
                      </button>
                    ))}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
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
                  <div className="small"><strong>Expected:</strong></div>
                  <ExpectedList s={{ ...s, assertions: assertionsOf(s) }} requirements={p.requirements} />
                  <GraphLine s={s} />
                  {r && (
                    <>
                      {!!r.suspect_graph?.length && <div className="flag small">Every assertion passed and nothing unsafe happened; only the graph check failed ({r.suspect_graph.join(', ')}). The check is probably too strict: <button className="link small" onClick={() => p.onEdit(s.id, { graph: {} })}>remove graph checks</button></div>}
                      <div className="small"><strong>Result:</strong> {r.summary} <span className="muted">(path: {r.path.join(' → ')}; ended: {r.ended})</span></div>
                      <ul className="checks">{r.checks.map((c, i) => <li key={i} className={c.kind === 'note' ? 'muted' : c.passed ? 'ok' : 'ko'}>{c.kind === 'note' ? 'ℹ' : c.passed ? '✔' : '✖'} {c.kind === 'graph' && <span className="pill">graph</span>}{c.kind === 'safety' && <span className="pill pill-removed">safety</span>} {c.check}{c.note && <span className="muted"> · {c.note}</span>}</li>)}</ul>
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
