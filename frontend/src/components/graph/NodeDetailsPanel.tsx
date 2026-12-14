import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Code2, Crosshair, Loader2, Zap } from 'lucide-react';
import clsx from 'clsx';
import { apiErrorMessage, graphApi } from '../../services/api';
import { GraphNodeData, GraphRelation } from '../../types';

interface Props {
  repoId: string;
  graphCommit?: string | null;
  node: GraphNodeData;
  onFocus: (node: GraphNodeData) => void;
  onImpact: (node: GraphNodeData) => void;
  onSource: (path: string, line?: number | null) => void;
}

export const RESOLUTION_LABEL: Record<string, string> = {
  resolved: 'confirmed',
  inferred: 'possible (inferred)',
  ambiguous: 'possible (ambiguous)',
  unresolved: 'unresolved',
  external: 'external',
  dynamic: 'dynamic',
};

export const ResolutionBadge: React.FC<{ resolution: string }> = ({ resolution }) => (
  <span
    className={clsx(
      'badge h-[18px] px-1 text-[10px]',
      resolution === 'resolved' && 'badge-ok',
      (resolution === 'inferred' || resolution === 'ambiguous') && 'badge-warn border-dashed',
      !['resolved', 'inferred', 'ambiguous'].includes(resolution) && 'text-ink-muted',
    )}
  >
    {RESOLUTION_LABEL[resolution] ?? resolution}
  </span>
);

type Tab = 'callers' | 'callees' | 'dependents';

const RelationRow: React.FC<{ item: GraphRelation; onSource: Props['onSource']; onFocus: Props['onFocus'] }> = ({ item, onSource, onFocus }) => (
  <li className="border-b border-line/70 py-2 last:border-0">
    <div className="flex items-center gap-2">
      {item.node ? (
        <button type="button" className="truncate text-left font-mono text-[12px] text-ink hover:text-accent" onClick={() => onFocus(item.node as GraphNodeData)}>
          {item.node.label}
        </button>
      ) : (
        <span className="font-mono text-[12px] text-ink-soft truncate">{item.target_name}</span>
      )}
      <span className="ml-auto"><ResolutionBadge resolution={item.resolution} /></span>
    </div>
    <div className="mt-0.5 flex flex-wrap gap-x-2 text-2xs text-ink-faint">
      {item.file_path && (
        <button type="button" className="font-mono hover:text-ink-soft" onClick={() => onSource(item.file_path as string, item.line)}>
          {item.file_path}{item.line ? `:${item.line}` : ''}
        </button>
      )}
      {item.call_form && item.call_form !== 'call' && <span>{item.call_form}</span>}
      {item.depth > 1 && <span>depth {item.depth}</span>}
      {item.candidates && item.candidates.length > 0 && <span title={item.candidates.join('\n')}>{item.candidates.length} candidates</span>}
    </div>
  </li>
);

export const NodeDetailsPanel: React.FC<Props> = ({ repoId, graphCommit, node, onFocus, onImpact, onSource }) => {
  const isSymbol = Boolean(node.qualified_name) && node.kind !== 'file';
  const [tab, setTab] = useState<Tab>(isSymbol ? 'callers' : 'dependents');
  const activeTab: Tab = !isSymbol && tab === 'callers' ? 'dependents' : tab;
  const path = node.file_path ?? node.key;
  const relations = useQuery({
    queryKey: ['graph', repoId, graphCommit ?? '', activeTab, node.key],
    queryFn: () => {
      if (activeTab === 'callers') return graphApi.callers(repoId, path, node.qualified_name as string);
      if (activeTab === 'callees') return graphApi.callees(repoId, path, isSymbol ? node.qualified_name : null);
      return graphApi.dependents(repoId, path, 2);
    },
    enabled: node.kind !== 'module',
    staleTime: 60_000,
  });
  const tabs: Tab[] = isSymbol ? ['callers', 'callees'] : ['dependents', 'callees'];

  return (
    <aside className="flex min-h-0 w-80 shrink-0 animate-slide-in-right flex-col border-l border-line bg-surface" aria-label="Node details">
      <div className="space-y-1.5 border-b border-line p-4">
        <div className="text-xs text-ink-muted first-letter:uppercase">{node.is_test ? `test ${node.kind}` : node.kind}</div>
        <div className="break-all font-mono text-[14px] font-medium text-ink">{node.label}</div>
        {node.file_path && (
          <button type="button" className="break-all text-left font-mono text-2xs text-ink-muted hover:text-ink" onClick={() => onSource(node.file_path as string, node.start_line)}>
            {node.file_path}{node.start_line ? `:${node.start_line}-${node.end_line}` : ''}
          </button>
        )}
        {node.signature && <pre className="whitespace-pre-wrap break-all rounded border border-line bg-canvas p-2 font-mono text-2xs text-ink-soft">{node.signature}</pre>}
        {node.kind !== 'module' && (
          <div className="flex flex-wrap gap-1.5 pt-1.5">
            <button type="button" onClick={() => onFocus(node)} className="btn btn-secondary btn-sm">
              <Crosshair /> Focus
            </button>
            <button type="button" onClick={() => onImpact(node)} className="btn btn-primary btn-sm">
              <Zap /> Impact
            </button>
            {node.file_path && (
              <button type="button" onClick={() => onSource(node.file_path as string, node.start_line)} className="btn btn-ghost btn-sm">
                <Code2 /> Source
              </button>
            )}
          </div>
        )}
      </div>
      {node.kind === 'module' ? (
        <p className="p-4 text-sm text-ink-muted">Module {node.label}: {node.member_count ?? 0} files. Search for a file in it to explore its relationships.</p>
      ) : (
        <>
          <div className="tabs gap-0 px-2" role="tablist">
            {tabs.map((t) => (
              <button key={t} role="tab" aria-selected={activeTab === t} type="button" onClick={() => setTab(t)}
                      className="tab flex-1 justify-center pb-2.5 pt-2 text-xs capitalize">
                {t}
              </button>
            ))}
          </div>
          <div className="flex-1 overflow-auto px-4 py-3 text-xs">
            {relations.isLoading && <Loader2 className="h-4 w-4 animate-spin text-ink-faint" />}
            {relations.isError && <p className="text-bad">{apiErrorMessage(relations.error)}</p>}
            {relations.data && (
              <>
                <p className="mb-1 text-ink-muted">
                  {relations.data.total} {activeTab}
                  {relations.data.total > relations.data.items.length && ` (showing ${relations.data.items.length})`}
                </p>
                {relations.data.items.length === 0 && <p className="text-ink-faint">None found in the indexed code.</p>}
                <ul>{relations.data.items.map((item, i) => <RelationRow key={`${item.node?.key ?? item.target_name}-${item.line}-${i}`} item={item} onSource={onSource} onFocus={onFocus} />)}</ul>
              </>
            )}
          </div>
        </>
      )}
    </aside>
  );
};
