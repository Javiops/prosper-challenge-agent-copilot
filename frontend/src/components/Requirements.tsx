import { useState } from 'react'
import type { Requirement, Scenario, TestRun } from '../types'
import { Spinner } from './Busy'

// The requirement catalog: the fixed, reviewed list of expected behaviours. Tests only reference it
// (the Copilot can't write expected results of its own), so editing a requirement here changes every
// test that uses it, and a failing check always points to a requirement someone approved.

type Props = {
  requirements: Requirement[]
  scenarios: Scenario[]
  lastRun?: TestRun
  hasGuidelines: boolean
  onSave: (reqs: Requirement[]) => Promise<void>
  onGenerate: () => Promise<void>
}

function status(r: Requirement, scenarios: Scenario[], lastRun?: TestRun) {
  const using = scenarios.filter((s) => s.requirements?.includes(r.id))
  const checks = (lastRun?.results ?? [])
    .filter((res) => using.some((s) => s.id === res.scenario_id))
    .flatMap((res) => res.checks.filter((c) => c.check === r.text))
  return { tests: using.length, passed: checks.filter((c) => c.passed).length, run: checks.length }
}

export default function Requirements(p: Props) {
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState<Requirement[] | null>(null)
  const [working, setWorking] = useState(false)
  const nextId = (rs: Requirement[]) => `R${Math.max(0, ...rs.map((r) => Number(r.id.replace(/\D/g, '')) || 0)) + 1}`
  const uncovered = p.requirements.filter((r) => !status(r, p.scenarios).tests).length
  const act = async (fn: () => Promise<void>) => { setWorking(true); try { await fn() } finally { setWorking(false) } }

  return (
    <div className="card requirements">
      <div className="card-head" onClick={() => setOpen((o) => !o)}>
        <strong>Requirements ({p.requirements.length})</strong>
        <span className="muted small">what every test is graded against{uncovered > 0 && ` · ${uncovered} without a test`}</span>
        <span className="spacer" />
        <span className="muted">{open ? '▾' : '▸'}</span>
      </div>
      {open && (
        <div className="card-body">
          <p className="muted small">Derived once from the guidelines and reviewed by you. Tests reference these by id and can't invent expected results, so a failing check always means the agent broke a requirement on this list. Edit one and every test that uses it follows.</p>
          {!p.requirements.length && !draft && (
            <button className="btn btn-sm btn-primary" disabled={working || !p.hasGuidelines} onClick={() => act(p.onGenerate)}>
              {working ? <><Spinner /> Deriving…</> : 'Derive from guidelines'}
            </button>
          )}
          {!draft ? (
            <>
              <table className="req-table small">
                <tbody>
                  {p.requirements.map((r) => {
                    const st = status(r, p.scenarios, p.lastRun)
                    return (
                      <tr key={r.id}>
                        <td className="mono">{r.id}</td>
                        <td>{r.text}</td>
                        <td className="muted nowrap">{st.tests ? `${st.tests} test${st.tests > 1 ? 's' : ''}` : <span className="ko">no test</span>}</td>
                        <td className="nowrap">{st.run ? <span className={st.passed === st.run ? 'ok' : 'ko'}>{st.passed === st.run ? '✔' : '✖'} {st.passed}/{st.run}</span> : <span className="muted">–</span>}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
              {!!p.requirements.length && <button className="btn btn-sm btn-ghost" onClick={() => setDraft(p.requirements.map((r) => ({ ...r })))}>Edit</button>}
            </>
          ) : (
            <form onSubmit={(e) => { e.preventDefault(); act(async () => { await p.onSave(draft.filter((r) => r.text.trim())); setDraft(null) }) }}>
              {draft.map((r, i) => (
                <div key={r.id} className="req-edit">
                  <span className="mono small">{r.id}</span>
                  <textarea rows={2} value={r.text} onChange={(e) => setDraft(draft.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))} />
                  <button type="button" className="btn btn-sm btn-ghost" title="Delete: tests lose this check" onClick={() => setDraft(draft.filter((_, j) => j !== i))}>✕</button>
                </div>
              ))}
              <div className="row-actions">
                <button type="button" className="btn btn-sm btn-ghost" onClick={() => setDraft([...draft, { id: nextId(draft), text: '' }])}>+ Add requirement</button>
                <span className="spacer" />
                <button type="button" className="btn btn-sm btn-ghost" onClick={() => setDraft(null)}>Cancel</button>
                <button className="btn btn-sm btn-primary" disabled={working}>{working ? <><Spinner /> Saving…</> : 'Save'}</button>
              </div>
            </form>
          )}
        </div>
      )}
    </div>
  )
}
