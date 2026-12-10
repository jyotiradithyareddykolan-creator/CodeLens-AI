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
        'rounded-lg border px-3 py-2 text-xs flex flex-wrap items-center gap-x-4 gap-y-1',
        tone === 'ok' && 'border-emerald-900 bg-emerald-950/30 text-emerald-200',
        tone === 'busy' && 'border-blue-900 bg-blue-950/30 text-blue-200',
        tone === 'warn' && 'border-amber-900 bg-amber-950/30 text-amber-200',
      )}
    >
      <span className="flex items-center gap-1.5 font-medium">
        {tone === 'ok' ? <CheckCircle2 className="w-4 h-4" /> : tone === 'busy' ? <Loader2 className="w-4 h-4 animate-spin" /> : <AlertTriangle className="w-4 h-4" />}
        {status.message}
      </span>
      <span className="font-mono text-slate-400">graph @ {shortSha(status.graph_commit_sha)}</span>
      {status.last_indexed_commit && status.last_indexed_commit !== status.graph_commit_sha && (
        <span className="font-mono text-slate-400">indexed @ {shortSha(status.last_indexed_commit)}</span>
      )}
      {stats?.files !== undefined && (
        <span className="text-slate-400">
          {stats.files} files · {stats.symbols ?? 0} symbols · {resolved}/{total} calls resolved
        </span>
      )}
      {status.active_job && <span className="text-slate-400">job {status.active_job.status} ({status.active_job.progress}%)</span>}
      {status.status !== 'building' && status.status !== 'ready' && (
        <button
          type="button"
          onClick={onRebuild}
          disabled={rebuilding}
          className="ml-auto inline-flex items-center gap-1 rounded bg-amber-500/20 hover:bg-amber-500/30 px-2 py-1 text-amber-100 disabled:opacity-50"
        >
          <RefreshCw className={clsx('w-3 h-3', rebuilding && 'animate-spin')} /> Rebuild graph
        </button>
      )}
      {error && <span className="basis-full text-red-300">{error}</span>}
    </div>
  );
};
