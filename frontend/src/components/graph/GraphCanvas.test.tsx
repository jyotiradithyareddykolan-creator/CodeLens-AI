import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { GraphCanvas } from './GraphCanvas';
import { GraphNodeData } from '../../types';

beforeAll(() => {
  // jsdom has no layout: React Flow needs ResizeObserver and DOMMatrix.
  class RO {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  (globalThis as unknown as { ResizeObserver: typeof RO }).ResizeObserver = RO;
  (globalThis as unknown as { DOMMatrixReadOnly: unknown }).DOMMatrixReadOnly = class {
    m22 = 1;
    constructor() {}
  };
});
afterEach(cleanup);

const node = (key: string, extra: Partial<GraphNodeData> = {}): GraphNodeData => ({
  key, kind: 'function', label: key.split('::')[1] ?? key, file_path: key.split('::')[0], is_test: false, is_exported: false, ...extra,
});

describe('GraphCanvas', () => {
  it('renders typed nodes as text and reports clicks', () => {
    const onSelect = vi.fn();
    const evil = node('a.py::<img src=x onerror=alert(1)>');
    render(
      <div style={{ width: 800, height: 600 }}>
        <GraphCanvas
          nodes={[node('a.py::run'), node('tests/t.py::test_run', { is_test: true }), evil]}
          edges={[{ id: 'e', source: 'tests/t.py::test_run', target: 'a.py::run', type: 'CALLS', resolution: 'resolved', possible: false, count: 1 }]}
          center="a.py::run"
          onSelect={onSelect}
        />
      </div>,
    );
    const nodes = screen.getAllByTestId('graph-node');
    expect(nodes.map((n) => n.getAttribute('data-key')).sort()).toEqual(['a.py::<img src=x onerror=alert(1)>', 'a.py::run', 'tests/t.py::test_run']);
    expect(document.querySelector('img')).toBeNull(); // labels are text, never HTML
    expect(screen.getByText('test')).toBeTruthy();
    fireEvent.click(screen.getByText('run'));
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ key: 'a.py::run' }));
  });

  it('keeps small neighbourhoods ungrouped', () => {
    const center = 'a.py::run';
    const callers = Array.from({ length: 6 }, (_, i) => node(`b.py::c${i}`));
    render(
      <div style={{ width: 800, height: 600 }}>
        <GraphCanvas nodes={[node(center), ...callers]} center={center} onSelect={vi.fn()}
                     edges={callers.map((c) => ({ id: c.key, source: c.key, target: center, type: 'CALLS', resolution: 'resolved' as const, possible: false, count: 1 }))} />
      </div>,
    );
    expect(screen.getAllByTestId('graph-node')).toHaveLength(7);
    expect(screen.queryByTestId('group-controls')).toBeNull();
  });

  it('groups a crowded neighbourhood and expands / collapses a group on click', () => {
    const onSelect = vi.fn();
    const center = 'app/e.py::evaluate';
    const callers = [
      ...Array.from({ length: 20 }, (_, i) => node(`tests/test_e.py::test_${i}`, { is_test: true })),
      ...Array.from({ length: 4 }, (_, i) => node(`app/main.py::route${i}`)),
      node('app/solo.py::only'),
    ];
    render(
      <div style={{ width: 800, height: 600 }}>
        <GraphCanvas nodes={[node(center), ...callers]} center={center} onSelect={onSelect} highlighted={new Set(['app/main.py::route2'])}
                     edges={callers.map((c) => ({ id: c.key, source: c.key, target: center, type: 'CALLS', resolution: 'resolved' as const, possible: false, count: 1 }))} />
      </div>,
    );
    const keys = () => screen.getAllByTestId('graph-node').map((n) => n.getAttribute('data-key'));
    // centre + tests group + main.py group + the single solo.py caller
    expect(keys()).toHaveLength(4);
    expect(screen.getByText('test_e.py (20)')).toBeTruthy();
    expect(screen.getByText(/4 depend on evaluate · 1 affected/)).toBeTruthy(); // impact highlight reaches the group
    expect(screen.getByTestId('group-controls').textContent).toContain('26 nodes · 2 file groups (2 collapsed)');

    fireEvent.click(screen.getByText('main.py (4)'));
    expect(onSelect).not.toHaveBeenCalled(); // a group toggles; it has no node details
    expect(keys()).toHaveLength(7);
    expect(keys()).toContain('app/main.py::route2');
    fireEvent.click(screen.getByText('route2'));
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ key: 'app/main.py::route2' })); // members keep node details

    fireEvent.click(screen.getByRole('button', { name: 'Collapse app/main.py' }));
    expect(keys()).toHaveLength(4);
    fireEvent.click(screen.getByRole('button', { name: 'Expand all' }));
    expect(keys()).toHaveLength(26);
    fireEvent.click(screen.getByRole('button', { name: 'Collapse all' }));
    expect(keys()).toHaveLength(4);
  });

  it('shows an empty state', () => {
    render(<GraphCanvas nodes={[]} edges={[]} onSelect={vi.fn()} />);
    expect(screen.getByText('Nothing to show for this selection.')).toBeTruthy();
  });
});
