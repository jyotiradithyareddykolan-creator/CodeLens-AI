import { describe, expect, it } from 'vitest';
import { graphFreshnessNotes } from './PRImpactPanel';
import { GraphEvidenceStats } from '../../types';

const base: GraphEvidenceStats = {
  used: true, fallback: null, reason: null, commit: 'c'.repeat(40), confidence: 'current', stale_files: [],
  call_sites: 1, possible_call_sites: 0, indirect_dependents: 0, tests_reaching: 0, untested_callers: 0,
  truncated: false,
};

describe('graphFreshnessNotes', () => {
  it('is empty for current evidence', () => {
    expect(graphFreshnessNotes(base)).toEqual([]);
  });

  it('names each reason the evidence is not current', () => {
    expect(graphFreshnessNotes({ ...base, confidence: 'stale', stale_files: ['a.py', 'b.py'],
      graph_behind_index: true, indexing_pending: true }))
      .toEqual(['2 changed file(s) indexed at another version', 'graph older than the indexed snapshot',
        'newer indexing was pending']);
  });

  it('keeps the generic wording for reports recorded before Phase 7', () => {
    expect(graphFreshnessNotes({ ...base, confidence: 'stale' })).toEqual(['some files indexed at another version']);
  });
});
