import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ReactFlowProvider } from '@xyflow/react'
import { api, diffApi, waitForJob } from './api'
import { Spinner } from './components/Busy'
import { uniqueName, withRemoved, type Pos } from './graph'
import type { Agent, AgentConfig, Call, ConfigDiff, LintIssue, Proposal, TestRun } from './types'
import Canvas from './components/Canvas'
import Inspector from './components/Inspector'
import Copilot, { type ChatMsg } from './components/Copilot'
import Calls from './components/Calls'
import Tests from './components/Tests'
import History from './components/History'
import { CallPanel, useTestCall } from './components/TestCall'

type Tab = 'copilot' | 'calls' | 'tests' | 'history'
type Preview = { kind: 'proposal' | 'version'; label: string; config: AgentConfig; diff: ConfigDiff | null }

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

export default function App() {
  const [agents, setAgents] = useState<{ id: string; name: string; version: number }[]>([])
  const [agent, setAgent] = useState<Agent | null>(null)
  const [draft, setDraft] = useState<AgentConfig | null>(null)
  const [guidelines, setGuidelines] = useState('')
  const [lint, setLint] = useState<LintIssue[]>([])
  const [selected, setSelected] = useState<{ node: string; edge?: string } | null>(null)
  const [tab, setTab] = useState<Tab>('copilot')
  const [calls, setCalls] = useState<Call[]>([])
  const [chat, setChat] = useState<ChatMsg[]>([])
  const [proposal, setProposal] = useState<Proposal | null>(null)
  const [proposalRun, setProposalRun] = useState<TestRun | null>(null)
  // New tests that come with a proposal: which ones to add on Accept. Defaults follow the
  // red/green admission check once the proposal has been verified.
  const [picked, setPicked] = useState<Record<string, boolean>>({})
  useEffect(() => { setPicked(Object.fromEntries((proposal?.scenarios ?? []).map((s) => [s.name, true]))) }, [proposal])
  useEffect(() => {
    const cands = proposalRun?.results.filter((r) => r.candidate && r.admission) ?? []
    if (cands.length) setPicked((cur) => ({ ...cur, ...Object.fromEntries(cands.map((r) => [r.name, r.admission!.recommended])) }))
  }, [proposalRun])
  const [preview, setPreview] = useState<Preview | null>(null)
  const [busy, setBusy] = useState<{ copilot: string | null; calls: string | null; tests: string | null }>({ copilot: null, calls: null, tests: null })
  const [toast, setToast] = useState<{ text: string; error?: boolean } | null>(null)
  const [saving, setSaving] = useState<string | null>(null)
  const [layoutKey, setLayoutKey] = useState(0)
  const [showCall, setShowCall] = useState(false)
  const [health, setHealth] = useState<{ openai: boolean; elevenlabs: boolean } | null>(null)
  const [newAgent, setNewAgent] = useState<{ name: string; guidelines: string } | null>(null)
  const [trials, setTrials] = useState<number>(() => Number(localStorage.getItem('trials') ?? 3) || 3)
  useEffect(() => { localStorage.setItem('trials', String(trials)) }, [trials])
  const [pendingBuild, setPendingBuild] = useState<string | null>(null)
  const positionsTimer = useRef<number | undefined>(undefined)

  const notify = useCallback((text: string, error = false) => {
    setToast({ text, error })
    window.setTimeout(() => setToast(null), error ? 7000 : 3500)
  }, [])
  const setBusyFor = (k: keyof typeof busy, v: string | null) => setBusy((b) => ({ ...b, [k]: v }))

  // ---- loading ---------------------------------------------------------------
  const loadAgent = useCallback(async (id: string) => {
    const a = await api.getAgent(id)
    setAgent(a); setDraft(a.config); setGuidelines(a.guidelines); setLint(a.lint)
    setSelected(null); setChat([]); setProposal(null); setProposalRun(null); setPreview(null)
    setCalls(await api.listCalls(id))
    localStorage.setItem('agentId', id)
  }, [])

  useEffect(() => {
    api.health().then(setHealth).catch(() => setHealth(null))
    api.listAgents().then((list) => {
      setAgents(list)
      const saved = localStorage.getItem('agentId')
      const id = list.find((a) => a.id === saved)?.id ?? list[0]?.id
      if (id) loadAgent(id)
    }).catch((e) => notify(`Can't reach the Studio API: ${e.message}`, true))
  }, [loadAgent, notify])

  // Lint the draft as it changes.
  useEffect(() => {
    if (!draft) return
    const t = window.setTimeout(() => { api.validate(draft).then((r) => setLint(r.issues)).catch(() => {}) }, 300)
    return () => window.clearTimeout(t)
  }, [draft])

  const dirty = !!agent && !!draft && (!same(agent.config, draft) || agent.guidelines !== guidelines)

  // ---- saving ----------------------------------------------------------------
  const save = useCallback(async (message: string) => {
    if (!agent || !draft) return
    try {
      const a = await api.saveAgent(agent.id, { config: draft, guidelines, message: message || 'Edited in the editor' })
      setAgent(a); setDraft(a.config); setSaving(null)
      setAgents(await api.listAgents())
      notify(`Saved v${a.version}`)
    } catch (e) { notify((e as Error).message, true) }
  }, [agent, draft, guidelines, notify])

  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 's') { e.preventDefault(); if (dirty) setSaving('') }
    }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [dirty])

  const onPositions = useCallback((p: Record<string, Pos>) => {
    if (!agent) return
    window.clearTimeout(positionsTimer.current)
    positionsTimer.current = window.setTimeout(() => {
      api.saveAgent(agent.id, { positions: p }).then((a) => setAgent((cur) => (cur ? { ...cur, positions: a.positions } : cur))).catch(() => {})
    }, 600)
  }, [agent])

  // ---- graph edits -----------------------------------------------------------
  const addNode = () => {
    if (!draft) return
    const name = uniqueName('new_step', draft.nodes.map((n) => n.name))
    setDraft({ ...draft, nodes: [...draft.nodes, { name, task_messages: [{ role: 'developer', content: '' }], edges: [] }] })
    setSelected({ node: name })
  }
  const connect = (source: string, target: string) => {
    if (!draft) return
    const src = draft.nodes.find((n) => n.name === source)!
    const fn = uniqueName(`go_to_${target}`, src.edges.map((e) => e.function))
    setDraft({ ...draft, nodes: draft.nodes.map((n) => (n.name === source ? { ...n, edges: [...n.edges, { function: fn, description: '', target, properties: {}, required: [] }] } : n)) })
    setSelected({ node: source, edge: fn })
  }
  const deleteNode = (name: string) => {
    if (!draft) return
    setDraft({ ...draft, nodes: draft.nodes.filter((n) => n.name !== name).map((n) => ({ ...n, edges: n.edges.filter((e) => e.target !== name) })) })
    setSelected(null)
  }
  const deleteEdge = (node: string, fn: string) => {
    if (!draft) return
    setDraft({ ...draft, nodes: draft.nodes.map((n) => (n.name === node ? { ...n, edges: n.edges.filter((e) => e.function !== fn) } : n)) })
  }

  // ---- copilot ---------------------------------------------------------------
  const showProposal = (p: Proposal, base: AgentConfig) => {
    setProposal(p.agent ? p : null)
    setProposalRun(null)
    setPreview(p.agent ? { kind: 'proposal', label: p.summary ?? 'Copilot proposal', config: withRemoved(p.agent, base, p.diff), diff: p.diff } : null)
  }

  const sendChat = async (text: string) => {
    if (!agent || !draft) return
    const history = chat.map((m) => ({ role: m.role, content: m.proposal ? `${m.content}\n(Proposed: ${m.proposal.summary ?? ''}; ${(m.proposal.changes || []).join('; ')})` : m.content }))
    setChat((c) => [...c, { role: 'user', content: text }])
    setBusyFor('copilot', draft.nodes.length > 2 ? 'Reading the agent and the guidelines…' : 'Designing the agent…')
    try {
      const p = await api.chat(agent.id, { instruction: text, config: draft, history, guidelines })
      setChat((c) => [...c, { role: 'assistant', content: p.reply || (p.agent ? 'Here is the proposed change.' : 'Done.'), proposal: p }])
      showProposal(p, draft)
    } catch (e) {
      setChat((c) => [...c, { role: 'assistant', content: (e as Error).message, error: true }])
    } finally { setBusyFor('copilot', null) }
  }

  const fixIssues = async (issueIds: string[]) => {
    if (!agent || !draft) return
    setTab('copilot')
    setChat((c) => [...c, { role: 'user', content: `Fix ${issueIds.length > 1 ? `these ${issueIds.length} issues` : 'this issue'}: ${[...new Set(issueIds.map((id) => calls.flatMap((x) => x.review?.issues ?? []).find((i) => i.id === id)?.title))].slice(0, 4).join('; ')}${issueIds.length > 4 ? '…' : ''}` }])
    setBusyFor('copilot', 'Diagnosing the root cause and writing a regression test from the call…')
    try {
      const p = await api.fix(agent.id, issueIds, draft)
      setChat((c) => [...c, { role: 'assistant', content: p.reply || 'Proposed fix below. Verify it with simulated calls before accepting.', proposal: p }])
      showProposal(p, draft)
    } catch (e) {
      setChat((c) => [...c, { role: 'assistant', content: (e as Error).message, error: true }])
    } finally { setBusyFor('copilot', null) }
  }

  const verifyProposal = async () => {
    if (!agent || !proposal?.agent) return
    setBusyFor('copilot', `Simulating ${agent.scenarios.length + proposal.scenarios.length} scenario(s) on the proposal and on the current version, in parallel. This can take a minute…`)
    try {
      // The proposal's new tests run as candidates: validated (red on the current version,
      // green on the proposal) but only added to the suite on Accept.
      const job = await api.runTests(agent.id, { config: proposal.agent, compare_with_current: true, trials, candidates: proposal.scenarios })
      const run = await waitForJob(job, (m) => setBusyFor('copilot', `Verifying · ${m}`))
      setProposalRun(run)
    } catch (e) { notify((e as Error).message, true) } finally { setBusyFor('copilot', null) }
  }

  // Autopilot: let the Copilot iterate on its own proposal until the simulated calls pass.
  const runAutopilot = async () => {
    if (!agent || !draft || !proposal?.agent) return
    const start = proposal
    setBusyFor('copilot', 'Autopilot: starting…')
    try {
      const job = await api.autopilot(agent.id, { agent: start.agent!, base: draft, scenarios: start.scenarios, goal: start.summary ?? '', trials, verified: proposalRun })
      const r = await waitForJob(job, (m) => setBusyFor('copilot', `Autopilot · ${m}`))
      const trail = r.rounds.map((x) => `round ${x.round}: ${x.passed}/${x.total}`).join(' → ')
      const next: Proposal = {
        ...start,
        agent: r.agent, diff: r.diff, diff_summary: r.diff_summary, lint: r.lint,
        changes: [...start.changes, ...r.rounds.flatMap((x) => x.notes.map((n) => `Round ${x.round}: ${n}`))],
        reply: `Autopilot finished (${trail}). Keeping round ${r.best_round}.`,
      }
      setChat((c) => [...c, { role: 'assistant', content: next.reply, proposal: next }])
      showProposal(next, draft)
      setProposalRun(r.run)
    } catch (e) {
      setChat((c) => [...c, { role: 'assistant', content: (e as Error).message, error: true }])
    } finally { setBusyFor('copilot', null) }
  }

  const acceptProposal = async () => {
    if (!agent || !proposal?.agent) return
    try {
      const verdict = (name: string) => proposalRun?.results.find((r) => r.candidate && r.name === name)?.admission?.status
      const missing = proposal.scenarios
        .filter((s) => picked[s.name] !== false && !agent.scenarios.some((x) => x.name === s.name))
        .map((s) => ({ ...s, origin: s.origin ?? 'copilot', ...(verdict(s.name) === 'too_strict' ? { graph: {} } : {}) }))
      if (missing.length) await api.addScenarios(agent.id, missing)
      const a = await api.saveAgent(agent.id, { config: proposal.agent, guidelines, message: proposal.summary ?? 'Copilot change', source: 'copilot', resolves: proposal.resolves ?? [] })
      setAgent(a); setDraft(a.config); setProposal(null); setPreview(null)
      setCalls(await api.listCalls(agent.id))
      setAgents(await api.listAgents())
      setChat((c) => [...c, { role: 'assistant', content: `Applied as v${a.version}.` }])
      notify(`Accepted · v${a.version}`)
    } catch (e) { notify((e as Error).message, true) }
  }
  const rejectProposal = () => {
    setProposal(null); setPreview(null)
    setChat((c) => [...c, { role: 'assistant', content: 'Discarded. Tell me what to do differently.' }])
  }

  // ---- calls & tests ---------------------------------------------------------
  const review = async (ids?: string[], force = false) => {
    if (!agent) return
    setBusyFor('calls', 'Reviewing calls against the guidelines, then grouping issues by root cause…')
    try {
      setCalls(await api.reviewCalls(agent.id, ids, force))
      const a = await api.getAgent(agent.id)
      setAgent((cur) => (cur ? { ...cur, issue_clusters: a.issue_clusters } : cur))
    } catch (e) { notify((e as Error).message, true) } finally { setBusyFor('calls', null) }
  }
  const recluster = async () => {
    if (!agent) return
    setBusyFor('calls', 'Grouping issues by root cause…')
    try { const c = await api.cluster(agent.id); setAgent({ ...agent, issue_clusters: c }) } catch (e) { notify((e as Error).message, true) } finally { setBusyFor('calls', null) }
  }
  const issueStatus = async (issueId: string, status: string) => {
    if (!agent) return
    await api.setIssueStatus(agent.id, issueId, status)
    setCalls(await api.listCalls(agent.id))
  }
  const runTests = async (ids?: string[]) => {
    if (!agent) return
    setBusyFor('tests', `Simulating ${ids?.length ?? agent.scenarios.length} call(s) on v${agent.version}…`)
    try {
      const job = await api.runTests(agent.id, { scenario_ids: ids, trials })
      const run = await waitForJob(job, (m) => setBusyFor('tests', m))
      setAgent({ ...agent, last_test_run: run })
    } catch (e) { notify((e as Error).message, true) } finally { setBusyFor('tests', null) }
  }
  const generateScenarios = async () => {
    if (!agent) return
    if (agent.guidelines !== guidelines) await api.saveAgent(agent.id, { guidelines })
    setBusyFor('tests', 'Writing scenarios from the guidelines…')
    try { const s = await api.generateScenarios(agent.id); setAgent({ ...agent, scenarios: s, guidelines }) } catch (e) { notify((e as Error).message, true) } finally { setBusyFor('tests', null) }
  }

  // ---- test call ---------------------------------------------------------------
  const onCallEnded = useCallback(() => { if (agent) api.listCalls(agent.id).then(setCalls).catch(() => {}) }, [agent])
  const call = useTestCall(onCallEnded)
  const startCall = () => {
    if (!agent || !draft) return
    if (lint.some((l) => l.level === 'error')) { notify('Fix the errors in the graph before calling.', true); return }
    setPreview(null); setShowCall(true)
    call.start(agent.id, draft)
  }

  // ---- derived -----------------------------------------------------------------
  const openIssues = useMemo(() => calls.flatMap((c) => c.review?.issues ?? []).filter((i) => i.status === 'open'), [calls])
  const issueCounts = useMemo(() => {
    const m: Record<string, number> = {}
    openIssues.forEach((i) => { if (i.node) m[i.node] = (m[i.node] ?? 0) + 1 })
    return m
  }, [openIssues])

  const previewVersion = async (v: number) => {
    if (!agent || !draft) return
    const old = (await api.getVersion(agent.id, v)).config
    const d = await diffApi(draft, old)
    setPreview({ kind: 'version', label: `v${v} compared with your current agent`, config: withRemoved(old, draft, d), diff: d })
  }

  const createAgent = async () => {
    if (!newAgent) return
    try {
      const a = await api.createAgent({ name: newAgent.name || 'New agent', guidelines: newAgent.guidelines })
      setAgents(await api.listAgents()); setNewAgent(null)
      await loadAgent(a.id)
      if (newAgent.guidelines.trim()) { setTab('copilot'); setPendingBuild(a.id) }
    } catch (e) { notify((e as Error).message, true) }
  }
  // After creating an agent from guidelines, kick off the first build once it's loaded.
  useEffect(() => {
    if (pendingBuild && agent?.id === pendingBuild && draft) {
      setPendingBuild(null)
      sendChat('Build the agent from the guidelines')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingBuild, agent, draft])

  if (!agent || !draft) {
    return <div className="loading">{toast ? toast.text : 'Loading Agent Studio…'}</div>
  }

  const canvasConfig = preview?.config ?? draft
  const readOnly = !!preview

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">Prosper <span>Agent Studio</span></div>
        <select className="agent-select" value={agent.id} onChange={(e) => {
          if (dirty && !confirm('Discard unsaved changes?')) return
          loadAgent(e.target.value)
        }}>
          {agents.map((a) => <option key={a.id} value={a.id}>{a.name} (v{a.version})</option>)}
        </select>
        <button className="btn btn-sm btn-ghost" onClick={() => setNewAgent({ name: '', guidelines: '' })}>+ New agent</button>
        <span className="muted small">v{agent.version}{dirty && ' · unsaved changes'}</span>
        <span className="spacer" />
        {health && (!health.openai || !health.elevenlabs) && <span className="warn small" title="Fill backend/.env">⚠ missing {[!health.openai && 'OPENAI_API_KEY', !health.elevenlabs && 'ELEVENLABS_API_KEY'].filter(Boolean).join(', ')}</span>}
        {saving !== null ? (
          <form className="save-form" onSubmit={(e) => { e.preventDefault(); save(saving) }}>
            <input autoFocus placeholder="What changed? (optional)" value={saving} onChange={(e) => setSaving(e.target.value)} />
            <button className="btn btn-primary btn-sm">Save version</button>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setSaving(null)}>Cancel</button>
          </form>
        ) : (
          <>
            <button className="btn btn-sm" disabled={!dirty} onClick={() => { setDraft(agent.config); setGuidelines(agent.guidelines) }}>Discard</button>
            <button className="btn btn-sm" disabled={!dirty} onClick={() => setSaving('')}>Save</button>
          </>
        )}
        {call.state === 'live' || call.state === 'connecting'
          ? <button className="btn btn-danger btn-sm" onClick={call.stop}>■ Hang up</button>
          : <button className="btn btn-call btn-sm" onClick={startCall}>☎ Test call{dirty ? ' (draft)' : ''}</button>}
      </header>

      <div className="main">
        <aside className="left">
          <Inspector config={canvasConfig} guidelines={guidelines} selected={selected} lint={preview ? (proposal?.lint ?? []) : lint} readOnly={readOnly}
            onChange={setDraft} onGuidelines={setGuidelines} onSelect={setSelected} />
        </aside>

        <section className="center">
          {preview && (
            <div className={`preview-bar preview-${preview.kind}`}>
              <span><strong>{preview.kind === 'proposal' ? 'Reviewing Copilot proposal:' : 'Viewing'}</strong> {preview.label}</span>
              <span className="legend"><i className="lg-added" />added <i className="lg-changed" />changed <i className="lg-removed" />removed</span>
              <span className="spacer" />
              {preview.kind === 'proposal' ? (
                <>
                  <button className="btn btn-primary btn-sm" onClick={acceptProposal} disabled={!!busy.copilot}>Accept</button>
                  <button className="btn btn-sm" onClick={rejectProposal}>Reject</button>
                </>
              ) : <button className="btn btn-sm" onClick={() => setPreview(null)}>Back to editor</button>}
            </div>
          )}
          <div className="canvas-wrap">
            <div className="canvas-tools">
              {!readOnly && <button className="btn btn-sm" onClick={addNode}>+ Node</button>}
              <button className="btn btn-sm btn-ghost" onClick={() => setLayoutKey((k) => k + 1)}>Auto layout</button>
              {lint.some((l) => l.level === 'error') && !readOnly && <span className="badge badge-error">{lint.filter((l) => l.level === 'error').length} error(s)</span>}
            </div>
            <ReactFlowProvider>
              <Canvas key={preview ? `preview-${preview.label}` : 'edit'} config={canvasConfig} positions={agent.positions} readOnly={readOnly} diff={preview?.diff}
                activeNode={showCall ? call.node : null} visited={showCall ? call.visited : []}
                issueCounts={preview ? {} : issueCounts} lint={readOnly ? [] : lint} selected={selected} onSelect={setSelected}
                onPositions={onPositions} onConnect={connect} onDeleteNode={deleteNode} onDeleteEdge={deleteEdge} layoutKey={layoutKey} />
            </ReactFlowProvider>
          </div>
          {showCall && <CallPanel call={call} onClose={() => setShowCall(false)} />}
        </section>

        <aside className="right">
          <nav className="tabs">
            <button className={tab === 'copilot' ? 'on' : ''} onClick={() => setTab('copilot')}>Copilot{busy.copilot && <Spinner />}</button>
            <button className={tab === 'calls' ? 'on' : ''} onClick={() => setTab('calls')}>Calls{busy.calls && <Spinner />}{openIssues.length > 0 && <span className="count">{openIssues.length}</span>}</button>
            <button className={tab === 'tests' ? 'on' : ''} onClick={() => setTab('tests')}>Tests{busy.tests && <Spinner />}<span className="count count-muted">{agent.scenarios.length}</span></button>
            <button className={tab === 'history' ? 'on' : ''} onClick={() => setTab('history')}>History</button>
          </nav>
          {tab === 'copilot' && <Copilot messages={chat} busy={busy.copilot} hasAgentNodes={draft.nodes.length > 0} hasGuidelines={!!guidelines.trim()}
            openIssues={openIssues.length} proposal={proposal} proposalRun={proposalRun} onSend={sendChat}
            onAccept={acceptProposal} onReject={rejectProposal} onRunTests={verifyProposal} onAutopilot={runAutopilot} picked={picked} onPick={(name, on) => setPicked((c) => ({ ...c, [name]: on }))} onGoToCalls={() => setTab('calls')} />}
          {tab === 'calls' && <Calls calls={calls} clusters={agent.issue_clusters ?? []} onRecluster={recluster} busy={busy.calls} onReview={review} onFix={fixIssues} onIssueStatus={issueStatus}
            onFocusNode={(n) => { setPreview(null); setSelected({ node: n }) }} />}
          {tab === 'tests' && <Tests trials={trials} onTrials={setTrials} scenarios={agent.scenarios} lastRun={agent.last_test_run}
            requirements={agent.requirements ?? []}
            onSaveRequirements={async (reqs) => { setAgent(await api.saveRequirements(agent.id, reqs)); notify('Requirements saved: tests updated') }}
            onGenerateRequirements={async () => { try { setAgent(await api.generateRequirements(agent.id)) } catch (e) { notify(String(e)) } }} busy={busy.tests} hasGuidelines={!!guidelines.trim()}
            onGenerate={generateScenarios} onRun={runTests}
            onDelete={async (id) => setAgent({ ...agent, scenarios: await api.deleteScenario(agent.id, id) })}
            onEdit={async (id, patch) => setAgent({ ...agent, scenarios: await api.editScenario(agent.id, id, patch) })}
            onReviewSuite={() => api.reviewSuite(agent.id).then((r) => r.findings)}
            onAdd={async (s) => setAgent({ ...agent, scenarios: await api.addScenarios(agent.id, [{ ...s, origin: 'manual' }]) })} />}
          {tab === 'history' && <History versions={agent.versions} current={agent.version} onPreview={previewVersion}
            onRestore={async (v) => {
              if (dirty && !confirm('Discard unsaved changes?')) return
              const a = await api.restore(agent.id, v); setAgent(a); setDraft(a.config); setPreview(null); notify(`Restored as v${a.version}`)
              setAgents(await api.listAgents())
            }} />}
        </aside>
      </div>

      {newAgent && (
        <div className="modal-bg" onClick={() => setNewAgent(null)}>
          <form className="modal" onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); createAgent() }}>
            <h3>New agent</h3>
            <input autoFocus placeholder="Name, e.g. Riverside Dental Scheduler" value={newAgent.name} onChange={(e) => setNewAgent({ ...newAgent, name: e.target.value })} />
            <textarea rows={12} placeholder="Paste the client's guidelines (optional). The Copilot will build the first version from them." value={newAgent.guidelines}
              onChange={(e) => setNewAgent({ ...newAgent, guidelines: e.target.value })} />
            <div className="proposal-actions">
              <button className="btn btn-primary">{newAgent.guidelines.trim() ? 'Create and build with Copilot' : 'Create blank agent'}</button>
              <button type="button" className="btn btn-ghost" onClick={() => setNewAgent(null)}>Cancel</button>
            </div>
          </form>
        </div>
      )}
      {toast && <div className={`toast ${toast.error ? 'toast-error' : ''}`}>{toast.text}</div>}
    </div>
  )
}
