import { describe, expect, it } from 'vitest';
import { freshnessMessage } from './IndexFreshnessNotice';
import { makeJob, makeStatus } from './IndexStatusBadge.test';

const A = 'a'.repeat(40);
const B = 'b'.repeat(40);

describe('freshnessMessage', () => {
  it('is silent for a current or never-indexed repository', () => {
    expect(freshnessMessage(makeStatus({ is_indexed: true, last_indexed_commit: A }))).toBeNull();
    expect(freshnessMessage(makeStatus({ active_job: makeJob() }))).toBeNull();
    expect(freshnessMessage(undefined)).toBeNull();
  });

  it('names the commit being indexed and the snapshot in use', () => {
    const m = freshnessMessage(makeStatus({ is_indexed: true, last_indexed_commit: A,
      active_job: makeJob({ commit_sha: B }) }));
    expect(m).toEqual({ tone: 'info',
      text: 'Commit bbbbbbbbbb is being indexed. Until it finishes, results come from the published snapshot at aaaaaaaaaa.' });
  });

  it('warns when the newest commit failed to index', () => {
    const m = freshnessMessage(makeStatus({ is_indexed: true, last_indexed_commit: A, target_commit_sha: B,
      latest_job: makeJob({ status: 'failed' }) }));
    expect(m?.tone).toBe('warning');
    expect(m?.text).toMatch(/Indexing commit bbbbbbbbbb failed.*last good snapshot at aaaaaaaaaa/);
  });
});
