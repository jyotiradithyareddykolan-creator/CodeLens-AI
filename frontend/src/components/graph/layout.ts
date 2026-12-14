import dagre from '@dagrejs/dagre';
import type { Edge, Node } from '@xyflow/react';
import { GraphEdgeData, GraphNodeData } from '../../types';

/** Overview shows at most this many modules / files (the backend ranks by connectivity). */
export const OVERVIEW_LIMIT = 60;
/** Never draw more than this many nodes; larger neighbourhoods are clustered by module. */
export const MAX_RENDERED_NODES = 300;

export const NODE_WIDTH = 220;
export const NODE_HEIGHT = 56;

/** A node with more than this many neighbours on one side has those siblings grouped by file. */
export const SIBLING_LIMIT = 12;
/** If grouping crowded sibling sets still leaves more nodes than this, every same-file sibling set is grouped. */
export const CROWDED_NODES = 40;
export const GROUP_PREFIX = 'group:';

// 'siblings', not 'group': React Flow styles its built-in `group` type (.react-flow__node-group).
export type FlowNodeType = 'file' | 'module' | 'class' | 'function' | 'test' | 'siblings';

export interface FlowNodeData extends Record<string, unknown> {
  node: GraphNodeData;
  center: boolean;
  highlighted: boolean;
  dimmed: boolean;
  clustered?: number; // members folded into a module cluster
  group?: SiblingGroup; // set on collapsed sibling-group nodes
}

export interface SiblingGroup {
  key: string;
  parent: string; // the node these siblings all connect to
  parentLabel: string;
  direction: 'in' | 'out'; // in: members point at the parent (callers / dependents); out: the parent points at them
  file: string;
  members: string[];
  highlightedMembers?: number;
}

export const isGroupKey = (key: string) => key.startsWith(GROUP_PREFIX);

/** Merge edges whose endpoints were remapped; confirmed and possible edges are never merged together. */
function remapEdges(edges: GraphEdgeData[], mapKey: (key: string) => string | undefined): GraphEdgeData[] {
  const merged = new Map<string, GraphEdgeData>();
  edges.forEach((e) => {
    const source = mapKey(e.source);
    const target = mapKey(e.target);
    if (!source || !target || source === target) return;
    if (source === e.source && target === e.target && !merged.has(e.id)) {
      merged.set(e.id, e);
      return;
    }
    const id = `${source}->${target}:${e.type}${e.possible ? ':possible' : ''}`;
    const existing = merged.get(id);
    if (existing) {
      merged.set(id, { ...existing, count: existing.count + e.count, line: null, candidates: null });
    } else {
      merged.set(id, { ...e, id, source, target });
    }
  });
  return [...merged.values()];
}

/**
 * Readability for crowded neighbourhoods. Every node gets a canonical parent: its neighbour
 * one step closer to the centre (lowest key on ties). When a parent has more than ``limit``
 * children on one side (e.g. 77 callers), those siblings are grouped by file; a file with a
 * single sibling keeps its node. If the fully collapsed result still has more than
 * CROWDED_NODES nodes (a wide fan-out of many small sibling sets), every sibling set is
 * grouped by file. The mode is decided on the collapsed view, so expanding a group never
 * changes which groups exist. Groups listed in ``expanded`` stay open. Graphs that are not
 * crowded are returned unchanged.
 */
export function groupSiblings(
  nodes: GraphNodeData[],
  edges: GraphEdgeData[],
  options: { center?: string | null; expanded?: Set<string>; limit?: number } = {},
): { nodes: GraphNodeData[]; edges: GraphEdgeData[]; groups: Record<string, SiblingGroup> } {
  const limit = options.limit ?? SIBLING_LIMIT;
  const collapsed = groupSiblingsAt(nodes, edges, options.center, new Set(), limit);
  const effective = collapsed.nodes.length > CROWDED_NODES ? 1 : limit;
  if (!options.expanded?.size && effective === limit) return collapsed;
  return groupSiblingsAt(nodes, edges, options.center, options.expanded ?? new Set(), effective);
}

function groupSiblingsAt(
  nodes: GraphNodeData[],
  edges: GraphEdgeData[],
  center: string | null | undefined,
  expanded: Set<string>,
  limit: number,
): { nodes: GraphNodeData[]; edges: GraphEdgeData[]; groups: Record<string, SiblingGroup> } {
  const byKey = new Map(nodes.map((n) => [n.key, n]));
  if (!center || !byKey.has(center) || nodes.length <= limit + 1) return { nodes, edges, groups: {} };

  const adjacent = new Map<string, Set<string>>();
  edges.forEach((e) => {
    if (!byKey.has(e.source) || !byKey.has(e.target) || e.source === e.target) return;
    if (!adjacent.has(e.source)) adjacent.set(e.source, new Set());
    if (!adjacent.has(e.target)) adjacent.set(e.target, new Set());
    adjacent.get(e.source)!.add(e.target);
    adjacent.get(e.target)!.add(e.source);
  });
  const distance = new Map<string, number>([[center, 0]]);
  let frontier = [center];
  while (frontier.length) {
    const next: string[] = [];
    frontier.forEach((k) => adjacent.get(k)?.forEach((m) => {
      if (!distance.has(m)) {
        distance.set(m, distance.get(k)! + 1);
        next.push(m);
      }
    }));
    frontier = next;
  }
  const pointsAt = new Set(edges.map((e) => `${e.source}\u0000${e.target}`));
  const siblings = new Map<string, string[]>(); // `${parent}|${direction}` -> children
  nodes.forEach((n) => {
    const d = distance.get(n.key);
    if (!d) return; // the centre, or unreachable
    const parent = [...(adjacent.get(n.key) ?? [])].filter((m) => distance.get(m) === d - 1).sort()[0];
    if (!parent) return;
    const direction = pointsAt.has(`${n.key}\u0000${parent}`) ? 'in' : 'out';
    const slot = `${parent}|${direction}`;
    siblings.set(slot, [...(siblings.get(slot) ?? []), n.key]);
  });

  const groups: Record<string, SiblingGroup> = {};
  const groupOf = new Map<string, string>();
  siblings.forEach((children, slot) => {
    if (children.length <= limit) return;
    const [parent, direction] = slot.split('|') as [string, 'in' | 'out'];
    const byFile = new Map<string, string[]>();
    children.forEach((k) => {
      const file = byKey.get(k)?.file_path ?? splitKey(k).path;
      byFile.set(file, [...(byFile.get(file) ?? []), k]);
    });
    byFile.forEach((members, file) => {
      if (members.length < 2) return; // nothing to gain
      const key = `${GROUP_PREFIX}${parent}|${direction}|${file}`;
      groups[key] = { key, parent, parentLabel: byKey.get(parent)?.label ?? parent, direction, file, members: members.sort() };
      if (!expanded.has(key)) members.forEach((m) => groupOf.set(m, key));
    });
  });
  if (!groupOf.size) return { nodes, edges, groups };

  const groupNodes: GraphNodeData[] = Object.values(groups)
    .filter((g) => !expanded.has(g.key))
    .map((g) => {
      const members = g.members.map((k) => byKey.get(k)!);
      return {
        key: g.key, kind: 'group', label: g.file.split('/').pop() || g.file, file_path: g.file,
        module: members[0]?.module ?? null, is_test: members.every((m) => m.is_test), is_exported: false,
        member_count: g.members.length,
      };
    });
  return {
    nodes: [...nodes.filter((n) => !groupOf.has(n.key)), ...groupNodes],
    edges: remapEdges(edges, (k) => groupOf.get(k) ?? (byKey.has(k) ? k : undefined)),
    groups,
  };
}

export function nodeType(node: GraphNodeData): FlowNodeType {
  if (node.kind === 'group') return 'siblings';
  if (node.is_test) return 'test';
  if (node.kind === 'module') return 'module';
  if (node.kind === 'file') return 'file';
  if (node.kind === 'class' || node.kind === 'interface' || node.kind === 'enum') return 'class';
  return 'function';
}

// Colours come from the theme (see --edge-* in src/index.css).
export const EDGE_STYLE: Record<string, { stroke: string; label: string }> = {
  CALLS: { stroke: 'rgb(var(--edge-calls))', label: 'calls' },
  IMPORTS: { stroke: 'rgb(var(--edge-imports))', label: 'imports' },
  REEXPORTS: { stroke: 'rgb(var(--edge-reexports))', label: 're-exports' },
  INHERITS: { stroke: 'rgb(var(--edge-inherits))', label: 'extends' },
  IMPLEMENTS: { stroke: 'rgb(var(--edge-implements))', label: 'implements' },
  CONTAINS: { stroke: 'rgb(var(--edge-contains))', label: 'contains' },
  DEPENDS_ON: { stroke: 'rgb(var(--edge-depends))', label: 'depends on' },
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
  const mapKey = (k: string) => {
    const mapped = kept.has(k) ? k : clusterOf.get(k);
    return mapped && visible.has(mapped) ? mapped : undefined;
  };
  return {
    nodes: [...nodes.filter((n) => kept.has(n.key)), ...clusterNodes],
    edges: remapEdges(edges, mapKey),
    clusters,
  };
}

/** Left-to-right dagre layout; callers / dependents end up left of what they use. */
export function layoutGraph(
  nodes: GraphNodeData[],
  edges: GraphEdgeData[],
  options: { center?: string | null; highlighted?: Set<string>; showPossible?: boolean; groups?: Record<string, SiblingGroup> } = {},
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
    const baseGroup = options.groups?.[n.key];
    // A collapsed group is highlighted when any of its members is (impact analysis).
    const hits = baseGroup ? baseGroup.members.filter((m) => highlighted?.has(m)).length : 0;
    const group = baseGroup ? { ...baseGroup, highlightedMembers: hits } : undefined;
    const isHighlighted = Boolean(highlighted?.has(n.key)) || hits > 0;
    return {
      id: n.key,
      type: nodeType(n),
      position: { x: pos.x - NODE_WIDTH / 2, y: pos.y - NODE_HEIGHT / 2 },
      // Controlled nodes are never "measured"; the minimap needs their size.
      initialWidth: NODE_WIDTH,
      initialHeight: NODE_HEIGHT,
      data: {
        node: n,
        center: n.key === options.center,
        highlighted: isHighlighted,
        dimmed: Boolean(highlighted && highlighted.size > 0 && !isHighlighted && n.key !== options.center),
        clustered: n.key.startsWith('cluster:') ? n.member_count ?? undefined : undefined,
        group,
      },
    };
  });
  const flowEdges: Edge[] = drawn.map((e) => {
    const style = EDGE_STYLE[e.type] ?? EDGE_STYLE.DEPENDS_ON;
    return {
      id: e.id,
      source: e.source,
      target: e.target,
      label: `${e.possible ? 'possibly ' : ''}${e.count > 1 || e.possible ? style.label : ''}${e.count > 1 ? ` ×${e.count}` : ''}` || undefined,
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
