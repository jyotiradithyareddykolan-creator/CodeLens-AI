import dagre from '@dagrejs/dagre';
import type { Edge, Node } from '@xyflow/react';
import { GraphEdgeData, GraphNodeData } from '../../types';

/** Overview shows at most this many modules / files (the backend ranks by connectivity). */
export const OVERVIEW_LIMIT = 60;
/** Never draw more than this many nodes; larger neighbourhoods are clustered by module. */
export const MAX_RENDERED_NODES = 300;

export const NODE_WIDTH = 220;
export const NODE_HEIGHT = 56;

export type FlowNodeType = 'file' | 'module' | 'class' | 'function' | 'test';

export interface FlowNodeData extends Record<string, unknown> {
  node: GraphNodeData;
  center: boolean;
  highlighted: boolean;
  dimmed: boolean;
  clustered?: number; // members folded into a module cluster
}

export function nodeType(node: GraphNodeData): FlowNodeType {
  if (node.is_test) return 'test';
  if (node.kind === 'module') return 'module';
  if (node.kind === 'file') return 'file';
  if (node.kind === 'class' || node.kind === 'interface' || node.kind === 'enum') return 'class';
  return 'function';
}

export const EDGE_STYLE: Record<string, { stroke: string; label: string }> = {
  CALLS: { stroke: '#60a5fa', label: 'calls' },
  IMPORTS: { stroke: '#a78bfa', label: 'imports' },
  REEXPORTS: { stroke: '#c084fc', label: 're-exports' },
  INHERITS: { stroke: '#f59e0b', label: 'extends' },
  IMPLEMENTS: { stroke: '#fbbf24', label: 'implements' },
  CONTAINS: { stroke: '#475569', label: 'contains' },
  DEPENDS_ON: { stroke: '#64748b', label: 'depends on' },
};

/**
 * Fold the least-important nodes into one node per module when there are more than
 * ``limit``. The centre node and its direct neighbours are always kept.
 */
export function clusterByModule(
  nodes: GraphNodeData[],
  edges: GraphEdgeData[],
  limit: number = MAX_RENDERED_NODES,
  keep: string[] = [],
): { nodes: GraphNodeData[]; edges: GraphEdgeData[]; clusters: Record<string, number> } {
  if (nodes.length <= limit) return { nodes, edges, clusters: {} };
  const degree = new Map<string, number>();
  edges.forEach((e) => {
    degree.set(e.source, (degree.get(e.source) ?? 0) + e.count);
    degree.set(e.target, (degree.get(e.target) ?? 0) + e.count);
  });
  const pinned = new Set(keep);
  edges.forEach((e) => {
    if (pinned.has(e.source) || pinned.has(e.target)) {
      pinned.add(e.source);
      pinned.add(e.target);
    }
  });
  const ranked = [...nodes].sort(
    (a, b) => Number(pinned.has(b.key)) - Number(pinned.has(a.key)) || (degree.get(b.key) ?? 0) - (degree.get(a.key) ?? 0) || a.key.localeCompare(b.key),
  );
  // Reserve room for the cluster nodes themselves.
  const modules = new Set(ranked.map((n) => n.module ?? '.'));
  const budget = Math.max(1, limit - Math.min(modules.size, Math.floor(limit / 3)));
  const kept = new Set(ranked.slice(0, budget).map((n) => n.key));
  const clusterOf = new Map<string, string>();
  const clusters: Record<string, number> = {};
  ranked.slice(budget).forEach((n) => {
    const key = `cluster:${n.module ?? '.'}`;
    clusterOf.set(n.key, key);
    clusters[key] = (clusters[key] ?? 0) + 1;
  });
  const clusterNodes: GraphNodeData[] = Object.entries(clusters)
    .slice(0, limit - kept.size)
    .map(([key, count]) => ({
      key, kind: 'module', label: key.slice('cluster:'.length), module: key.slice('cluster:'.length),
      is_test: false, is_exported: false, member_count: count,
    }));
  const visible = new Set([...kept, ...clusterNodes.map((c) => c.key)]);
  const merged = new Map<string, GraphEdgeData>();
  edges.forEach((e) => {
    const source = kept.has(e.source) ? e.source : clusterOf.get(e.source);
    const target = kept.has(e.target) ? e.target : clusterOf.get(e.target);
    if (!source || !target || source === target || !visible.has(source) || !visible.has(target)) return;
    const id = `${source}->${target}:${e.type}`;
    const existing = merged.get(id);
    if (existing) {
      existing.count += e.count;
      existing.possible = existing.possible && e.possible;
    } else {
      merged.set(id, { ...e, id, source, target });
    }
  });
  return {
    nodes: [...nodes.filter((n) => kept.has(n.key)), ...clusterNodes],
    edges: [...merged.values()],
    clusters,
  };
}

/** Left-to-right dagre layout; callers / dependents end up left of what they use. */
export function layoutGraph(
  nodes: GraphNodeData[],
  edges: GraphEdgeData[],
  options: { center?: string | null; highlighted?: Set<string>; showPossible?: boolean } = {},
): { nodes: Node<FlowNodeData>[]; edges: Edge[] } {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: 'LR', nodesep: 24, ranksep: 90, marginx: 20, marginy: 20 });
  g.setDefaultEdgeLabel(() => ({}));
  const keys = new Set(nodes.map((n) => n.key));
  nodes.forEach((n) => g.setNode(n.key, { width: NODE_WIDTH, height: NODE_HEIGHT }));
  const drawn = edges.filter((e) => keys.has(e.source) && keys.has(e.target) && (options.showPossible !== false || !e.possible));
  drawn.forEach((e) => g.setEdge(e.source, e.target));
  dagre.layout(g);
  const highlighted = options.highlighted;
  const flowNodes: Node<FlowNodeData>[] = nodes.map((n) => {
    const pos = g.node(n.key) ?? { x: 0, y: 0 };
    return {
      id: n.key,
      type: nodeType(n),
      position: { x: pos.x - NODE_WIDTH / 2, y: pos.y - NODE_HEIGHT / 2 },
      data: {
        node: n,
        center: n.key === options.center,
        highlighted: Boolean(highlighted?.has(n.key)),
        dimmed: Boolean(highlighted && highlighted.size > 0 && !highlighted.has(n.key) && n.key !== options.center),
        clustered: n.key.startsWith('cluster:') ? n.member_count ?? undefined : undefined,
      },
    };
  });
  const flowEdges: Edge[] = drawn.map((e) => {
    const style = EDGE_STYLE[e.type] ?? EDGE_STYLE.DEPENDS_ON;
    return {
      id: e.id,
      source: e.source,
      target: e.target,
      label: e.count > 1 ? `${style.label} ×${e.count}` : e.possible ? `possibly ${style.label}` : undefined,
      animated: false,
      style: { stroke: style.stroke, strokeWidth: Math.min(1 + Math.log2(e.count), 4), strokeDasharray: e.possible ? '6 4' : undefined, opacity: e.possible ? 0.7 : 1 },
      data: { edge: e },
    };
  });
  return { nodes: flowNodes, edges: flowEdges };
}

/** "pkg/util.py::fmt" -> { path, qualifiedName }. */
export function splitKey(key: string): { path: string; qualifiedName: string | null } {
  const i = key.indexOf('::');
  return i < 0 ? { path: key, qualifiedName: null } : { path: key.slice(0, i), qualifiedName: key.slice(i + 2) };
}

export function shortSha(sha?: string | null): string {
  return sha ? sha.slice(0, 7) : '—';
}
