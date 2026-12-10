import { IndexingJob } from '../../types';

export type RunTone = 'info' | 'success' | 'warning' | 'error';

export interface RunMessage {
  tone: RunTone;
  title: string;
  detail?: string;
}

export interface RunFigure {
  label: string;
  value: string;
  hint?: string;
}

const num = (stats: Record<string, unknown> | null | undefined, key: string): number | null => {
  const value = stats?.[key];
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
};

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

export const shortSha = (sha?: string | null) => (sha ? sha.slice(0, 10) : '—');

/** "850 ms", "8.2 s", "3m 05s". */
export function formatMs(ms?: number | null): string {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return '—';
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  const total = Math.round(ms / 1000);
  return `${Math.floor(total / 60)}m ${String(total % 60).padStart(2, '0')}s`;
}

/** Summary of the changed files: "2 modified, 1 added, 1 renamed". */
export function changeSummary(job: IndexingJob): string | null {
  const s = job.stats;
  const parts = ([['files_modified', 'modified'], ['files_added', 'added'], ['files_deleted', 'deleted'],
    ['files_renamed', 'renamed']] as const)
    .map(([key, word]) => [num(s, key), word] as const)
    .filter(([n]) => n)
    .map(([n, word]) => `${n} ${word}`);
  return parts.length ? parts.join(', ') : null;
}

/** One plain-language message about a run: what happened and what it means for the snapshot. */
export function describeRun(job: IndexingJob, wasIndexed = false): RunMessage {
  const s = job.stats;
  const commit = shortSha(job.commit_sha);
  if (job.status === 'running') {
    return { tone: 'info', title: 'Indexing is still running',
      detail: wasIndexed ? 'Search, chat and the dependency graph keep using the previous snapshot until it finishes.'
        : undefined };
  }
  if (job.status === 'queued') {
    return job.next_retry_at
      ? { tone: 'warning', title: 'Waiting to retry', detail: job.error_message ?? undefined }
      : { tone: 'info', title: 'Queued', detail: job.commit_sha ? `Will index commit ${commit}.` : undefined };
  }
  if (job.status === 'superseded') {
    return { tone: 'info', title: 'A newer commit superseded this run',
      detail: 'Nothing from this run was published; the newer commit is indexed instead, reusing the work already done.' };
  }
  if (job.status === 'failed') {
    return { tone: 'error', title: wasIndexed ? 'Indexing failed — the previous snapshot remains available'
      : 'Indexing failed', detail: job.error_message ?? undefined };
  }
  // succeeded
  const parsed = num(s, 'files_parsed');
  const total = num(s, 'files_total') ?? job.files_total;
  const reconcile = Boolean(s?.full_reconciliation) && job.mode !== 'full' && job.mode !== 'initial';
  const reason = typeof (s?.change_detection as Record<string, unknown> | undefined)?.reason === 'string'
    ? String((s?.change_detection as Record<string, unknown>).reason) : undefined;
  switch (job.mode) {
    case 'noop':
      return { tone: 'success', title: 'No changes detected',
        detail: `Commit ${commit} was already indexed; nothing was downloaded, parsed or embedded.` };
    case 'initial':
      return { tone: 'success', title: 'Repository indexed',
        detail: parsed != null ? `${plural(parsed, 'file')} parsed at commit ${commit}.` : undefined };
    case 'full':
      return { tone: 'success', title: 'Full rebuild completed',
        detail: `Every file was parsed again at commit ${commit}; unchanged embeddings were reused.` };
    case 'incremental': {
      const changes = changeSummary(job);
      if (reconcile) {
        return { tone: 'warning', title: 'Full reconciliation required',
          detail: `${reason ? `${reason[0].toUpperCase()}${reason.slice(1)}. ` : ''}`
            + `Files were compared with the published snapshot by content; ${changes ?? 'no files changed'}.` };
      }
      if (!changes) {
        return { tone: 'success', title: 'No file changes',
          detail: `Commit ${commit} has the same indexed content; only the snapshot commit moved.` };
      }
      return { tone: 'success', title: 'Incremental indexing completed',
        detail: `${changes}${total ? ` of ${total} files` : ''}; ${plural(parsed ?? 0, 'file')} parsed.` };
    }
    default:
      return { tone: 'success', title: 'Indexing completed' };
  }
}

/** Key figures of a finished run (only those the run recorded). */
export function runFigures(job: IndexingJob): RunFigure[] {
  const s = job.stats;
  const figures: RunFigure[] = [];
  const add = (label: string, value: number | string | null, hint?: string) => {
    if (value !== null && value !== undefined) figures.push({ label, value: String(value), hint });
  };
  const changes = changeSummary(job);
  add('Changed files', changes ?? (job.stats && num(s, 'files_total') !== null ? 'none' : null));
  add('Files skipped', num(s, 'files_not_parsed'), 'Unchanged files that were not downloaded or parsed');
  add('Chunks reused', num(s, 'chunks_reused'));
  add('Embeddings reused', num(s, 'embeddings_reused') ?? (job.mode ? null : job.embeddings_reused));
  add('Embeddings generated', num(s, 'embeddings_generated') ?? (job.mode ? null : job.embeddings_created));
  add('Embedding API calls', num(s, 'embedding_api_calls'));
  add('Graph edges updated', num(s, 'graph_edges_updated'));
  const duration = job.duration_ms ?? num(s, 'duration_ms');
  if (duration !== null && duration !== undefined) add('Duration', formatMs(duration));
  return figures;
}
