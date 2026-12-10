import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Background, Controls, Handle, MarkerType, MiniMap, Position, ReactFlow,
  type Connection, type Edge as RFEdge, type Node as RFNode, type NodeProps,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { edgeDiffStatus, layout, nodeDiffStatus, type DiffStatus, type Pos } from '../graph'
import type { AgentConfig, ConfigDiff, LintIssue } from '../types'

type NodeData = {
  name: string
  task: string
  initial: boolean
  end: boolean
  active: boolean
  visited: boolean
  diff: DiffStatus
  issues: number
  lint: LintIssue[]
}
type AgentRFNode = RFNode<NodeData, 'agent'>

function AgentNodeView({ data, selected }: NodeProps<AgentRFNode>) {
  const cls = ['agent-node', selected && 'selected', data.active && 'active', data.visited && 'visited',
    data.diff && `diff-${data.diff}`, data.end && 'end'].filter(Boolean).join(' ')
  const errors = data.lint.filter((l) => l.level === 'error').length
  const warnings = data.lint.length - errors
  return (
    <div className={cls}>
      <Handle type="target" position={Position.Top} />
      <div className="agent-node-head">
        <span className="agent-node-name">{data.name}</span>
        {data.initial && <span className="pill pill-start">start</span>}
        {data.end && <span className="pill pill-end">end</span>}
        {data.diff && <span className={`pill pill-${data.diff}`}>{data.diff}</span>}
      </div>
      <div className="agent-node-task">{data.task || <em>No instructions yet</em>}</div>
      <div className="agent-node-foot">
        {data.issues > 0 && <span className="badge badge-issue" title="Open issues from calls">⚠ {data.issues}</span>}
        {errors > 0 && <span className="badge badge-error" title="Lint errors">{errors} error</span>}
        {warnings > 0 && <span className="badge badge-warn" title={data.lint.map((l) => l.message).join('\n')}>{warnings} warning</span>}
        {data.active && <span className="badge badge-live">● live</span>}
      </div>
      {!data.end && <Handle type="source" position={Position.Bottom} />}
    </div>
  )
}

const nodeTypes = { agent: AgentNodeView }

type Props = {
  config: AgentConfig
  positions: Record<string, Pos>
  readOnly?: boolean
  diff?: ConfigDiff | null
  activeNode?: string | null
  visited?: string[]
  issueCounts?: Record<string, number>
  lint?: LintIssue[]
  selected?: { node: string; edge?: string } | null
  onSelect?: (sel: { node: string; edge?: string } | null) => void
  onPositions?: (p: Record<string, Pos>) => void
  onConnect?: (source: string, target: string) => void
  onDeleteNode?: (name: string) => void
  onDeleteEdge?: (node: string, fn: string) => void
  layoutKey?: number
}

export default function Canvas(props: Props) {
  const { config, diff, activeNode, visited = [], issueCounts = {}, lint = [], readOnly } = props
  const [rfNodes, setRfNodes] = useState<AgentRFNode[]>([])

  // Build node data from the config; keep React Flow's own state (measured size,
  // dragged position) for nodes that already exist. New nodes get auto-layout.
  useEffect(() => {
    setRfNodes((prev) => {
      const current: Record<string, Pos> = {}
      prev.forEach((n) => { current[n.id] = n.position })
      const pos = layout(config, { ...props.positions, ...current })
      return config.nodes.map((n) => {
        const data: NodeData = {
          name: n.name,
          task: n.task_messages.map((m) => m.content).join(' ').slice(0, 140),
          initial: config.initial_node === n.name,
          end: !!n.end,
          active: activeNode === n.name,
          visited: visited.includes(n.name),
          diff: nodeDiffStatus(diff, n.name),
          issues: issueCounts[n.name] ?? 0,
          lint: lint.filter((l) => l.node === n.name),
        }
        const old = prev.find((o) => o.id === n.name)
        const selected = props.selected?.node === n.name && !props.selected?.edge
        return old
          ? { ...old, data, selected, deletable: !readOnly }
          : { id: n.name, type: 'agent' as const, position: pos[n.name], data, selected, deletable: !readOnly }
      })
    })
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [config, props.positions, props.selected, activeNode, visited.join(','), diff, JSON.stringify(issueCounts), lint, readOnly])

  useEffect(() => {
    if (!props.layoutKey) return
    const p = layout(config, {}, true)
    setRfNodes((prev) => prev.map((n) => ({ ...n, position: p[n.id] ?? n.position })))
    props.onPositions?.(p)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.layoutKey])

  const edges: RFEdge[] = useMemo(() => config.nodes.flatMap((n) => n.edges
    .filter((e) => config.nodes.some((m) => m.name === e.target))
    .map((e) => {
      const st = edgeDiffStatus(diff, n.name, e.function)
      const color = st === 'added' ? '#16a34a' : st === 'removed' ? '#dc2626' : st === 'changed' ? '#d97706' : undefined
      const sel = props.selected?.node === n.name && props.selected?.edge === e.function
      return {
        id: `${n.name}::${e.function}`,
        source: n.name,
        target: e.target,
        label: e.function,
        selected: sel,
        deletable: !readOnly,
        animated: activeNode === n.name,
        markerEnd: { type: MarkerType.ArrowClosed, color: color ?? (sel ? '#4f46e5' : '#94a3b8') },
        style: { stroke: color ?? (sel ? '#4f46e5' : '#94a3b8'), strokeWidth: st || sel ? 2.5 : 1.5, strokeDasharray: st === 'removed' ? '6 4' : undefined },
        labelStyle: { fontSize: 11, fill: color ?? '#475569', fontFamily: 'ui-monospace, monospace' },
        labelBgStyle: { fill: '#fff' },
      }
    })), [config, diff, props.selected, activeNode, readOnly])

  const onNodesChange = useCallback((changes: { applyTo: (n: AgentRFNode[]) => AgentRFNode[] } & Iterable<unknown>) => {
    let dragEnded = false
    for (const c of changes as Iterable<{ type: string; id?: string; dragging?: boolean }>) {
      if (c.type === 'remove' && c.id && !readOnly) props.onDeleteNode?.(c.id)
      if (c.type === 'position' && c.dragging === false) dragEnded = true
    }
    setRfNodes((nds) => {
      const next = changes.applyTo(nds)
      if (dragEnded) {
        const p: Record<string, Pos> = {}
        next.forEach((n) => { p[n.id] = n.position })
        props.onPositions?.(p)
      }
      return next
    })
  }, [props, readOnly])

  const onEdgesChange = useCallback((changes: Iterable<unknown>) => {
    for (const c of changes as Iterable<{ type: string; id?: string }>) {
      if (c.type === 'remove' && c.id && !readOnly) {
        const [node, fn] = c.id.split('::')
        props.onDeleteEdge?.(node, fn)
      }
    }
  }, [props, readOnly])

  return (
    <ReactFlow
      nodes={rfNodes}
      edges={edges}
      nodeTypes={nodeTypes}
      // The handlers receive xyflow v13 changesets; typed loosely on purpose.
      onNodesChange={onNodesChange as never}
      onEdgesChange={onEdgesChange as never}
      onConnect={(c: Connection) => { if (!readOnly && c.source && c.target) props.onConnect?.(c.source, c.target) }}
      onNodeClick={(_, n) => props.onSelect?.({ node: n.id })}
      onEdgeClick={(_, e) => { const [node, edge] = e.id.split('::'); props.onSelect?.({ node, edge }) }}
      onPaneClick={() => props.onSelect?.(null)}
      nodesConnectable={!readOnly}
      fitView
      fitViewOptions={{ padding: 0.15, maxZoom: 0.85 }}
      minZoom={0.2}
      proOptions={{ hideAttribution: true }}
      deleteKeyCode={readOnly ? null : ['Backspace', 'Delete']}
    >
      <Background gap={20} color="#e2e8f0" />
      <Controls showInteractive={false} />
      <MiniMap pannable zoomable nodeColor={(n) => (n.data as NodeData).active ? '#4f46e5' : (n.data as NodeData).diff ? '#f59e0b' : '#cbd5e1'} />
    </ReactFlow>
  )
}
