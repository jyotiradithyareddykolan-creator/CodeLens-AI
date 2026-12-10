import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { IndexRunSummary } from './IndexRunSummary';
import { describeRun, formatMs, runFigures } from './runSummary';
import { makeJob } from './IndexStatusBadge.test';

afterEach(cleanup);

const done = (overrides = {}) => makeJob({ status: 'succeeded', finished_at: '2026-11-14T10:01:00Z', ...overrides });

describe('describeRun', () => {
  it('reports a genuine no-op', () => {
    const m = describeRun(done({ mode: 'noop', stats: { files_parsed: 0 } }));
    expect(m.title).toBe('No changes detected');
    expect(m.tone).toBe('success');
  });

  it('summarises an incremental run by change type', () => {
    const m = describeRun(done({ mode: 'incremental', files_total: 40,
      stats: { files_modified: 2, files_added: 1, files_renamed: 1, files_parsed: 3, files_total: 40 } }));
    expect(m.title).toBe('Incremental indexing completed');
    expect(m.detail).toBe('2 modified, 1 added, 1 renamed of 40 files; 3 files parsed.');
  });

  it('explains when full reconciliation was required', () => {
    const m = describeRun(done({ mode: 'incremental', stats: { full_reconciliation: true, files_modified: 1,
      change_detection: { reason: 'previous commit is not in the history (force-push or branch switch)' } } }));
    expect(m.tone).toBe('warning');
    expect(m.title).toBe('Full reconciliation required');
    expect(m.detail).toMatch(/^Previous commit is not in the history/);
  });

  it('says a failed run keeps the previous snapshot only when there is one', () => {
    expect(describeRun(makeJob({ status: 'failed', error_message: 'GitHub down' }), true).title)
      .toBe('Indexing failed — the previous snapshot remains available');
    expect(describeRun(makeJob({ status: 'failed' }), false).title).toBe('Indexing failed');
  });

  it('describes superseded, running and retrying runs', () => {
    expect(describeRun(makeJob({ status: 'superseded', mode: 'superseded' })).title)
      .toBe('A newer commit superseded this run');
    expect(describeRun(makeJob({ status: 'running' }), true).detail).toMatch(/previous snapshot/);
    expect(describeRun(makeJob({ status: 'queued', next_retry_at: '2026-11-14T10:05:00Z' })).title)
      .toBe('Waiting to retry');
  });

  it('labels commit-only advances and legacy runs honestly', () => {
    expect(describeRun(done({ mode: 'incremental', stats: { files_parsed: 0 } })).title).toBe('No file changes');
    expect(describeRun(done({ mode: null })).title).toBe('Indexing completed');
  });
});

describe('runFigures', () => {
  it('shows only figures the run recorded', () => {
    const figures = runFigures(done({ mode: 'incremental', duration_ms: 8200, stats: {
      files_modified: 1, files_total: 10, files_not_parsed: 9, chunks_reused: 30, embeddings_reused: 30,
      embeddings_generated: 2, embedding_api_calls: 1, graph_edges_updated: 4 } }));
    const map = Object.fromEntries(figures.map((f) => [f.label, f.value]));
    expect(map).toEqual({ 'Changed files': '1 modified', 'Files skipped': '9', 'Chunks reused': '30',
      'Embeddings reused': '30', 'Embeddings generated': '2', 'Embedding API calls': '1', 'Graph edges updated': '4',
      Duration: '8.2 s' });
  });

  it('falls back to job columns for runs recorded before Phase 7', () => {
    const map = Object.fromEntries(runFigures(done({ mode: null, embeddings_reused: 5, embeddings_created: 7 }))
      .map((f) => [f.label, f.value]));
    expect(map['Embeddings reused']).toBe('5');
    expect(map['Embeddings generated']).toBe('7');
  });

  it('formats durations', () => {
    expect(formatMs(850)).toBe('850 ms');
    expect(formatMs(185_000)).toBe('3m 05s');
    expect(formatMs(null)).toBe('—');
  });
});

describe('IndexRunSummary', () => {
  it('renders progress while running', () => {
    render(<IndexRunSummary job={makeJob({ files_changed: 4, files_processed: 2 })} wasIndexed />);
    expect(screen.getByText('Indexing is still running')).toBeTruthy();
    expect(screen.getByText(/2\/4 files/)).toBeTruthy();
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('42');
  });

  it('renders the failure as an alert with the error message', () => {
    render(<IndexRunSummary job={makeJob({ status: 'failed', error_message: 'GitHub is unavailable' })} wasIndexed />);
    expect(screen.getByRole('alert').textContent).toMatch(/previous snapshot remains available/);
    expect(screen.getByText('GitHub is unavailable')).toBeTruthy();
  });

  it('renders reuse figures and the branch for a finished run', () => {
    render(<IndexRunSummary job={done({ mode: 'noop', requested_ref: 'main', duration_ms: 300,
      stats: { files_total: 12, embeddings_reused: 0 } })} />);
    expect(screen.getByText('No changes detected')).toBeTruthy();
    expect(screen.getByText('main')).toBeTruthy();
    expect(screen.getByText('300 ms')).toBeTruthy();
  });
});
