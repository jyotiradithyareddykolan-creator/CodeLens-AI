import React from 'react';
import { AlertTriangle, Loader2 } from 'lucide-react';
import { IndexingStatus } from '../../types';
import { useIndexStatus } from './useIndexStatus';
import { shortSha } from './runSummary';

/** Plain-language freshness of the published snapshot, or null when it is current. */
export function freshnessMessage(status?: IndexingStatus): { tone: 'info' | 'warning'; text: string } | null {
  if (!status?.is_indexed) return null;
  const published = shortSha(status.last_indexed_commit);
  const job = status.active_job;
  if (job) {
    const target = job.commit_sha ?? status.target_commit_sha;
    return {
      tone: 'info',
      text: `${target ? `Commit ${shortSha(target)}` : 'A newer commit'} is being indexed. Until it finishes, `
        + `results come from the published snapshot at ${published}.`,
    };
  }
  const target = status.target_commit_sha;
  if (target && target !== status.last_indexed_commit && status.latest_job?.status === 'failed') {
    return {
      tone: 'warning',
      text: `Indexing commit ${shortSha(target)} failed. Results come from the last good snapshot at ${published}.`,
    };
  }
  return null;
}

/** Shown on pages that read the index (chat, search) so stale data is never presented as current. */
export const IndexFreshnessNotice: React.FC<{ repoId: string | null }> = ({ repoId }) => {
  const { data } = useIndexStatus(repoId);
  const message = freshnessMessage(data);
  if (!message) return null;
  const style = message.tone === 'warning'
    ? 'border-amber-500/30 bg-amber-500/10 text-amber-200'
    : 'border-blue-500/30 bg-blue-500/10 text-blue-200';
  return (
    <div role="status" data-testid="index-freshness"
         className={`px-3 py-2 border rounded-lg text-[11px] flex items-start gap-2 ${style}`}>
      {message.tone === 'warning'
        ? <AlertTriangle className="w-3.5 h-3.5 mt-0.5 shrink-0" />
        : <Loader2 className="w-3.5 h-3.5 mt-0.5 shrink-0 animate-spin" />}
      <span>{message.text}</span>
    </div>
  );
};
