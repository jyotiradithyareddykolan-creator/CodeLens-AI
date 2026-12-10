import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { ImpactPage } from './ImpactPage';
import { GraphStatusInfo, ImpactResult, Repository, Subgraph } from '../types';

const api = vi.hoisted(() => ({
  getMe: vi.fn(),
  getRepositories: vi.fn(),
  status: vi.fn(),
  rebuild: vi.fn(),
  overview: vi.fn(),
  search: vi.fn(),
  neighborhood: vi.fn(),
  callers: vi.fn(),
  callees: vi.fn(),
  dependents: vi.fn(),
  impact: vi.fn(),
  getSource: vi.fn(),
}));

vi.mock('../services/api', () => ({
  AUTH_CHANGED_EVENT: 'codelens:auth-changed',
  sessionToken: { get: () => 'token', set: vi.fn(), clear: vi.fn() },
  apiErrorMessage: (e: unknown, fallback = 'Something went wrong.') => (e instanceof Error ? e.message : fallback),
  authApi: { getMe: api.getMe, getLoginUrl: vi.fn(), logout: vi.fn() },
  repositoryApi: { getRepositories: api.getRepositories },
  chatApi: { getSource: api.getSource },
  graphApi: {
    status: api.status, rebuild: api.rebuild, overview: api.overview, search: api.search, neighborhood: api.neighborhood,
    callers: api.callers, callees: api.callees, dependents: api.dependents, impact: api.impact,
  },
}));

// React Flow needs a real layout engine; the canvas is covered by layout tests.
vi.mock('../components/graph/GraphCanvas', () => ({
  GraphCanvas: ({ nodes, edges, highlighted, onSelect }: {
    nodes: { key: string; label: string }[]; edges: { id: string; possible: boolean }[]; highlighted?: Set<string>;
    onSelect: (n: unknown) => void;
  }) => (
    <div data-testid="canvas">
      {nodes.map((n) => (
        <button key={n.key} type="button" data-highlighted={highlighted?.has(n.key) || undefined} onClick={() => onSelect(n)}>
          node:{n.label}
        </button>
      ))}
      <span>{edges.length} edges, {edges.filter((e) => e.possible).length} possible</span>
    </div>
  ),
}));

const C1 = '1'.repeat(40);
const repo: Repository = {
  id: 'repo-1', name: 'svc', owner: 'acme', full_name: 'acme/svc', default_branch: 'main', is_private: true,
  is_indexed: true, indexing_status: 'indexed', total_files: 3, total_chunks: 12, last_indexed_commit: C1,
  created_at: '2026-12-01T10:00:00Z',
};
const status = (extra: Partial<GraphStatusInfo> = {}): GraphStatusInfo => ({
  repository_id: 'repo-1', status: 'ready', stored_status: 'ready', is_current: true, graph_commit_sha: C1,
  last_indexed_commit: C1, graph_version: 1, current_version: 1, built_at: null, active_job: null,
  stats: { files: 3, symbols: 10, edges: { CALLS: { resolved: 4, unresolved: 1 } } },
  message: 'The dependency graph matches the indexed commit.', ...extra,
});
const fmt = { key: 'pkg/util.py::fmt', kind: 'function', label: 'fmt', file_path: 'pkg/util.py', qualified_name: 'fmt', is_test: false, is_exported: true, start_line: 5, end_line: 6 };
const run = { key: 'app/service.py::run', kind: 'function', label: 'run', file_path: 'app/service.py', qualified_name: 'run', is_test: false, is_exported: true, start_line: 6 };
const hood: Subgraph = {
  graph_commit_sha: C1, graph_status: 'ready', center: fmt.key, nodes: [fmt, run], truncated: false, hidden: { unresolved: 2 },
  edges: [{ id: 'e1', source: run.key, target: fmt.key, type: 'CALLS', resolution: 'resolved', possible: false, count: 1 }],
};
const impactResult: ImpactResult = {
  graph_commit_sha: C1, graph_status: 'ready', targets: [fmt], truncated: false, cycles: [],
  items: [{ node: run, depth: 1, direct: true, score: 1.1, relationship: 'CALLS', resolution: 'resolved', possible: false, via: [], explanation: '`run` calls `fmt` (app/service.py:10)' }],
  tests: [{ node: { ...run, key: 'tests/t.py::test_fmt', label: 'test_fmt', file_path: 'tests/t.py', is_test: true }, depth: 1, direct: true, score: 1.1, relationship: 'CALLS', resolution: 'resolved', possible: false, via: [], explanation: '', test_relation: 'direct' }],
  files: [{ key: 'app/service.py', label: 'app/service.py', count: 1, direct: 1, min_depth: 1 }],
  modules: [{ key: 'app', label: 'app', count: 1, direct: 1, min_depth: 1 }], classes: [],
  counts: { direct: 1, indirect: 0, tests: 1, possible: 0 }, limits: { max_nodes: 500, max_edges: 2000 },
};

let location = '';
const LocationProbe = () => {
  location = useLocation().search;
  return null;
};

function renderAt(url: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>
        <Routes><Route path="/impact" element={<><ImpactPage /><LocationProbe /></>} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  api.getMe.mockResolvedValue({ authenticated: true, user: { id: 'u', username: 'dev' } });
  api.getRepositories.mockResolvedValue([repo]);
  api.status.mockResolvedValue(status());
  api.overview.mockResolvedValue({ ...hood, center: null, level: 'module', total_files: 3, cycles: [],
    nodes: [{ key: 'module:pkg', kind: 'module', label: 'pkg', is_test: false, is_exported: false, member_count: 2 }], edges: [] });
  api.neighborhood.mockResolvedValue(hood);
  api.impact.mockResolvedValue(impactResult);
  api.callers.mockResolvedValue({ graph_status: 'ready', node: fmt, total: 1, offset: 0, limit: 50, truncated: false,
    items: [{ node: run, relationship: 'CALLS', resolution: 'resolved', possible: false, depth: 1, file_path: 'app/service.py', line: 10 }] });
  api.search.mockResolvedValue({ graph_status: 'ready', items: [fmt], total: 1, offset: 0, limit: 20 });
});

afterEach(cleanup);

describe('ImpactPage', () => {
  it('shows the module overview and the graph status', async () => {
    renderAt('/impact');
    expect(await screen.findByText('node:pkg')).toBeTruthy();
    expect(screen.getByTestId('graph-status').textContent).toContain('graph @ 1111111');
    expect(screen.getByTestId('graph-status').textContent).toContain('4/5 calls resolved');
    expect(api.overview).toHaveBeenCalledWith('repo-1', 'module', 60);
  });

  it('opens a deep link to a symbol neighbourhood and its callers', async () => {
    renderAt('/impact?repo=repo-1&path=pkg/util.py&symbol=fmt&dir=up&depth=2');
    expect(await screen.findByText('node:run')).toBeTruthy();
    expect(api.neighborhood).toHaveBeenCalledWith('repo-1', expect.objectContaining({
      path: 'pkg/util.py', qualifiedName: 'fmt', direction: 'up', depth: 2, includePossible: false,
    }));
    expect(screen.getByText('2 unresolved')).toBeTruthy();
    fireEvent.click(screen.getByText('node:fmt'));
    expect(await screen.findByText('app/service.py:10')).toBeTruthy();
    expect(screen.getByText('confirmed')).toBeTruthy();
  });

  it('runs impact analysis, highlights affected nodes and lists tests', async () => {
    renderAt('/impact?repo=repo-1&path=pkg/util.py&symbol=fmt');
    fireEvent.click(await screen.findByText('node:fmt'));
    fireEvent.click(await screen.findByRole('button', { name: /Impact/ }));
    expect(await screen.findByText('`run` calls `fmt` (app/service.py:10)')).toBeTruthy();
    expect(location).toContain('impact=1');
    expect(api.impact).toHaveBeenCalledWith('repo-1', [{ file_path: 'pkg/util.py', qualified_name: 'fmt' }], { depth: 3, includePossible: true });
    await waitFor(() => expect(screen.getByText('node:run').getAttribute('data-highlighted')).toBe('true'));
    fireEvent.click(screen.getByRole('tab', { name: 'Tests' }));
    expect(screen.getByText('test_fmt')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Impact depth'), { target: { value: '5' } });
    await waitFor(() => expect(api.impact).toHaveBeenLastCalledWith('repo-1', expect.anything(), { depth: 5, includePossible: true }));
  });

  it('keys graph queries by commit so a rebuilt graph is refetched', async () => {
    api.status.mockResolvedValueOnce(status({ status: 'needs_rebuild', message: 'Rebuild it.' }));
    api.rebuild.mockResolvedValue({ id: 'job-1' });
    renderAt('/impact?repo=repo-1');
    fireEvent.click(await screen.findByRole('button', { name: /Rebuild graph/ }));
    await waitFor(() => expect(api.rebuild).toHaveBeenCalledWith('repo-1'));
    await waitFor(() => expect(api.status).toHaveBeenCalledTimes(2));
  });

  it('explains when a repository has no graph', async () => {
    api.status.mockResolvedValue(status({ status: 'none', graph_commit_sha: null, stats: null, message: 'No dependency graph yet.' }));
    renderAt('/impact?repo=repo-1');
    expect(await screen.findByText(/has no dependency graph yet/)).toBeTruthy();
    expect(api.overview).not.toHaveBeenCalled();
  });

  it('searches and focuses a symbol', async () => {
    renderAt('/impact?repo=repo-1');
    await screen.findByText('node:pkg');
    fireEvent.change(screen.getByLabelText('Search files and symbols'), { target: { value: 'fmt' } });
    const results = await screen.findByRole('listbox');
    fireEvent.click(within(results).getByRole('option'));
    await waitFor(() => expect(location).toContain('symbol=fmt'));
    expect(location).toContain('path=pkg%2Futil.py');
  });
});
