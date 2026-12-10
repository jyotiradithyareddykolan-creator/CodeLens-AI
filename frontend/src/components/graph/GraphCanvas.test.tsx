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

  it('shows an empty state', () => {
    render(<GraphCanvas nodes={[]} edges={[]} onSelect={vi.fn()} />);
    expect(screen.getByText('Nothing to show for this selection.')).toBeTruthy();
  });
});
