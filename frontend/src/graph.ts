import dagre from '@dagrejs/dagre'
import type { AgentConfig, AgentNode, ConfigDiff } from './types'

export const NODE_W = 250
export const NODE_H = 110

export type Pos = { x: number; y: number }

/** Top-to-bottom layout for nodes that have no saved position (or all, if forced). */
export function layout(config: AgentConfig, saved: Record<string, Pos>, force = false): Record<string, Pos> {
  const g = new dagre.graphlib.Graph()
  g.setGraph({ rankdir: 'TB', nodesep: 70, ranksep: 90 })
  g.setDefaultEdgeLabel(() => ({}))
  config.nodes.forEach((n) => g.setNode(n.name, { width: NODE_W, height: NODE_H }))
  config.nodes.forEach((n) => n.edges.forEach((e) => {
    if (config.nodes.some((m) => m.name === e.target)) g.setEdge(n.name, e.target)
  }))
  dagre.layout(g)
  const missing = config.nodes.filter((n) => !saved[n.name])
  const known = config.nodes.filter((n) => saved[n.name])
  // A single fresh node with no connections (the user clicked "+ Node"): park it
  // beside the graph instead of reshuffling everything. Otherwise (e.g. the Copilot
  // added a connected node) a full re-layout keeps the graph readable.
  if (!force && missing.length === 1 && known.length > 0) {
    const n = missing[0]
    const connected = n.edges.length > 0 || config.nodes.some((m) => m.edges.some((e) => e.target === n.name))
    if (!connected) {
      const maxX = Math.max(...known.map((k) => saved[k.name].x))
      const minY = Math.min(...known.map((k) => saved[k.name].y))
      return { ...Object.fromEntries(known.map((k) => [k.name, saved[k.name]])), [n.name]: { x: maxX + NODE_W + 80, y: minY } }
    }
  }
  if (missing.length > 0) force = true
  const out: Record<string, Pos> = {}
  config.nodes.forEach((n) => {
    if (!force && saved[n.name]) out[n.name] = saved[n.name]
    else {
      const p = g.node(n.name)
      out[n.name] = { x: p.x - NODE_W / 2, y: p.y - NODE_H / 2 }
    }
  })
  return out
}

export type DiffStatus = 'added' | 'changed' | 'removed' | undefined

export function nodeDiffStatus(diff: ConfigDiff | null | undefined, name: string): DiffStatus {
  if (!diff) return undefined
  if (diff.nodes_added.includes(name)) return 'added'
  if (diff.nodes_removed.includes(name)) return 'removed'
  if (diff.nodes_changed[name]) return 'changed'
  if ([...diff.edges_added, ...diff.edges_removed, ...diff.edges_changed].some((e) => e.node === name)) return 'changed'
  return undefined
}

export function edgeDiffStatus(diff: ConfigDiff | null | undefined, node: string, fn: string): DiffStatus {
  if (!diff) return undefined
  if (diff.edges_added.some((e) => e.node === node && e.function === fn)) return 'added'
  if (diff.edges_removed.some((e) => e.node === node && e.function === fn)) return 'removed'
  if (diff.edges_changed.some((e) => e.node === node && e.function === fn)) return 'changed'
  return undefined
}

/** For previews: proposed config plus ghost copies of removed nodes/edges, so removals are visible. */
export function withRemoved(proposed: AgentConfig, base: AgentConfig, diff: ConfigDiff | null): AgentConfig {
  if (!diff) return proposed
  const nodes: AgentNode[] = proposed.nodes.map((n) => {
    const removed = diff.edges_removed.filter((e) => e.node === n.name)
    if (!removed.length) return n
    const old = base.nodes.find((b) => b.name === n.name)
    return { ...n, edges: [...n.edges, ...(old?.edges.filter((e) => removed.some((r) => r.function === e.function)) ?? [])] }
  })
  diff.nodes_removed.forEach((name) => {
    const old = base.nodes.find((b) => b.name === name)
    if (old) nodes.push(old)
  })
  return { ...proposed, nodes }
}

export function slug(s: string): string {
  return s.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '') || 'node'
}

export function uniqueName(base: string, taken: string[]): string {
  let name = slug(base)
  let i = 2
  while (taken.includes(name)) name = `${slug(base)}_${i++}`
  return name
}

/** Rename a node and every reference to it. */
export function renameNode(config: AgentConfig, from: string, to: string): AgentConfig {
  return {
    ...config,
    initial_node: config.initial_node === from ? to : config.initial_node,
    nodes: config.nodes.map((n) => ({
      ...(n.name === from ? { ...n, name: to } : n),
      edges: n.edges.map((e) => (e.target === from ? { ...e, target: to } : e)),
    })),
  }
}

export function removeNode(config: AgentConfig, name: string): AgentConfig {
  return {
    ...config,
    nodes: config.nodes.filter((n) => n.name !== name).map((n) => ({ ...n, edges: n.edges.filter((e) => e.target !== name) })),
  }
}
