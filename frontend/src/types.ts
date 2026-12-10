export type JsonSchemaProp = { type: string; description?: string; enum?: string[] }

export type Edge = {
  function: string
  description: string
  target: string
  properties: Record<string, JsonSchemaProp>
  required: string[]
}

export type TaskMessage = { role: string; content: string }

export type AgentNode = {
  name: string
  task_messages: TaskMessage[]
  role_message?: string | null
  edges: Edge[]
  pre_actions?: unknown[]
  post_actions?: unknown[]
  end?: boolean
}

export type AgentConfig = {
  name: string
  persona: string
  initial_node: string
  voice_id: string
  model: string
  stt_language?: string
  nodes: AgentNode[]
}

export type LintIssue = { level: 'error' | 'warning'; message: string; node?: string | null; edge?: string | null }

export type Version = { version: number; created_at: number; message: string; source: string }

export type GraphChecks = { reach?: string[]; avoid?: string[]; call?: string[] }
export type Requirement = { id: string; text: string }
export type Scenario = { id: string; name: string; caller: string; expected: string; requirements?: string[]; custom?: string[]; assertions?: string[]; graph?: GraphChecks; origin: string }
export type SuiteFinding = { kind: 'duplicate' | 'conflict' | 'unclear' | 'overconstrained'; scenario_ids: string[]; keep: string | null; why: string; suggestion: string; fix?: 'delete' | 'drop_graph' }

export type Agent = {
  id: string
  name: string
  guidelines: string
  positions: Record<string, { x: number; y: number }>
  scenarios: Scenario[]
  requirements?: Requirement[]
  config: AgentConfig
  version: number
  versions: Version[]
  lint: LintIssue[]
  last_test_run?: TestRun
  issue_clusters?: IssueCluster[]
}

export type IssueCluster = {
  title: string
  root_cause: string
  node?: string | null
  severity: 'high' | 'medium' | 'low'
  fix: string
  issue_ids: string[]
  calls: number
}

export type Turn = { role: 'agent' | 'caller'; text: string; node?: string | null }

export type Issue = {
  id: string
  title: string
  severity: 'high' | 'medium' | 'low'
  category: string
  node?: string | null
  evidence: string
  guideline?: string | null
  fix: string
  status: 'open' | 'fixed' | 'dismissed'
  fixed_in_version?: number
}

export type Call = {
  id: string
  agent_id: string
  version: number | null
  source: 'production' | 'test_call'
  caller?: string
  created_at: number
  duration_secs?: number
  latencies?: number[]
  client_flag?: string
  transcript: Turn[]
  path?: { node: string }[]
  review?: { summary: string; outcome: string; issues: Issue[] }
  review_error?: string
}

export type ConfigDiff = {
  agent: string[]
  nodes_added: string[]
  nodes_removed: string[]
  nodes_changed: Record<string, string[]>
  edges_added: { node: string; function: string; target: string }[]
  edges_removed: { node: string; function: string; target: string }[]
  edges_changed: { node: string; function: string; fields: string[] }[]
}

export type NewScenario = { name: string; caller: string; expected?: string; requirements?: string[]; assertions?: string[]; graph?: GraphChecks; origin?: string }

export type Proposal = {
  reply: string
  summary: string | null
  changes: string[]
  agent: AgentConfig | null
  diff: ConfigDiff | null
  diff_summary: string | null
  lint: LintIssue[]
  scenarios: NewScenario[]
  open_questions: string[]
  resolves?: string[]
}

export type ScenarioResult = {
  scenario_id: string
  name: string
  passed: boolean
  summary: string
  checks: { check: string; kind?: 'assertion' | 'graph' | 'safety' | 'expected' | 'note'; passed: boolean; note: string }[]
  transcript: Turn[]
  path: string[]
  ended: string
  error?: string
  suspect_graph?: string[]
  candidate?: boolean
  admission?: { status: 'admit' | 'not_fixed_yet' | 'too_strict' | 'no_repro' | 'error'; reason: string; recommended: boolean }
  pass_rate?: number
  trials?: number
  wins?: number
}

export type TestRun = {
  id: string
  created_at: number
  target: string
  results: ScenarioResult[]
  baseline: ScenarioResult[] | null
  trials?: number
}

export type JobEvent = { stage: string; message: string; round?: number; passed?: number; total?: number; failing?: string[] }

export type Job<T> = { id: string; kind: string; status: 'running' | 'done' | 'error'; events: JobEvent[]; result: T | null; error: string | null }

export type AutopilotResult = {
  agent: AgentConfig
  diff: ConfigDiff
  diff_summary: string
  lint: LintIssue[]
  best_round: number
  rounds: { round: number; passed: number; total: number; notes: string[] }[]
  run: TestRun
}
