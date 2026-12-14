import React from 'react';
import { AlertTriangle, CheckCircle2, Loader2, RefreshCw } from 'lucide-react';
import clsx from 'clsx';
import { GraphStatusInfo } from '../../types';
import { shortSha } from './layout';

interface Props {
  status?: GraphStatusInfo;
  onRebuild: () => void;
  rebuilding: boolean;
  error?: string | null;
}

/** Graph freshness: which commit it reflects and whether a rebuild is needed. */
export const GraphStatusBanner: React.FC<Props> = ({ status, onRebuild, rebuilding, error }) => {
  if (!status) return null;
  const tone = status.status === 'ready' ? 'ok' : status.status === 'building' ? 'busy' : 'warn';
  const stats = status.stats;
  const calls = stats?.edges?.CALLS ?? {};
  const resolved = calls.resolved ?? 0;
  const total = Object.values(calls).reduce((a, b) => a + b, 0);
  return (
    <div
      role="status"
      data-testid="graph-status"
      className={clsx(
        'flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border px-3 py-2 text-xs',
        tone === 'ok' && 'border-line bg-surface text-ink-soft',
        tone === 'busy' && 'border-info/25 bg-info-soft text-ink-soft',
        tone === 'warn' && 'border-warn/25 bg-warn-soft text-ink-soft',
      )}
    >
      <span className="flex items-center gap-1.5 font-medium text-ink">
        {tone === 'ok' ? <CheckCircle2 className="h-4 w-4 text-ok" /> : tone === 'busy' ? <Loader2 className="h-4 w-4 animate-spin text-info" /> : <AlertTriangle className="h-4 w-4 text-warn" />}
        {status.message}
      </span>
      <span className="font-mono text-ink-muted">graph @ {shortSha(status.graph_commit_sha)}</span>
      {status.last_indexed_commit && status.last_indexed_commit !== status.graph_commit_sha && (
        <span className="font-mono text-ink-muted">indexed @ {shortSha(status.last_indexed_commit)}</span>
      )}
      {stats?.files !== undefined && (
        <span className="text-ink-muted">
          {stats.files} files · {stats.symbols ?? 0} symbols · {resolved}/{total} calls resolved
        </span>
      )}
      {status.active_job && <span className="text-ink-muted">job {status.active_job.status} ({status.active_job.progress}%)</span>}
      {status.status !== 'building' && status.status !== 'ready' && (
        <button
          type="button"
          onClick={onRebuild}
          disabled={rebuilding}
          className="btn btn-secondary btn-sm ml-auto"
        >
          <RefreshCw className={clsx(rebuilding && 'animate-spin')} /> Rebuild graph
        </button>
      )}
      {error && <span className="basis-full text-bad">{error}</span>}
    </div>
  );
};
