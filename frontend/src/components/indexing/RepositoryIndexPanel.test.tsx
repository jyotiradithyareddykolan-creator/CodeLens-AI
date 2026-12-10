import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { RepositoryIndexPanel, graphLabel, targetLabel } from './RepositoryIndexPanel';
import { makeJob, makeStatus } from './IndexStatusBadge.test';
import { IndexingStatus } from '../../types';

vi.mock('../../services/api', () => ({
  apiErrorMessage: (e: unknown, fallback = 'Something went wrong.') => (e instanceof Error ? e.message : fallback),
  indexingApi: {
    files: vi.fn(() => Promise.resolve([])), chunks: vi.fn(() => Promise.resolve([])),
    jobs: vi.fn(() => Promise.resolve([])), status: vi.fn(), start: vi.fn(), reindex: vi.fn(), retry: vi.fn(),
  },
}));

afterEach(cleanup);

const A = 'a'.repeat(40);
const B = 'b'.repeat(40);

function renderPanel(status: IndexingStatus) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <RepositoryIndexPanel repoId="repo-1" status={status} />
    </QueryClientProvider>,
  );
}

const indexed = (overrides: Partial<IndexingStatus> = {}) => makeStatus({
  indexing_status: 'indexed', is_indexed: true, last_indexed_commit: A, indexed_ref: 'main', total_files: 12,
  graph_status: 'ready', graph_commit_sha: A, ...overrides,
});

describe('RepositoryIndexPanel', () => {
  it('says a newer commit is waiting while a job runs, and that the old snapshot is in use', () => {
    renderPanel(indexed({ target_commit_sha: B, target_ref: 'main', active_job: makeJob({ commit_sha: B }) }));
    expect(screen.getByTestId('pending-target').textContent)
      .toMatch(/bbbbbbbbbb on main is waiting to be indexed.*use commit aaaaaaaaaa/);
    expect(screen.getByText('Indexing is still running')).toBeTruthy();
  });

  it('does not claim a target is pending after the run for it failed', () => {
    renderPanel(indexed({ target_commit_sha: B, latest_job: makeJob({ status: 'failed', error_message: 'boom' }) }));
    expect(screen.queryByTestId('pending-target')).toBeNull();
    expect(screen.getByText('bbbbbbbbbb (not indexed)')).toBeTruthy();
    expect(screen.getByRole('alert').textContent).toMatch(/previous snapshot remains available/);
  });

  it('shows the branch and a current graph for an up-to-date repository', () => {
    renderPanel(indexed({ latest_job: makeJob({ status: 'succeeded', mode: 'noop' }) }));
    expect(screen.getByText('main')).toBeTruthy();
    expect(screen.getByText('up to date')).toBeTruthy();
    expect(screen.getByText('current (aaaaaaaaaa)')).toBeTruthy();
    expect(screen.getByText('No changes detected')).toBeTruthy();
  });
});

describe('labels', () => {
  it('describe graph and target state', () => {
    expect(graphLabel(indexed({ graph_status: 'stale' }))).toBe('older than the index');
    expect(graphLabel(indexed({ graph_status: null }))).toBe('not built');
    expect(targetLabel(indexed({ target_commit_sha: A }), null)).toBe('up to date');
  });
});
