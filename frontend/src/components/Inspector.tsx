import { useState } from 'react'
import { renameNode, slug } from '../graph'
import type { AgentConfig, AgentNode, Edge, JsonSchemaProp, LintIssue } from '../types'

type Props = {
  config: AgentConfig
  guidelines: string
  selected: { node: string; edge?: string } | null
  lint: LintIssue[]
  readOnly?: boolean
  onChange: (c: AgentConfig) => void
  onGuidelines: (g: string) => void
  onSelect: (s: { node: string; edge?: string } | null) => void
}

export default function Inspector(p: Props) {
  const node = p.selected ? p.config.nodes.find((n) => n.name === p.selected!.node) : undefined
  if (!node) return <AgentSettings {...p} />
  return <NodeEditor key={node.name} {...p} node={node} />
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="field">
      <span className="field-label">{label}{hint && <span className="field-hint"> · {hint}</span>}</span>
      {children}
    </label>
  )
}

function AgentSettings({ config, guidelines, lint, readOnly, onChange, onGuidelines, onSelect }: Props) {
  const set = (patch: Partial<AgentConfig>) => onChange({ ...config, ...patch })
  const global = lint.filter((l) => !l.node)
  return (
    <div className="inspector">
      <h3>Agent</h3>
      <Field label="Name">
        <input value={config.name} disabled={readOnly} onChange={(e) => set({ name: e.target.value })} />
      </Field>
      <Field label="Persona" hint="system prompt for every node">
        <textarea rows={6} value={config.persona} disabled={readOnly} onChange={(e) => set({ persona: e.target.value })} />
      </Field>
      <Field label="Start node">
        <select value={config.initial_node} disabled={readOnly} onChange={(e) => set({ initial_node: e.target.value })}>
          {config.nodes.map((n) => <option key={n.name}>{n.name}</option>)}
        </select>
      </Field>
      <div className="row">
        <Field label="LLM model" hint="mini = faster replies">
          <input list="llm-models" value={config.model} disabled={readOnly} onChange={(e) => set({ model: e.target.value })} />
          <datalist id="llm-models"><option value="gpt-4.1-mini" /><option value="gpt-4.1" /><option value="gpt-4o" /><option value="gpt-4o-mini" /></datalist>
        </Field>
        <Field label="ElevenLabs voice id"><input value={config.voice_id} disabled={readOnly} onChange={(e) => set({ voice_id: e.target.value })} /></Field>
      </div>
      <Field label="Speech-to-text language" hint="pin it if names come out garbled">
        <select value={config.stt_language ?? ''} disabled={readOnly} onChange={(e) => set({ stt_language: e.target.value })}>
          <option value="">Auto-detect (bilingual callers)</option>
          <option value="en">English</option><option value="es">Spanish</option>
        </select>
      </Field>
      <Field label="Client guidelines" hint="the spec the Copilot builds, reviews and tests against">
        <textarea rows={12} value={guidelines} disabled={readOnly} placeholder="Paste the clinic's guidelines here…" onChange={(e) => onGuidelines(e.target.value)} />
      </Field>
      {global.length > 0 && <LintList items={global} />}
      <h4>Nodes</h4>
      <ul className="node-list">
        {config.nodes.map((n) => (
          <li key={n.name}><button className="link" onClick={() => onSelect({ node: n.name })}>{n.name}</button>
            <span className="muted"> → {n.end ? 'ends call' : n.edges.map((e) => e.target).join(', ') || 'no transitions'}</span></li>
        ))}
      </ul>
    </div>
  )
}

function LintList({ items }: { items: LintIssue[] }) {
  return (
    <ul className="lint-list">
      {items.map((l, i) => <li key={i} className={`lint-${l.level}`}>{l.level === 'error' ? '✖' : '⚠'} {l.message}</li>)}
    </ul>
  )
}

function NodeEditor({ config, node, lint, readOnly, onChange, onSelect, selected }: Props & { node: AgentNode }) {
  const [nameDraft, setNameDraft] = useState(node.name)
  const updateNode = (patch: Partial<AgentNode>) =>
    onChange({ ...config, nodes: config.nodes.map((n) => (n.name === node.name ? { ...n, ...patch } : n)) })
  const updateEdge = (i: number, patch: Partial<Edge>) => updateNode({ edges: node.edges.map((e, j) => (j === i ? { ...e, ...patch } : e)) })
  const commitName = () => {
    const next = slug(nameDraft)
    if (next && next !== node.name && !config.nodes.some((n) => n.name === next)) {
      onChange(renameNode(config, node.name, next))
      onSelect({ node: next })
    } else setNameDraft(node.name)
  }
  const nodeLint = lint.filter((l) => l.node === node.name)
  const others = config.nodes.filter((n) => n.name !== node.name)

  return (
    <div className="inspector">
      <div className="inspector-head">
        <button className="link" onClick={() => onSelect(null)}>← Agent</button>
        {!readOnly && <button className="btn btn-danger btn-sm" onClick={() => {
          onChange({ ...config, nodes: config.nodes.filter((n) => n.name !== node.name).map((n) => ({ ...n, edges: n.edges.filter((e) => e.target !== node.name) })) })
          onSelect(null)
        }}>Delete node</button>}
      </div>
      <Field label="Node name">
        <input value={nameDraft} disabled={readOnly} onChange={(e) => setNameDraft(e.target.value)} onBlur={commitName} onKeyDown={(e) => e.key === 'Enter' && commitName()} />
      </Field>
      {nodeLint.length > 0 && <LintList items={nodeLint} />}
      <Field label="Task instructions" hint="what the agent does in this step">
        {node.task_messages.map((m, i) => (
          <textarea key={i} rows={5} value={m.content} disabled={readOnly}
            onChange={(e) => updateNode({ task_messages: node.task_messages.map((t, j) => (j === i ? { ...t, content: e.target.value } : t)) })} />
        ))}
        {node.task_messages.length === 0 && !readOnly &&
          <button className="btn btn-sm" onClick={() => updateNode({ task_messages: [{ role: 'developer', content: '' }] })}>+ Add instructions</button>}
      </Field>
      <Field label="Persona override" hint="optional, replaces the agent persona in this node">
        <textarea rows={2} value={node.role_message ?? ''} disabled={readOnly} placeholder="(uses the agent persona)"
          onChange={(e) => updateNode({ role_message: e.target.value || null })} />
      </Field>
      <label className="check">
        <input type="checkbox" checked={!!node.end} disabled={readOnly} onChange={(e) => updateNode({ end: e.target.checked })} />
        End the call after the agent speaks in this node
      </label>

      <h4>Transitions <span className="muted">(tools the LLM calls to move on)</span></h4>
      {node.edges.map((e, i) => (
        <div key={i} className={`edge-card ${selected?.edge === e.function ? 'edge-selected' : ''}`}>
          <div className="row">
            <Field label="Function"><input className="mono" value={e.function} disabled={readOnly} onChange={(ev) => updateEdge(i, { function: slug(ev.target.value) })} /></Field>
            <Field label="Goes to">
              <select value={e.target} disabled={readOnly} onChange={(ev) => updateEdge(i, { target: ev.target.value })}>
                {!config.nodes.some((n) => n.name === e.target) && <option value={e.target}>{e.target} (missing)</option>}
                {config.nodes.map((n) => <option key={n.name}>{n.name}</option>)}
              </select>
            </Field>
          </div>
          <Field label="When to take it">
            <textarea rows={2} value={e.description} disabled={readOnly} onChange={(ev) => updateEdge(i, { description: ev.target.value })} />
          </Field>
          <PropsEditor edge={e} readOnly={readOnly} onChange={(patch) => updateEdge(i, patch)} />
          {!readOnly && <button className="btn btn-sm btn-ghost" onClick={() => updateNode({ edges: node.edges.filter((_, j) => j !== i) })}>Remove transition</button>}
        </div>
      ))}
      {!readOnly && others.length > 0 && (
        <button className="btn btn-sm" onClick={() => updateNode({
          edges: [...node.edges, { function: `go_to_${others[0].name}`, description: '', target: others[0].name, properties: {}, required: [] }],
        })}>+ Add transition</button>
      )}
    </div>
  )
}

function PropsEditor({ edge, readOnly, onChange }: { edge: Edge; readOnly?: boolean; onChange: (p: Partial<Edge>) => void }) {
  const entries = Object.entries(edge.properties)
  const setProp = (old: string, name: string, prop: JsonSchemaProp, req: boolean) => {
    const props: Record<string, JsonSchemaProp> = {}
    entries.forEach(([k, v]) => { props[k === old ? name : k] = k === old ? prop : v })
    const required = edge.required.filter((r) => r !== old)
    if (req) required.push(name)
    onChange({ properties: props, required })
  }
  return (
    <div className="props">
      <div className="field-label">Data collected on this transition</div>
      {entries.length === 0 && <div className="muted small">Nothing collected.</div>}
      {entries.map(([k, v]) => (
        <div key={k} className="prop-row">
          <input className="mono" value={k} disabled={readOnly} onChange={(e) => setProp(k, slug(e.target.value), v, edge.required.includes(k))} />
          <select value={v.type} disabled={readOnly} onChange={(e) => setProp(k, k, { ...v, type: e.target.value }, edge.required.includes(k))}>
            {['string', 'number', 'integer', 'boolean'].map((t) => <option key={t}>{t}</option>)}
          </select>
          <input placeholder="description" value={v.description ?? ''} disabled={readOnly} onChange={(e) => setProp(k, k, { ...v, description: e.target.value }, edge.required.includes(k))} />
          <input placeholder="options (a, b, c)" value={(v.enum ?? []).join(', ')} disabled={readOnly}
            onChange={(e) => {
              const list = e.target.value.split(',').map((s) => s.trim()).filter(Boolean)
              const { enum: _drop, ...rest } = v
              void _drop
              setProp(k, k, list.length ? { ...rest, enum: list } : rest, edge.required.includes(k))
            }} />
          <label className="check small" title="required"><input type="checkbox" checked={edge.required.includes(k)} disabled={readOnly} onChange={(e) => setProp(k, k, v, e.target.checked)} />req</label>
          {!readOnly && <button className="btn btn-sm btn-ghost" onClick={() => {
            const props = { ...edge.properties }; delete props[k]
            onChange({ properties: props, required: edge.required.filter((r) => r !== k) })
          }}>✕</button>}
        </div>
      ))}
      {!readOnly && <button className="btn btn-sm btn-ghost" onClick={() => {
        let name = 'field'; let i = 2
        while (edge.properties[name]) name = `field_${i++}`
        onChange({ properties: { ...edge.properties, [name]: { type: 'string', description: '' } }, required: [...edge.required, name] })
      }}>+ Field</button>}
    </div>
  )
}
