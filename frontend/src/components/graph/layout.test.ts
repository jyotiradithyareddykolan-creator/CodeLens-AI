import { describe, expect, it } from 'vitest';
import { GraphEdgeData, GraphNodeData } from '../../types';
import { MAX_RENDERED_NODES, SIBLING_LIMIT, clusterByModule, groupSiblings, layoutGraph, nodeType, splitKey } from './layout';

const node = (key: string, extra: Partial<GraphNodeData> = {}): GraphNodeData => ({
  key, kind: 'function', label: key, file_path: key.split('::')[0], module: key.split('/')[0], is_test: false, is_exported: false, ...extra,
});
const edge = (source: string, target: string, extra: Partial<GraphEdgeData> = {}): GraphEdgeData => ({
  id: `${source}->${target}:CALLS`, source, target, type: 'CALLS', resolution: 'resolved', possible: false, count: 1, ...extra,
});

describe('graph layout', () => {
  it('maps kinds to node components', () => {
    expect(nodeType(node('a.py', { kind: 'file' }))).toBe('file');
    expect(nodeType(node('x', { kind: 'module' }))).toBe('module');
    expect(nodeType(node('a.py::C', { kind: 'class' }))).toBe('class');
    expect(nodeType(node('a.py::f'))).toBe('function');
    expect(nodeType(node('tests/t.py::test_x', { is_test: true }))).toBe('test');
  });

  it('splits stable keys', () => {
    expect(splitKey('pkg/util.py::Svc.go')).toEqual({ path: 'pkg/util.py', qualifiedName: 'Svc.go' });
    expect(splitKey('pkg/util.py')).toEqual({ path: 'pkg/util.py', qualifiedName: null });
  });

  it('leaves small graphs alone', () => {
    const nodes = [node('a/x.py::f'), node('b/y.py::g')];
    const result = clusterByModule(nodes, [edge('a/x.py::f', 'b/y.py::g')]);
    expect(result.nodes).toHaveLength(2);
    expect(result.clusters).toEqual({});
  });

  it('clusters large graphs by module and keeps the centre and its neighbours', () => {
    const nodes: GraphNodeData[] = [node('core/c.py::center')];
    const edges: GraphEdgeData[] = [];
    for (let i = 0; i < 400; i++) {
      const key = `m${i % 8}/f${i}.py::fn`;
      nodes.push(node(key));
      if (i < 5) edges.push(edge(key, 'core/c.py::center'));
      else edges.push(edge(key, `m${(i + 1) % 8}/f${i - 1}.py::fn`));
    }
    const result = clusterByModule(nodes, edges, MAX_RENDERED_NODES, ['core/c.py::center']);
    expect(result.nodes.length).toBeLessThanOrEqual(MAX_RENDERED_NODES);
    const keys = new Set(result.nodes.map((n) => n.key));
    expect(keys.has('core/c.py::center')).toBe(true);
    for (let i = 0; i < 5; i++) expect(keys.has(`m${i % 8}/f${i}.py::fn`)).toBe(true);
    expect(Object.keys(result.clusters).length).toBeGreaterThan(0);
    // Every edge connects drawn nodes.
    result.edges.forEach((e) => {
      expect(keys.has(e.source)).toBe(true);
      expect(keys.has(e.target)).toBe(true);
    });
  });

  it('lays out left to right and marks possible edges dashed', () => {
    const nodes = [node('a.py::caller'), node('b.py::callee'), node('c.py::maybe')];
    const edges = [edge('a.py::caller', 'b.py::callee'), edge('a.py::caller', 'c.py::maybe', { resolution: 'inferred', possible: true, id: 'p' })];
    const out = layoutGraph(nodes, edges, { center: 'b.py::callee' });
    const pos = Object.fromEntries(out.nodes.map((n) => [n.id, n.position.x]));
    expect(pos['a.py::caller']).toBeLessThan(pos['b.py::callee']);
    expect(out.nodes.find((n) => n.id === 'b.py::callee')?.data.center).toBe(true);
    const possible = out.edges.find((e) => e.id === 'p');
    expect(possible?.style?.strokeDasharray).toBe('6 4');
    expect(possible?.label).toBe('possibly calls');
    expect(layoutGraph(nodes, edges, { showPossible: false }).edges).toHaveLength(1);
  });
});


/**
 * The civiclens `evaluate` neighbourhood that was unreadable: 77 callers (56 tests over 5 files,
 * the rest over 4 app files), 20 callees in one file, plus a few depth-2 nodes.
 */
function evaluateLike() {
  const center = 'app/eligibility.py::evaluate';
  const nodes: GraphNodeData[] = [node(center, { module: 'app' })];
  const edges: GraphEdgeData[] = [];
  const callerFiles: Array<[string, number, boolean]> = [
    ['tests/test_eligibility.py', 30, true], ['tests/test_regression.py', 14, true], ['tests/test_real_data.py', 6, true],
    ['tests/test_checklist.py', 5, true], ['tests/test_online.py', 1, true],
    ['app/main.py', 12, false], ['app/agent.py', 6, false], ['app/changes.py', 2, false], ['app/discovery.py', 1, false],
  ];
  callerFiles.forEach(([file, n, isTest]) => {
    for (let i = 0; i < n; i++) {
      const key = `${file}::caller${i}`;
      nodes.push(node(key, { is_test: isTest, file_path: file, module: file.split('/')[0] }));
      edges.push(edge(key, center, i === 0 && file === 'app/agent.py' ? { possible: true, resolution: 'inferred', id: `${key}->p` } : {}));
    }
  });
  for (let i = 0; i < 20; i++) {
    const key = `app/eligibility.py::helper${i}`;
    nodes.push(node(key, { file_path: 'app/eligibility.py', module: 'app' }));
    edges.push(edge(center, key));
  }
  // depth 2: two callers of an app caller, and a shared edge between two grouped tests
  nodes.push(node('app/api.py::route', { file_path: 'app/api.py', module: 'app' }));
  edges.push(edge('app/api.py::route', 'app/main.py::caller0'));
  edges.push(edge('tests/test_eligibility.py::caller1', 'tests/test_eligibility.py::caller2'));
  return { center, nodes, edges };
}

describe('crowded neighbourhoods', () => {
  it('leaves a small neighbourhood exactly as it was', () => {
    const center = 'a/agent.py::_scheme';
    const nodes = [node(center)];
    const edges: GraphEdgeData[] = [];
    for (let i = 0; i < 6; i++) {
      nodes.push(node(`a/agent.py::t${i}`));
      edges.push(edge(`a/agent.py::t${i}`, center));
    }
    const out = groupSiblings(nodes, edges, { center });
    expect(out.nodes).toBe(nodes);
    expect(out.edges).toBe(edges);
    expect(out.groups).toEqual({});
    // Exactly SIBLING_LIMIT siblings is still not crowded.
    for (let i = 6; i < SIBLING_LIMIT; i++) {
      nodes.push(node(`a/agent.py::t${i}`));
      edges.push(edge(`a/agent.py::t${i}`, center));
    }
    expect(groupSiblings(nodes, edges, { center }).groups).toEqual({});
  });

  it('groups a crowded neighbourhood by file and keeps every relationship', () => {
    const { center, nodes, edges } = evaluateLike();
    expect(nodes.length).toBe(99);
    const out = groupSiblings(nodes, edges, { center });
    const keys = new Set(out.nodes.map((n) => n.key));
    expect(keys.has(center)).toBe(true);
    // 7 caller files with >= 2 members + the callee file; app/discovery.py and test_online.py keep their single node.
    expect(Object.keys(out.groups)).toHaveLength(8);
    expect(keys.has('app/discovery.py::caller0')).toBe(true);
    expect(keys.has('tests/test_online.py::caller0')).toBe(true);
    expect(out.nodes.length).toBeLessThanOrEqual(15);
    const testGroup = out.nodes.find((n) => n.key === 'group:app/eligibility.py::evaluate|in|tests/test_eligibility.py');
    expect(testGroup).toMatchObject({ kind: 'group', is_test: true, member_count: 30, label: 'test_eligibility.py' });
    expect(out.groups['group:app/eligibility.py::evaluate|out|app/eligibility.py'].members).toHaveLength(20);
    // Every edge connects drawn nodes, ids are unique, nothing is a self-loop.
    const ids = out.edges.map((e) => e.id);
    expect(new Set(ids).size).toBe(ids.length);
    out.edges.forEach((e) => {
      expect(keys.has(e.source) && keys.has(e.target)).toBe(true);
      expect(e.source).not.toBe(e.target);
    });
    // Counts are preserved; the depth-2 edge now points at the main.py group.
    const intoCenter = out.edges.filter((e) => e.target === center).reduce((s, e) => s + e.count, 0);
    expect(intoCenter).toBe(77);
    expect(out.edges.some((e) => e.source === 'app/api.py::route' && e.target === 'group:app/eligibility.py::evaluate|in|app/main.py')).toBe(true);
    // A possible call is never merged into a confirmed one.
    const agent = out.edges.filter((e) => e.source === 'group:app/eligibility.py::evaluate|in|app/agent.py');
    expect(agent.map((e) => [e.possible, e.count]).sort()).toEqual([[false, 5], [true, 1]]);
  });

  it('expands and collapses one group', () => {
    const { center, nodes, edges } = evaluateLike();
    const groupKey = 'group:app/eligibility.py::evaluate|in|app/agent.py';
    const open = groupSiblings(nodes, edges, { center, expanded: new Set([groupKey]) });
    const keys = new Set(open.nodes.map((n) => n.key));
    expect(keys.has(groupKey)).toBe(false);
    for (let i = 0; i < 6; i++) expect(keys.has(`app/agent.py::caller${i}`)).toBe(true);
    expect(open.edges.filter((e) => e.target === center && e.source.startsWith('app/agent.py::')).length).toBe(6);
    expect(open.groups[groupKey]).toBeDefined(); // still listed so it can be collapsed again
    const closed = groupSiblings(nodes, edges, { center });
    expect(closed.nodes.some((n) => n.key === groupKey)).toBe(true);
  });

  it('labels merged possible edges and highlights groups whose members are affected', () => {
    const { center, nodes, edges } = evaluateLike();
    const out = groupSiblings(nodes, edges, { center });
    const highlighted = new Set(['app/main.py::caller3']);
    const flow = layoutGraph(out.nodes, out.edges, { center, highlighted, groups: out.groups });
    const main = flow.nodes.find((n) => n.id === 'group:app/eligibility.py::evaluate|in|app/main.py');
    expect(main?.type).toBe('siblings');
    expect(main?.data.highlighted).toBe(true);
    expect(main?.data.group?.highlightedMembers).toBe(1);
    expect(flow.nodes.find((n) => n.id === 'group:app/eligibility.py::evaluate|in|app/agent.py')?.data.dimmed).toBe(true);
    const merged = flow.edges.find((e) => (e.data as { edge: GraphEdgeData }).edge.source === 'group:app/eligibility.py::evaluate|in|tests/test_eligibility.py');
    expect(merged?.label).toBe('calls ×30');
    const possible = flow.edges.find((e) => (e.data as { edge: GraphEdgeData }).edge.possible);
    expect(possible?.label).toBe('possibly calls');
    expect(possible?.style?.strokeDasharray).toBe('6 4');
  });

  it('keeps the 300-node cap when every group is expanded', () => {
    const center = 'core/c.py::center';
    const nodes: GraphNodeData[] = [node(center)];
    const edges: GraphEdgeData[] = [];
    for (let i = 0; i < 450; i++) {
      const file = `m${(i % 30) % 9}/f${i % 30}.py`; // 30 files of 15
      const key = `${file}::fn${i}`;
      nodes.push(node(key, { file_path: file }));
      edges.push(edge(key, center));
    }
    const all = groupSiblings(nodes, edges, { center });
    expect(all.nodes.length).toBe(31); // centre + 30 file groups
    const expanded = groupSiblings(nodes, edges, { center, expanded: new Set(Object.keys(all.groups)) });
    const capped = clusterByModule(expanded.nodes, expanded.edges, MAX_RENDERED_NODES, [center]);
    expect(capped.nodes.length).toBeLessThanOrEqual(MAX_RENDERED_NODES);
    const ids = capped.edges.map((e) => e.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it('groups a wide depth-2 fan-out of many small sibling sets', () => {
    // centre <- 10 callers (each in its own file) <- 5 callers each, spread over two files.
    const center = 'app/store.py::get_store';
    const nodes: GraphNodeData[] = [node(center)];
    const edges: GraphEdgeData[] = [];
    for (let i = 0; i < 10; i++) {
      const caller = `app/f${i}.py::use${i}`;
      nodes.push(node(caller, { file_path: `app/f${i}.py` }));
      edges.push(edge(caller, center));
      for (let j = 0; j < 5; j++) {
        const file = j < 3 ? `tests/test_a${i}.py` : `tests/test_b${i}.py`;
        const key = `${file}::t${j}`;
        nodes.push(node(key, { file_path: file, is_test: true }));
        edges.push(edge(key, caller));
      }
    }
    expect(nodes.length).toBe(61);
    const out = groupSiblings(nodes, edges, { center });
    expect(out.nodes.length).toBe(31); // centre + 10 callers + 20 test-file groups
    const ids = out.edges.map((e) => e.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(out.edges.reduce((sum, e) => sum + e.count, 0)).toBe(60);
    // Expanding one group keeps the other groups (the mode is decided on the collapsed view).
    const key = 'group:app/f0.py::use0|in|tests/test_a0.py';
    const open = groupSiblings(nodes, edges, { center, expanded: new Set([key]) });
    expect(open.nodes.length).toBe(33);
    expect(Object.keys(open.groups).sort()).toEqual(Object.keys(out.groups).sort());
  });

  it('leaves a mid-size graph without crowded sibling sets unchanged', () => {
    const center = 'app/c.py::center';
    const nodes: GraphNodeData[] = [node(center)];
    const edges: GraphEdgeData[] = [];
    for (let i = 0; i < 6; i++) {
      const caller = `app/f${i}.py::use${i}`;
      nodes.push(node(caller, { file_path: `app/f${i}.py` }));
      edges.push(edge(caller, center));
      for (let j = 0; j < 4; j++) {
        const key = `tests/test_${i}.py::t${j}`;
        nodes.push(node(key, { file_path: `tests/test_${i}.py` }));
        edges.push(edge(key, caller));
      }
    }
    expect(nodes.length).toBe(31);
    const out = groupSiblings(nodes, edges, { center });
    expect(out.nodes).toBe(nodes);
    expect(out.groups).toEqual({});
  });

  it('does nothing without a centre (overview)', () => {
    const { nodes, edges } = evaluateLike();
    expect(groupSiblings(nodes, edges, { center: null }).groups).toEqual({});
  });
});
