import type { Agent, AgentConfig, AutopilotResult, Call, IssueCluster, Job, LintIssue, NewScenario, Proposal, Requirement, Scenario, TestRun, SuiteFinding } from './types'

async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`
    try {
      const j = await res.json()
      msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail ?? j)
    } catch { /* not json */ }
    throw new Error(msg)
  }
  return res.json() as Promise<T>
}

export const api = {
  health: () => req<{ openai: boolean; elevenlabs: boolean }>('GET', '/api/health'),
  listAgents: () => req<{ id: string; name: string; version: number }[]>('GET', '/api/agents'),
  createAgent: (body: { name?: string; guidelines?: string; config?: AgentConfig }) => req<Agent>('POST', '/api/agents', body),
  getAgent: (id: string) => req<Agent>('GET', `/api/agents/${id}`),
  saveAgent: (id: string, body: { config?: AgentConfig; message?: string; source?: string; guidelines?: string; positions?: Agent['positions']; resolves?: string[] }) =>
    req<Agent>('PUT', `/api/agents/${id}`, body),
  deleteAgent: (id: string) => req('DELETE', `/api/agents/${id}`),
  restore: (id: string, version: number) => req<Agent>('POST', `/api/agents/${id}/restore/${version}`),
  getVersion: (id: string, version: number) => req<{ config: AgentConfig }>('GET', `/api/agents/${id}/versions/${version}`),
  validate: (config: AgentConfig) => req<{ issues: LintIssue[] }>('POST', '/api/validate', { config }),

  listCalls: (id: string) => req<Call[]>('GET', `/api/agents/${id}/calls`),
  reviewCalls: (id: string, call_ids?: string[], force = false) => req<Call[]>('POST', `/api/agents/${id}/calls/review`, { call_ids, force }),
  cluster: (id: string) => req<IssueCluster[]>('POST', `/api/agents/${id}/issues/cluster`),
  setIssueStatus: (id: string, issueId: string, status: string) =>
    req<Call>('POST', `/api/agents/${id}/issues/${encodeURIComponent(issueId)}/status`, { status }),

  addScenarios: (id: string, scenarios: NewScenario[]) => req<Scenario[]>('POST', `/api/agents/${id}/scenarios`, scenarios),
  reviewSuite: (id: string) => req<{ findings: SuiteFinding[] }>('POST', `/api/agents/${id}/scenarios/review`),
  editScenario: (id: string, sid: string, patch: Partial<Pick<Scenario, 'name' | 'caller' | 'assertions' | 'graph'>>) => req<Scenario[]>('PATCH', `/api/agents/${id}/scenarios/${sid}`, patch),
  saveRequirements: (id: string, requirements: Requirement[]) => req<Agent>('PUT', `/api/agents/${id}/requirements`, { requirements }),
  generateRequirements: (id: string) => req<Agent>('POST', `/api/agents/${id}/requirements/generate`),
  deleteScenario: (id: string, sid: string) => req<Scenario[]>('DELETE', `/api/agents/${id}/scenarios/${sid}`),
  generateScenarios: (id: string) => req<Scenario[]>('POST', `/api/agents/${id}/scenarios/generate`),
  runTests: (id: string, body: { config?: AgentConfig; scenario_ids?: string[]; compare_with_current?: boolean; trials?: number; candidates?: NewScenario[] }) =>
    req<Job<TestRun>>('POST', `/api/agents/${id}/tests/run`, { ...body, background: true }),

  chat: (id: string, body: { instruction: string; config: AgentConfig; history: { role: string; content: string }[]; guidelines?: string }) =>
    req<Proposal>('POST', `/api/agents/${id}/copilot/chat`, body),
  autopilot: (id: string, body: { agent: AgentConfig; base?: AgentConfig; scenarios: NewScenario[]; goal?: string; max_rounds?: number; trials?: number; verified?: TestRun | null }) =>
    req<Job<AutopilotResult>>('POST', `/api/agents/${id}/copilot/autopilot`, body),
  job: <T,>(jobId: string) => req<Job<T>>('GET', `/api/jobs/${jobId}`),
  fix: (id: string, issue_ids: string[], config?: AgentConfig) => req<Proposal>('POST', `/api/agents/${id}/copilot/fix`, { issue_ids, config }),
}

export const diffApi = (old: unknown, next: unknown) => req<import('./types').ConfigDiff>('POST', '/api/diff', { old, new: next })

/** Poll a background job until it finishes, reporting each new progress message. */
export async function waitForJob<T>(job: Job<T>, onProgress: (message: string) => void): Promise<T> {
  while (job.status === 'running') {
    await new Promise((r) => setTimeout(r, 1200))
    job = await api.job<T>(job.id)
    const last = job.events[job.events.length - 1]
    if (last) onProgress(last.message)
  }
  if (job.status === 'error' || job.result === null) throw new Error(job.error ?? 'Job failed')
  return job.result
}
