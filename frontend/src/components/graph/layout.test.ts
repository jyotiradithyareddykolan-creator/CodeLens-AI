import { describe, expect, it } from 'vitest';
import { GraphEdgeData, GraphNodeData } from '../../types';
import { MAX_RENDERED_NODES, clusterByModule, layoutGraph, nodeType, splitKey } from './layout';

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
